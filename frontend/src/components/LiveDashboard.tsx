/**
 * LiveDashboard — Buffered CV analysis with frame-synced tracker overlay.
 *
 * Architecture:
 *   Phase 1 (BUFFERING): SSE streams {type:"buffering", progress:0-100}.
 *     Video is held paused. A progress bar shows analysis pre-processing.
 *   Phase 2 (BUFFER_READY): SSE sends all pre-processed frames as a burst.
 *     Frontend stores them in Map<frame_number, payload>.
 *   Phase 3 (LIVE): SSE streams real-time frames. Frontend plays video.
 *     On video.timeupdate: look up frame_no = round(currentTime * fps),
 *     render that frame's ball/players on a canvas overlay.
 *
 * This ensures trackers are ALWAYS temporally aligned with the visible frame.
 */
import { useState, useEffect, useRef, useCallback, useMemo } from "react";
import { useNavigate } from "react-router-dom";
import { useAppData } from "../context/AppDataContext";
import * as api from "../api/padelApi";
import {
  Play, Pause, Square, Users, Zap, Activity, TrendingUp,
  Eye, EyeOff, AlertCircle, Target, RefreshCw, SkipForward,
} from "lucide-react";
import CourtCalibration, { CalibrationStrip } from "./CourtCalibration";
import type { CalibrationPoint } from "./CourtCalibration";
import ScoreManager, { type AutoScore } from "./ScoreManager";
import PlayerPositioningStep from "./PlayerPositioningStep";
import type { PositionMap } from "./PlayerPositioningStep";
import PlayerHeatmap from "./PlayerHeatmap";
import ShareMatchDialog, { type SharePlayer } from "./ShareMatchDialog";
import { Loader2 } from "lucide-react";

const MEDIA_URL = "http://localhost:8000";
const API_URL = "http://localhost:8000/api/v1";
const SSE_URL = `${API_URL}/stream-json`;

// Helper to get clubId from courtId
// Strategy 1: fast direct lookup via GET /courts/{id}/club (backend Fix 2).
// Strategy 2: fallback — iterate all clubs and their courts.
async function getClubIdFromCourt(courtId: string): Promise<string | null> {
  const token = localStorage.getItem('token') || '';
  const authHeader: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};

  // ── Strategy 1: direct endpoint (single DB lookup) ────────────────────────
  try {
    const res = await fetch(`${API_URL}/courts/${courtId}/club`, { headers: authHeader });
    if (res.ok) {
      const data = await res.json();
      if (data?.clubId) return data.clubId as string;
    }
  } catch {
    // fall through to strategy 2
  }

  // ── Strategy 2: iterate clubs (fallback for older backends) ───────────────
  try {
    const clubsRes = await fetch(`${API_URL}/clubs`, { headers: authHeader });
    if (!clubsRes.ok) return null;
    const clubsRaw = await clubsRes.json();
    // GET /clubs returns a plain list, not { data: [] }
    const clubs: any[] = Array.isArray(clubsRaw) ? clubsRaw : (clubsRaw.data ?? []);

    for (const club of clubs) {
      const courtsRes = await fetch(`${API_URL}/clubs/${club.id}/courts`, { headers: authHeader });
      if (!courtsRes.ok) continue;
      const courtsRaw = await courtsRes.json();
      // GET /clubs/{id}/courts also returns a plain list — NOT { data: [] }
      const courtList: any[] = Array.isArray(courtsRaw) ? courtsRaw : (courtsRaw.data ?? []);
      if (courtList.some((c: any) => c.id === courtId)) {
        return club.id as string;
      }
    }
    return null;
  } catch (err) {
    console.error('Failed to get club from court:', err);
    return null;
  }
}

// ── Types ─────────────────────────────────────────────────────────────────────

interface Props {
  filename?: string | null;
  youtubeUrl?: string;
  rtmpUrl?: string;
  players?: { p1: string; p2: string; p3: string; p4: string };
  videoFile?: File | null;
  matchDetails?: { title?: string; level?: string; location?: string; notes?: string; deuceRule?: string };
  courtId?: string;
  clubId?: string;  // pre-resolved by dashboard — skips the court→club lookup entirely
}

interface PlayerCardData {
  id: string; name: string; team: number;
  distance: number; shots: number; speed: number; topSpeed: number;
  positionHistory: [number, number][];
}

interface FramePayload {
  frame_number: number;
  timestamp: number;
  video_time?: number;                // seconds from the start of the video
  ball: { x: number; y: number; speed: number; visible: boolean } | null;
  players: Array<{
    id: number;
    bbox: [number, number, number, number];
    pos_3d?: [number, number] | null;     // place on the court, % of width/length — heatmap
    world_pos?: [number, number] | null;  // court metres [0-10, 0-20] — used for distance
    tracking_id?: string | number;
    confidence?: number;
    team?: number;
    speed_kmh?: number;
    distance_m?: number;
  }>;
  events: Array<{ type: string; shot_type: string; player_id: number; speed?: number }>;
}

interface CVMessage {
  type?: string;
  message?: string;
  progress?: number;
  frames_buffered?: number;
  target_frames?: number;
  fps?: number;
  width?: number;
  height?: number;
  total_frames?: number;
  is_live?: boolean;
  homography?: boolean;
  status?: Record<string, boolean>;
  frame_number?: number;
  ball?: { x: number; y: number; speed: number; visible: boolean } | null;
  players?: FramePayload['players'];
  events?: FramePayload['events'];
  shot_type?: string;
  event_type?: string;
  player_id?: number;
  tracking_id?: number | string;
  speed?: number;
}

// ── Canvas tracker renderer ───────────────────────────────────────────────────
// FIX-H13 / FIX-H16: per-slot last-known cache lives OUTSIDE the function so
// successive renderTrackers calls can fall back on previous positions AND
// interpolate between them for smooth motion. This fixes three user-visible
// issues:
//   1. "only one player has a box" — when YOLO drops a detection for 1 frame,
//      that slot used to vanish; now we keep the last position (faded).
//   2. "labels jump between players" — the backend sends fixed player slots.
//   3. "boxes teleport every 125ms" — CV runs at 5–8 fps but the canvas
//      renders at 60 fps. We now lerp from the previous detection to the
//      current one over INTERP_MS so motion looks continuous.
//
// A snapshot carries the previous bbox (where the box was drawn last), the
// current target bbox (where the latest detection says it should be), and
// the wall-clock time the current bbox arrived. The render function computes
// t = (now - updatedAt) / INTERP_MS ∈ [0,1] and draws the eased lerp.
interface SlotSnapshot {
  prevBbox  : [number, number, number, number];  // where we were before the update
  bbox      : [number, number, number, number];  // target (latest detection)
  team      : 1 | 2;
  updatedAt : number;                              // ms — when `bbox` became active
  lastSeenAt: number;                              // ms — last time slot appeared in a payload
}

// Previous/target/updatedAt store for the ball too, same interpolation idea.
interface BallSnapshot {
  prevX: number; prevY: number;   // image-percent
  x    : number; y    : number;
  speed: number;
  updatedAt : number;
  lastSeenAt: number;
  visible   : boolean;            // true = real detection, false = Kalman prediction
}

// How long (ms) to spend animating from prevBbox → bbox. Slightly longer than
// the inter-detection interval at target_fps=8 (~125ms) so interpolation
// doesn't finish too early and freeze visibly before the next update.
const INTERP_MS = 130;

// Ease-out cubic — fast at start, settles into place. Feels snappier than
// linear and hides the detection cadence better than ease-in-out.
const easeOut = (t: number) => 1 - Math.pow(1 - t, 3);

function lerp(a: number, b: number, t: number) { return a + (b - a) * t; }

function renderTrackers(
  canvas: HTMLCanvasElement,
  payload: FramePayload | null,
  playerNames: (string | undefined)[],
  slotCache: Record<number, SlotSnapshot>,
  ballCache: { current: BallSnapshot | null },
  payloadIsNew: boolean,
  interpMs: number,
) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.clearRect(0, 0, canvas.width, canvas.height);

  const W = canvas.width;
  const H = canvas.height;
  const now = Date.now();

  // ── Ball update: mutate the cache on a *new* payload regardless of the
  // `visible` flag. The backend emits Kalman-predicted positions with
  // visible:false during short occlusions so the overlay can keep moving —
  // if we skip those, the ball freezes at the last confident detection while
  // TrackNet misses a few frames. We still use `visible` to distinguish real
  // detections (bright, speed-labelled) from predicted ones (dim, no label).
  if (payload && payloadIsNew) {
    const b = payload.ball;
    if (b && typeof b.x === "number" && typeof b.y === "number") {
      const prev = ballCache.current;
      const isVisible = !!b.visible;
      ballCache.current = {
        prevX: prev?.x ?? b.x,
        prevY: prev?.y ?? b.y,
        x    : b.x,
        y    : b.y,
        speed: b.speed || 0,
        updatedAt : now,
        // lastSeenAt only advances on confident detections. Predicted frames
        // inherit the previous lastSeenAt so the TTL/fade still ticks down —
        // if the ball stays "predicted" for too long, the overlay fades out
        // instead of chasing Kalman into infinity.
        lastSeenAt: isVisible ? now : (prev?.lastSeenAt ?? now),
        visible   : isVisible,
      };
    }
  }

  // ── Ball render with lerp + fade
  const ball = ballCache.current;
  if (ball) {
    const ballAge = now - ball.lastSeenAt;
    const BALL_TTL = 900; // ms — slightly longer window to let Kalman drive the dot
    if (ballAge < BALL_TTL) {
      const t = Math.min(1, (now - ball.updatedAt) / interpMs);
      const k = easeOut(t);
      const bx = (lerp(ball.prevX, ball.x, k) / 100) * W;
      const by = (lerp(ball.prevY, ball.y, k) / 100) * H;
      // Confident detections draw at full brightness; predicted frames dim to
      // ~55% and also fade out as they age toward TTL.
      const baseAlpha = ball.visible ? 1.0 : 0.55;
      const alpha = baseAlpha * (1.0 - Math.min(0.7, ballAge / BALL_TTL));
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.shadowColor = "rgba(255,220,0,0.95)";
      ctx.shadowBlur  = ball.visible ? 18 : 10;
      ctx.beginPath();
      ctx.arc(bx, by, ball.visible ? 8 : 6, 0, Math.PI * 2);
      ctx.fillStyle = "#facc15";
      ctx.fill();
      ctx.shadowBlur = 0;
      ctx.strokeStyle = "white";
      ctx.lineWidth   = ball.visible ? 2 : 1.25;
      ctx.stroke();
      // Only label speed when we actually detected the ball — a Kalman-only
      // frame shouldn't advertise a speed reading.
      if (ball.visible && ball.speed > 0) {
        ctx.fillStyle = "rgba(0,0,0,0.75)";
        ctx.fillRect(bx + 11, by - 10, 54, 16);
        ctx.fillStyle = "#facc15";
        ctx.font = "bold 10px monospace";
        ctx.fillText(`${Math.round(ball.speed)} km/h`, bx + 14, by + 2);
      }
      ctx.restore();
    }
  }

  // ── Player slot cache update: only on a new payload.
  const slotsSeenThisFrame = new Set<number>();
  if (payload && payloadIsNew) {
    for (const p of payload.players) {
      const rawTid = typeof p.tracking_id === "number"
        ? p.tracking_id
        : parseInt(String(p.tracking_id ?? ""), 10);
      // tracking_id IS the player's fixed slot (0/1 = team 1, 2/3 = team 2)
      const slot = Number.isFinite(rawTid) ? rawTid : -1;
      if (slot < 0 || slot > 3) continue;
      const team: 1 | 2 = slot < 2 ? 1 : 2;
      const newBbox: [number, number, number, number] = [p.bbox[0], p.bbox[1], p.bbox[2], p.bbox[3]];
      const existing = slotCache[slot];
      slotCache[slot] = {
        // Where the box was visually (partially animated position). Using the
        // target as the new prev is close enough because interpMs < inter-
        // detection interval most of the time; if inference was running late
        // this slightly understates prev but still looks smooth.
        prevBbox  : existing?.bbox ?? newBbox,
        bbox      : newBbox,
        team,
        updatedAt : now,
        lastSeenAt: now,
      };
      slotsSeenThisFrame.add(slot);
    }
  }

  // Render all 4 slots every tick, lerping between prevBbox → bbox.
  // Drop cached entries older than 5s — at that point the player is likely
  // off-screen or permanently lost.
  const CACHE_TTL_MS = 5000;
  for (let slot = 0; slot < 4; slot++) {
    const snap = slotCache[slot];
    if (!snap) continue;
    const ageMs = now - snap.lastSeenAt;
    if (ageMs > CACHE_TTL_MS) continue;

    // Is this slot "live" right now? Heuristic: appeared in the last
    // interpMs*1.5 ms (covers tiny SSE jitter around the detection cadence).
    const isLive = ageMs < interpMs * 1.5;

    // Interpolate — t=0 at the moment of update, t=1 after interpMs.
    const t = Math.min(1, (now - snap.updatedAt) / interpMs);
    const k = easeOut(t);
    const ix1 = lerp(snap.prevBbox[0], snap.bbox[0], k);
    const iy1 = lerp(snap.prevBbox[1], snap.bbox[1], k);
    const ix2 = lerp(snap.prevBbox[2], snap.bbox[2], k);
    const iy2 = lerp(snap.prevBbox[3], snap.bbox[3], k);

    // Fade from 1.0 → 0.35 across the TTL so a missing player gradually
    // "ghosts out" instead of disappearing suddenly.
    const alpha = isLive ? 1.0 : Math.max(0.35, 1.0 - (ageMs / CACHE_TTL_MS) * 0.65);
    const isTeam1 = snap.team === 1;
    const stroke  = isTeam1 ? "#3b82f6" : "#22c55e";
    const fill    = isTeam1 ? "rgba(59,130,246,0.08)" : "rgba(34,197,94,0.08)";
    const name    = playerNames[slot] || `P${slot + 1}`;

    const x1 = (ix1 / 100) * W;
    const y1 = (iy1 / 100) * H;
    const bw = ((ix2 - ix1) / 100) * W;
    const bh = ((iy2 - iy1) / 100) * H;
    if (bw < 4 || bh < 4) continue;

    ctx.save();
    ctx.globalAlpha = alpha;
    ctx.strokeStyle = stroke;
    ctx.lineWidth   = 2.5;
    // Dashed outline for stale boxes makes it obvious they're interpolated
    // from a cached position rather than a fresh detection.
    ctx.setLineDash(isLive ? [] : [4, 3]);
    ctx.fillStyle   = fill;
    ctx.beginPath();
    ctx.rect(x1, y1, bw, bh);
    ctx.fill();
    ctx.stroke();
    ctx.setLineDash([]);

    // Corner accents
    const cs = Math.min(bw, bh) * 0.22;
    ctx.lineWidth = 2.5;
    ([[x1, y1, 1, 1], [x1+bw, y1, -1, 1], [x1, y1+bh, 1, -1], [x1+bw, y1+bh, -1, -1]] as [number,number,number,number][]).forEach(([cx, cy, dx, dy]) => {
      ctx.beginPath();
      ctx.moveTo(cx + dx * cs, cy);
      ctx.lineTo(cx, cy);
      ctx.lineTo(cx, cy + dy * cs);
      ctx.stroke();
    });

    ctx.font = "bold 12px sans-serif";
    const txtW = ctx.measureText(name).width + 12;
    ctx.fillStyle = stroke;
    ctx.fillRect(x1, y1 - 22, txtW, 22);
    ctx.fillStyle = "white";
    ctx.fillText(name, x1 + 6, y1 - 6);
    ctx.restore();
  }
  void slotsSeenThisFrame; // silence unused — kept for future overlay diagnostics
}


// ── Main component ────────────────────────────────────────────────────────────

/** The live picture. It comes from the analysis, a few seconds behind the
 *  camera, with players and ball already drawn in. Reconnects by itself. */
function LiveView({ matchId, running }: { matchId: string; running: boolean }) {
  const [n, setN] = useState(0);
  const src = `${API_URL}/live-view/${matchId}?token=${encodeURIComponent(localStorage.getItem("token") || "")}&n=${n}`;
  const ref = useRef<HTMLImageElement>(null);
  const [frozen, setFrozen] = useState(false);
  useEffect(() => { if (!running) setFrozen(true); }, [running]);
  return <img ref={ref} src={src} alt="Live match" className="absolute inset-0 w-full h-full object-contain"
    onError={() => { if (!frozen) setTimeout(() => setN(v => v + 1), 1500); }} />;
}

export default function LiveDashboard({ filename, youtubeUrl, rtmpUrl, players, videoFile, matchDetails, courtId, clubId: clubIdProp }: Props) {
  const navigate = useNavigate();
  const { addMatch, players: playerList, reloadMatch, patchMatch } = useAppData();

  const videoRef = useRef<HTMLVideoElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const rafRef = useRef<number>(0);

  const esRef = useRef<EventSource | null>(null);
  const startRef = useRef<number>(Date.now());
  const sseVidRef = useRef<string>("");
  const sseCardsRef = useRef<PlayerCardData[]>([]);
  const sseMatchIdRef = useRef<string | null>(null);
  // FIX-H9: once the backend sends 'complete', remember that fact. onerror
  // must not auto-reconnect to a match_id whose pipeline is already finished,
  // and the Retry button must not re-subscribe to a dead publisher.
  const hasCompletedRef = useRef<boolean>(false);
  
  // Member shown in each slot [near left, near right, far left, far right],
  // as chosen on the positioning screen
  const [slotIds, setSlotIds] = useState<(string | undefined)[]>([players?.p1, players?.p2, players?.p3, players?.p4]);
  const slotIdsRef = useRef(slotIds);
  useEffect(() => { slotIdsRef.current = slotIds; }, [slotIds]);
  // Newest analysed frame number; playback waits for it when it catches up
  const analysedRef = useRef<number>(-1);
  const [liveStream, setLiveStream] = useState(false);     // a match being played right now
  const [offline, setOffline] = useState(false);
  const [progressPct, setProgressPct] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const pipelineActiveRef = useRef(false);
  // FIX-H13: per-slot last-known bbox cache so missing detections don't cause
  // a player's box to disappear for a frame. Renderer reads + updates this.
  const slotCacheRef = useRef<Record<number, SlotSnapshot>>({});
  // FIX-H16: matching ball snapshot cache for interpolation. useRef gives us
  // exactly { current: BallSnapshot | null } which is what renderTrackers
  // expects for mutable ball state that survives across RAF ticks.
  const ballCacheRef = useRef<BallSnapshot | null>(null);

  const [autoScore, setAutoScore] = useState<AutoScore | null>(null);
  const frameStore = useRef<Map<number, FramePayload>>(new Map());
  const videoFPS = useRef<number>(8);   // matches CV pipeline default — updated by SSE metadata
  const videoW = useRef<number>(1280);
  const videoH = useRef<number>(720);

  // ── phases ──────────────────────────────────────────────────────────────────
  const [phase, setPhase] = useState<"calibrating" | "positioning" | "starting" | "buffering" | "ready" | "live">("calibrating");
  const [bufferProgress, setBufferProgress] = useState(0);
  const [bufferMessage, setBufferMessage] = useState("Initialising…");
  const [bufferFrames, setBufferFrames] = useState(0);
  const [bufferTarget, setBufferTarget] = useState(0);

  // ── startup checklist (first 15s before SSE data arrives) ───────────────────
  const [startupElapsed, setStartupElapsed] = useState(0);
  const startupTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  // ── calibration ─────────────────────────────────────────────────────────────
  const [calibPts, setCalibPts] = useState<CalibrationPoint[]>([]);
  const [calibrationFrame, setCalibrationFrame] = useState<string | undefined>();
  const [frameLoading, setFrameLoading] = useState(false);
  const [frameRatio, setFrameRatio] = useState(16 / 9);
  // FIX-2: expose frame fetch errors + retry source
  const [frameError, setFrameError] = useState<string | null>(null);
  const [frameSrc, setFrameSrc] = useState<string>('');
  const [videoUrl, setVideoUrl] = useState<string | undefined>();

  // ── live state ───────────────────────────────────────────────────────────────
  const [isConnected, setIsConnected] = useState(false);
  const [cvError, setCvError] = useState<string | null>(null);
  const [showTrackers, setShowTrackers] = useState(true);
  const [isPaused, setIsPaused] = useState(false);
  const isConnectingPhase = phase === "calibrating" || phase === "positioning" || phase === "starting";
  const isPausedRef = useRef(false);
  const [matchStopped, setMatchStopped] = useState(false);
  const [liveMatchId, setLiveMatchId] = useState<string | null>(null);
  const [pipelineActive, setPipelineActive] = useState(false);
  const [pipelineStatus, setPipelineStatus] = useState("");
  useEffect(() => { pipelineActiveRef.current = pipelineActive; }, [pipelineActive]);

  // ── analytics state ──────────────────────────────────────────────────────────
  const [elapsedSec, setElapsedSec] = useState(0);
  const [timerActive, setTimerActive] = useState(false);
  const [maxSpeed, setMaxSpeed] = useState(0);
  const [totalDist, setTotalDist] = useState(0);
  const [shotLog, setShotLog] = useState<Array<{ type: string; player: string; ts: number; speed?: number }>>([]);
  const [playerCards, setPlayerCards] = useState<PlayerCardData[]>([]);
  // FIX-5: reactive currentTime so seek bar and timestamp update live
  const [currentTime, setCurrentTime] = useState(0);
  const [activeHeatmapTab, setActiveHeatmapTab] = useState<number>(0);

  const sourceName = rtmpUrl ? "RTMP Live" : youtubeUrl ? "YouTube" : filename || "Video";

  // ── helpers ──────────────────────────────────────────────────────────────────
  const toEmbed = (raw: string) => {
    const m = raw.match(/(?:youtube\.com\/watch\?v=|youtu\.be\/)([^&\s]+)/) ||
      raw.match(/youtube\.com\/embed\/([^?&\s]+)/);
    return m ? `https://www.youtube.com/embed/${m[1]}?autoplay=1&controls=1&rel=0` : null;
  };

  // FIX-2: fetchFrame now surfaces errors and stores the source for retry
  const fetchFrame = useCallback(async (src: string) => {
    setFrameLoading(true);
    setFrameError(null);
    setFrameSrc(src);
    try {
      const token = localStorage.getItem("token") || "";
      const res = await fetch(`${API_URL}/frame?url=${encodeURIComponent(src)}`,
        { headers: token ? { Authorization: `Bearer ${token}` } : {} });
      if (res.ok) {
        const d = await res.json();
        if (d.frame) {
          setCalibrationFrame(d.frame);
          setFrameError(null);
        } else {
          setCalibrationFrame(undefined);
          setFrameError(d.error || d.message || "Could not extract frame from source");
        }
      } else {
        setCalibrationFrame(undefined);
        setFrameError(`Server error ${res.status} — frame extraction failed`);
      }
    } catch (e) {
      setCalibrationFrame(undefined);
      setFrameError("Network error — is the backend running?");
    } finally {
      setFrameLoading(false);
    }
  }, []);

  useEffect(() => {
    if (rtmpUrl) { setVideoUrl(undefined); fetchFrame(rtmpUrl); }
    else if (youtubeUrl) { const e = toEmbed(youtubeUrl); if (e) setVideoUrl(e); fetchFrame(youtubeUrl); }
    else if (videoFile) {
      const u = URL.createObjectURL(videoFile); setVideoUrl(u);
      if (filename) fetchFrame(`${MEDIA_URL}/media/uploads/${filename}`);
      else setCalibrationFrame(undefined);
      return () => URL.revokeObjectURL(u);
    } else if (filename) {
      const src = `${MEDIA_URL}/media/uploads/${filename}`; setVideoUrl(src); fetchFrame(src);
    }
  }, [filename, youtubeUrl, rtmpUrl, videoFile, fetchFrame]);

  // ── timer ───────────────────────────────────────────────────────────────────
  useEffect(() => {
    if (!timerActive) return;
    const iv = setInterval(() => setElapsedSec(Math.floor((Date.now() - startRef.current) / 1000)), 1000);
    return () => clearInterval(iv);
  }, [timerActive]);

  // ── early courtId validation ─────────────────────────────────────────────────
  useEffect(() => {
    console.log('[LiveDashboard] Component mounted with props:', {
      courtId,
      clubId: clubIdProp,
      players: players ? Object.values(players).filter(Boolean) : [],
      hasFilename: !!filename,
      hasYoutubeUrl: !!youtubeUrl,
      hasRtmpUrl: !!rtmpUrl,
      hasVideoFile: !!videoFile,
    });

    // Warn early if courtId is missing
    if (!courtId || courtId.trim() === '') {
      console.warn('[LiveDashboard] ⚠️ WARNING: courtId is missing or empty! This will cause an error when Play button is clicked.');
      setCvError('⚠️ No court selected — you will not be able to start playback. Go back to the dashboard and select a court.');
    }
  }, [courtId, clubIdProp, filename, youtubeUrl, rtmpUrl, videoFile]);

  // ── canvas tracker render loop ───────────────────────────────────────────────
  const playerNames = useMemo(() => {
    return slotIds.map(id => playerList?.find(p => p.id === id)?.name);
  }, [slotIds, playerList]);

  const lastRenderFrame = useRef<number>(-1);
  const runRenderLoop = useCallback(() => {
    const video = videoRef.current;
    const canvas = canvasRef.current;
    if (!video || !canvas || !showTrackers) {
      rafRef.current = requestAnimationFrame(runRenderLoop);
      return;
    }
    const rect = video.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) {
      rafRef.current = requestAnimationFrame(runRenderLoop);
      return;
    }
    // Lay the canvas exactly over the visible picture (the video is
    // letterboxed inside its box), so percentages hit the right pixels.
    const vw = video.videoWidth || 16, vh = video.videoHeight || 9;
    const fit = Math.min(rect.width / vw, rect.height / vh);
    const cw = Math.round(vw * fit), ch = Math.round(vh * fit);
    if (canvas.width !== cw || canvas.height !== ch) {
      canvas.width = cw;
      canvas.height = ch;
    }
    canvas.style.width = `${cw}px`;
    canvas.style.height = `${ch}px`;
    canvas.style.left = `${Math.round((rect.width - cw) / 2)}px`;
    canvas.style.top = `${Math.round((rect.height - ch) / 2)}px`;
    // Playback never stops for the analysis. If this computer is a little
    // behind, the video runs slightly slower until there is a reserve again.
    if (pipelineActiveRef.current && analysedRef.current >= 0 && !video.paused) {
      const ahead = analysedRef.current / videoFPS.current - video.currentTime;
      const rate = ahead > 3 ? 1 : ahead > 1.5 ? 0.9 : ahead > 0.5 ? 0.75 : 0.6;
      if (rate < video.playbackRate || ahead > 5 || rate === video.playbackRate) {
        if (video.playbackRate !== rate) video.playbackRate = rate;
      }
    } else if (video.playbackRate !== 1) {
      video.playbackRate = 1;
    }
    // FIX-H16: call renderTrackers on *every* RAF tick so interpolation
    // animates smoothly between 8fps CV payloads at 60fps display. The
    // payloadIsNew flag tells the renderer whether to mutate the caches
    // (prev ← cur, cur ← new) or keep them stable for a continuing lerp.
    const frameNo = Math.round(video.currentTime * videoFPS.current);
    let payload: FramePayload | null = null;
    let payloadIsNew = false;

    if (frameNo !== lastRenderFrame.current) {
      // Nearest-frame lookup: exact match first, then closest stored frame
      payload = frameStore.current.get(frameNo) || null;
      // A neighbouring frame will do; anything older would show boxes where
      // the players no longer are.
      for (let d = 1; !payload && d <= 3; d++) {
        payload = frameStore.current.get(frameNo - d) || frameStore.current.get(frameNo + d) || null;
      }
      // After a jump in the video, don't glide in from the old place
      if (lastRenderFrame.current >= 0 && Math.abs(frameNo - lastRenderFrame.current) > videoFPS.current) {
        slotCacheRef.current = {};
        ballCacheRef.current = null;
      }
      lastRenderFrame.current = frameNo;
      payloadIsNew = !!payload;
    } else {
      // Same frame as last tick — don't re-mutate the cache; let the lerp keep
      // animating toward the target bbox. Pass null payload + false flag so
      // the renderer just redraws from cache.
      payload = null;
      payloadIsNew = false;
    }

    renderTrackers(
      canvas,
      payload,
      playerNames,
      slotCacheRef.current,
      ballCacheRef,
      payloadIsNew,
      video.paused ? 1 : INTERP_MS,
    );
    rafRef.current = requestAnimationFrame(runRenderLoop);
  }, [showTrackers, players, playerNames]);

  useEffect(() => {
    rafRef.current = requestAnimationFrame(runRenderLoop);
    return () => cancelAnimationFrame(rafRef.current);
  }, [runRenderLoop]);

  const lastAnalyticsUpdate = useRef<number>(0);
  const distRef = useRef<number[]>([0, 0, 0, 0]);
  const updateAnalytics = useCallback((payload: FramePayload) => {
    const now = Date.now();
    // Throttle analytics updates to 5fps (200ms) for non-event frames,
    // but always process frames that have events
    const hasEvents = payload.events && payload.events.length > 0;
    if (!hasEvents && now - lastAnalyticsUpdate.current < 200) return;
    lastAnalyticsUpdate.current = now;

    if (payload.players?.length) {
      // Auto-initialize playerCards from first frame if not yet set
      // (happens when user skips positioning step or cards weren't created)
      setPlayerCards(prev => {
        if (prev.length === 0 && payload.players.length > 0) {
          return [0, 1, 2, 3].map(slot => ({
            id: slotIdsRef.current[slot] || `p${slot}`,
            name: playerList?.find(p => p.id === slotIdsRef.current[slot])?.name || `P${slot + 1}`,
            team: slot < 2 ? 1 : 2,
            distance: 0, shots: 0, speed: 0, topSpeed: 0, positionHistory: [],
          }));
        }
        return prev;
      });

// BUG-1 FIX: setPlayerCards() wrapper was missing — the arrow function was a
      // dangling expression that evaluated to void every frame. Player distances,
      // speeds, and heatmap positionHistory were therefore NEVER updated.
      setPlayerCards(prev => prev.map((card, idx) => {
        const p = payload.players.find(pl => Number(pl.tracking_id) === idx);
        if (!p) return card;

        // pos_3d = place on the court in % of its width and length; missing
        // while the court is unknown, and then there is nothing to plot
        const pos3d = p.pos_3d;

        // Distance: prefer backend cumulative distance_m (already in metres)
        const backendTotalDist = p.distance_m;
        const backendSpeed = p.speed_kmh;
        const newSpd = backendSpeed ?? card.speed;

        return {
          ...card,
          positionHistory: pos3d ? [...card.positionHistory, pos3d].slice(-3000) : card.positionHistory,
          distance: backendTotalDist != null && backendTotalDist > 0 ? backendTotalDist : card.distance,
          speed: newSpd,
          topSpeed: Math.max(card.topSpeed, newSpd),
        };
      }));

      // Total distance = sum of all players' cumulative backend distances
      // (kept per slot: a player who is hidden for a moment still counts)
      payload.players.forEach(pl => { distRef.current[pl.id] = pl.distance_m || distRef.current[pl.id] || 0; });
      setTotalDist(distRef.current.reduce((a, b) => a + b, 0));
    }

    // Shot feed: from stage7 events (event_type) + ball speed spikes
    payload.events?.forEach(evt => {
      // Stage7 uses event_type (FOREHAND, BACKHAND, SMASH, SERVE, LOB, VOLLEY)
      const shotType = evt.shot_type || (evt as any).event_type;
      if (shotType && shotType !== 'BOUNCE') {
        const pid = evt.player_id ?? (evt as any).tracking_id;
        const name = playerList?.find(pl => pl.id === slotIdsRef.current[pid])?.name
          || (pid != null ? `P${pid + 1}` : 'Unknown');
        const speed = evt.speed || 0;
        if (speed) setMaxSpeed(p => Math.max(p, speed));
        // ts = time in the video, so the match page can show a real timeline
        setShotLog(prev => [
          { type: String(shotType).toLowerCase(), player: name, ts: Math.round((payload.video_time ?? 0) * 1000), speed },
          ...prev,
        ]);
        setPlayerCards(prev => prev.map((c, i) => i === pid ? { ...c, shots: c.shots + 1 } : c));
      }
    });

  }, [playerList]);

  // ── SSE ─────────────────────────────────────────────────────────────────────
  const reconnectAttemptsRef = useRef(0);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const openSSE = useCallback((src: string, cards: PlayerCardData[], matchId?: string) => {
    sseVidRef.current = src; sseCardsRef.current = cards;
    sseMatchIdRef.current = matchId ?? null;
    esRef.current?.close(); setIsConnected(false);
    if (reconnectTimerRef.current) { clearTimeout(reconnectTimerRef.current); reconnectTimerRef.current = null; }

    // BUG-2 FIX: EventSource cannot send Authorization headers (browser spec).
    // The backend SSE endpoint performs db.match.find_unique() which needs auth.
    // Pass the JWT as a ?token= query param — the backend already declares it
    // (sse.py line 37: token: Optional[str] = Query(None)).
    const _sseToken = localStorage.getItem('token') || '';
    const _baseUrl = matchId
      ? `${SSE_URL}?match_id=${matchId}`
      : `${SSE_URL}?url=${encodeURIComponent(src)}`;
    const url = _sseToken ? `${_baseUrl}&token=${encodeURIComponent(_sseToken)}` : _baseUrl;

    console.log("🔌 SSE →", _baseUrl, matchId ? `(match: ${matchId})` : '', _sseToken ? '(auth ✓)' : '(no token ⚠️)');
    const es = new EventSource(url);
    esRef.current = es;
    es.onopen = () => {
      setIsConnected(true);
      setCvError(null);
      reconnectAttemptsRef.current = 0;
      // BUG-9 FIX: openSSE is now called while still in "positioning" phase
      // (the launch block moved SSE open BEFORE processMatch to fix BUG-3).
      // Transition to "starting" from positioning OR from live (reconnect).
      // Never override "buffering" or "ready" — data is already flowing.
      setPhase(prev =>
        prev === "positioning" || prev === "starting" ? "starting" : prev
      );
      setStartupElapsed(0);
      if (startupTimerRef.current) clearInterval(startupTimerRef.current);
      startupTimerRef.current = setInterval(() => {
        setStartupElapsed(s => s + 1);
      }, 1000);
    };

    es.onmessage = (ev) => {
      let d: CVMessage;
      try { d = JSON.parse(ev.data); } catch { return; }

      if (d.type === "connected") return;

      if (d.type === "metadata") {
        if (d.fps) videoFPS.current = d.fps;
        if (d.width) videoW.current = d.width;
        if (d.height) videoH.current = d.height;
        if ((d as any).is_live) setLiveStream(true);
        return;
      }

      if (d.type === "buffering") {
        // Real data arrived — stop the startup checklist
        if (startupTimerRef.current) { clearInterval(startupTimerRef.current); startupTimerRef.current = null; }
        setPhase("buffering");
        setBufferProgress(d.progress ?? 0);
        setBufferFrames(d.frames_buffered ?? 0);
        setBufferTarget(d.target_frames ?? 0);
        setBufferMessage(d.message || `Pre-processing analysis…`);
        videoRef.current?.pause();
        return;
      }

      if (d.type === "buffer_ready") {
        setPhase("ready");
        setBufferProgress(100);
        setBufferMessage("Analysis ready — click Play to start");
        return;
      }

      if (d.type === "models_ready") { console.log("🧠 Models:", d.status); return; }
      if (d.type === "court_ready") { console.log(`🏟️ Homography: ${d.homography ? '✅' : '⚠️'}`); return; }
      if (d.type === "status") {
        if (d.message) setPipelineStatus(d.message);
        if (typeof d.progress === "number") setProgressPct(d.progress);
        if ((d as any).is_live) setLiveStream(true);
        setOffline(!!(d as any).offline);
        return;
      }

      // Shot events from stage7 — forward directly to shot feed.
      // FIX-H6: cast to any when reading event-shaped fields — shot_type /
      // player_id / speed live outside the discriminated CVMessage union so
      // TS can't narrow them here.
      if (d.type === "shot_event" || d.type === "match_event") {
        const de = d as any;
        const shotType = de.shot_type || de.event_type || "SHOT";
        if (shotType && shotType !== "BOUNCE") {
          const playerIds = slotIdsRef.current;
          const pid = de.player_id ?? de.tracking_id;
          const pidNum = pid != null ? Number(pid) : undefined;
          const name = (pidNum != null && playerIds[pidNum] != null)
            ? (playerList?.find(pl => pl.id === playerIds[pidNum])?.name || `P${pidNum + 1}`)
            : (pidNum != null ? `P${pidNum + 1}` : "Unknown");
          setShotLog(prev => [
            { type: String(shotType).toLowerCase(), player: name, ts: Date.now(), speed: de.speed || 0 },
            ...prev,
          ].slice(0, 30));
          setPlayerCards(prev => prev.map((c, i) => i === pidNum ? { ...c, shots: c.shots + 1 } : c));
        }
        return;
      }
      if (d.type === "complete") {
        // Pipeline finished — all frames are now in frameStore
        // FIX-H9: mark complete so onerror/Retry know not to reconnect.
        hasCompletedRef.current = true;
        setPipelineActive(false);
        setProgressPct(100);
        if ((d as any).notice) setNotice((d as any).notice);
        setPhase(prev => {
          // BUG-4 FIX: also handle "live" phase — stream can complete while already live
          // (e.g. VOD finishes uploading). Without this, auto-play never fires on reconnects.
          if (prev === "buffering" || prev === "starting" || prev === "ready" || prev === "live") {
            // Not started yet → offer Play; already playing → leave it alone
            return prev === "live" ? "live" : "ready";
          }
          return prev;
        });
        setBufferProgress(100);
        // FIX-H9: close the EventSource explicitly. The backend SSE endpoint
        // closes a moment later too, but doing it here guarantees no stray
        // onerror reconnect attempt fires in the interim. Also clear any
        // pending reconnect timer from a prior transient disconnect.
        if (reconnectTimerRef.current) {
          clearTimeout(reconnectTimerRef.current);
          reconnectTimerRef.current = null;
        }
        try { esRef.current?.close(); } catch { /* ignore */ }
        setIsConnected(false);
        return;
      }
      if (d.type === "error") {
        // FIX-H7: previously only setCvError fired, leaving phase stuck in
        // "starting" / "buffering" — the startup checklist kept animating to
        // 100% and froze. Now we explicitly drop out of any pre-live phase
        // and stop the active flag so the user gets the error banner AND a
        // usable UI back. Include phase tag from backend FIX-B6 in the
        // surfaced message.
        const de = d as any;
        const phaseTag = de.phase ? ` [phase: ${de.phase}]` : "";
        setCvError((de.message || "CV pipeline error") + phaseTag);
        setPipelineActive(false);
        setPhase(prev =>
          (prev === "starting" || prev === "buffering") ? "ready" : prev
        );
        setBufferProgress(100);
        setBufferMessage("Pipeline error — see banner above");
        return;
      }

      if (d.frame_number !== undefined) {
        const fn = d.frame_number;
        if (d.fps) videoFPS.current = d.fps;       // exact rate: overlay and video stay in step
        analysedRef.current = Math.max(analysedRef.current, fn);
        const prev = frameStore.current.get(fn);
        // Merge partial SSE payloads (ball-only from stage 3, then player-only from stage 4). JSON `null` uses ?? so we keep prior ball/players.
        const payload: FramePayload = {
          frame_number: fn,
          timestamp: prev?.timestamp ?? Date.now(),
          video_time: (d as any).video_time,
          ball: d.ball ?? prev?.ball ?? null,
          players: d.players ?? prev?.players ?? [],
          events: d.events ?? prev?.events ?? [],
        };
        frameStore.current.set(fn, payload);

        // Force immediate canvas re-render if this frame is currently displayed
        const currentFrame = Math.round((videoRef.current?.currentTime || 0) * videoFPS.current);
        if (Math.abs(fn - currentFrame) <= 3) {
          // Reset lastRenderFrame so the render loop picks up the new data
          lastRenderFrame.current = -1;
        }

        // Keep the whole match, so that seeking back shows the overlay again;
        // only on extremely long sessions drop what lies far behind.
        const evictBefore = currentFrame - Math.round(videoFPS.current * 60);
        if (!videoRef.current) {                   // live picture: nothing to seek back to
          if (frameStore.current.size > 600) {
            for (const k of frameStore.current.keys()) {
              if (k > fn - 300) break;
              frameStore.current.delete(k);
            }
          }
        } else if (evictBefore > 0 && frameStore.current.size > 80000) {
          for (const k of Array.from(frameStore.current.keys())) {
            if (k < evictBefore) frameStore.current.delete(k);
            else break;
          }
        }

        updateAnalytics(payload);

        for (const ev of (payload.events ?? []) as any[]) {
          if (ev?.type === "score" && ev.score) setAutoScore(ev.score);
        }

        if (fn >= 0) {
          if (startupTimerRef.current) { clearInterval(startupTimerRef.current); startupTimerRef.current = null; }
          setBufferFrames(frameStore.current.size);

          // LiveCVPipeline streams frames in real-time — transition to "ready"
          // as soon as the FIRST real frame arrives so the user can play immediately.
          // The 2-second buffer was designed for batch pipelines that dump all
          // frames at once; for live streaming it just adds unnecessary delay.
          // (a file waits for a few seconds of reserve, see runRenderLoop)
          setPhase(prev => (prev === "starting" || prev === "buffering") ? "ready" : prev);
        }
      }
    };

    es.onerror = () => {
      setIsConnected(false);
      if (es.readyState === EventSource.CLOSED) {
        // Stream ended cleanly (server closed after 'complete') — not an error
        console.log("SSE stream closed cleanly");
        return;
      }
      // Only reconnect if pipeline is still active (not completed)
      if (matchStopped) return;
      // FIX-H9: if we already received 'complete', this onerror is just the
      // backend tearing down its end of the SSE. Don't reconnect — the
      // publisher is gone and a reconnect would show a permanent spinner.
      if (hasCompletedRef.current) {
        console.log("SSE error after pipeline complete — not reconnecting");
        return;
      }
      const attempt = reconnectAttemptsRef.current;
      // a running match is worth waiting for; only give up early when none is
      const MAX_ATTEMPTS = pipelineActiveRef.current ? Infinity : 3;
      if (attempt < MAX_ATTEMPTS) {
        const delay = Math.min(1000 * 2 ** Math.min(attempt, 3), 8000); // 1s, 2s, 4s, 8s, 8s…
        reconnectAttemptsRef.current = attempt + 1;
        console.warn(`SSE error (attempt ${attempt + 1}/${MAX_ATTEMPTS}), retrying in ${delay}ms…`);
        if (attempt >= 2) setPipelineStatus("Connection lost, reconnecting");
        reconnectTimerRef.current = setTimeout(() => {
          if (sseVidRef.current) openSSE(sseVidRef.current, sseCardsRef.current, sseMatchIdRef.current ?? undefined);
        }, delay);
      } else {
        setCvError("CV pipeline connection lost. Please check the backend is running, then use the Retry button.");
      }
    };
  }, [updateAnalytics]);

  useEffect(() => () => {
    esRef.current?.close();
    cancelAnimationFrame(rafRef.current);
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    if (startupTimerRef.current) clearInterval(startupTimerRef.current);
  }, []);

  // ── calibration handlers ─────────────────────────────────────────────────────
  const handleCalibComplete = useCallback(async (pts: CalibrationPoint[]) => {
    // BUG-FIX (Bug 1+2): Persist calibration points to backend so Stage 2 can use them.
    // Without this, the 12-point calibration was purely visual and had no effect on CV output.
    calibratedRef.current = true;
    if (courtId) {
      const token = localStorage.getItem('token') || '';
      try {
        await fetch(`${API_URL}/courts/${courtId}/calibration`, {
          method: 'PATCH',
          headers: {
            'Content-Type': 'application/json',
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
          },
          body: JSON.stringify({ points: pts, width: 1920, height: 1080 }),
        });
        console.log('[LiveDashboard] Calibration points saved to backend:', pts.length);
      } catch (err) {
        // Non-fatal — stage 2 will fall back to Hough detection
        console.warn('[LiveDashboard] Failed to save calibration points:', err);
      }
    }
    setPhase("positioning");
  }, [courtId]);

  const calibratedRef = useRef(false);
  const handleCalibUndo = useCallback(() => setCalibPts(p => p.slice(0, -1)), []);
  const handleCalibReset = useCallback(() => setCalibPts([]), []);

  // ── positioning confirmed → launch ───────────────────────────────────────────
  // FIX-H8: guard against double-click / double-invoke. Previously a rapid
  // second click would fire processMatch twice, the backend would reject the
  // second call with 409 CONFLICT, and the UI would silently swallow the
  // error while the first run proceeded. We now track "is launching" in a
  // ref so the second call is a no-op.
  const launchingRef = useRef(false);
  const handlePositioningConfirm = useCallback(async (playerMap: PositionMap) => {
    if (launchingRef.current) {
      console.warn('[LiveDashboard] Positioning confirm ignored — launch already in progress');
      return;
    }
    launchingRef.current = true;
    console.log('[LiveDashboard] Positioning confirmed with map:', playerMap);
    const ids = [
      playerMap.nearLeft || players?.p1, playerMap.nearRight || players?.p2,
      playerMap.farLeft || players?.p3, playerMap.farRight || players?.p4,
    ];
    setSlotIds(ids);
    const cards: PlayerCardData[] = ids.map((id, idx) => ({
      id: id || `p${idx}`,
      name: playerList?.find(p => p.id === id)?.name || `P${idx + 1}`,
      team: idx < 2 ? 1 : 2, distance: 0, shots: 0, speed: 0, topSpeed: 0, positionHistory: [],
    }));
    setPlayerCards(cards);
    frameStore.current.clear();
    analysedRef.current = -1;
    distRef.current = [0, 0, 0, 0];
    setNotice(null);

    const launch = async () => {
      try {
        startRef.current = Date.now();

        console.log('[LiveDashboard] Positioning confirmed. courtId:', courtId, 'players:', players);

        // Phase 1 Fix: guard missing courtId before any async work
        if (!courtId || courtId.trim() === '') {
          setPhase("positioning");
          setCvError('❌ No court selected. Please go back to the dashboard and select a court before starting playback.');
          console.error('[LiveDashboard] Court ID validation failed:', { courtId, isEmpty: !courtId });
          return;
        }

        const token = localStorage.getItem('token') || '';

        // Use clubId passed directly from the dashboard (fastest path).
        // Only fall back to the API lookup if it wasn't provided.
        const clubIdToUse = clubIdProp || await getClubIdFromCourt(courtId);

        if (!clubIdToUse || clubIdToUse.trim() === '') {
          setPhase("positioning");
          setCvError(`❌ No club found for court "${courtId}". The court may not exist or may not belong to your club. Please go back and select a valid court.`);
          console.error('[LiveDashboard] Club ID lookup failed:', { courtId, clubIdProp, clubIdToUse });
          return;
        }

        console.log('[LiveDashboard] Court-Club mapping resolved:', { courtId, clubIdToUse });

        const matchPayload = {
          courtId: courtId || undefined,
          title: matchDetails?.title || "Live Match",
          scheduledAt: new Date().toISOString(),
          videoSourceType: rtmpUrl ? 'RTMP' : (youtubeUrl ? 'YOUTUBE' : 'UPLOAD'),
          // BUG-FIX: pass videoUrl so stage1 ingestion knows where to find the video file
          videoUrl: rtmpUrl || youtubeUrl || (filename ? `${MEDIA_URL}/media/uploads/${filename}` : undefined),
          metadata: {
            team1: [players?.p1 || "", players?.p2 || ""],
            team2: [players?.p3 || "", players?.p4 || ""],
            level: matchDetails?.level,
            location: matchDetails?.location,
            notes: matchDetails?.notes,
            deuceRule: matchDetails?.deuceRule || undefined,
          },
        };

        const createdMatch = await fetch(`${API_URL}/clubs/${clubIdToUse}/matches`, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify(matchPayload),
        }).then(res => {
          if (!res.ok) {
            return res.text().then(err => { throw new Error(`Match creation failed (${res.status}): ${err}`); });
          }
          return res.json();
        });

        const matchId = createdMatch.id;
        setLiveMatchId(matchId);
        console.log('✅ Match created:', matchId);

        addMatch({
          title: matchDetails?.title || "Live Match",
          level: matchDetails?.level,
          location: matchDetails?.location,
          notes: matchDetails?.notes,
          date: new Date().toISOString().split("T")[0],
          duration: 0,
          team1: [players?.p1 || "", players?.p2 || ""],
          team2: [players?.p3 || "", players?.p4 || ""],
          scoreTeam1: 0,
          scoreTeam2: 0,
          sets: [],
          status: "processing",
          courtId: courtId || undefined,
          videoSource: rtmpUrl || filename || youtubeUrl,
        } as any);

        try {
          const normalizedPlayerMap: Record<string, string> = {};
          // New team-based positioning uses nearLeft/nearRight/farLeft/farRight.
          // Convert to old backend slot mapping p0..p3 so assign_players_to_match works.
          const orderedSlots = ['nearLeft', 'nearRight', 'farLeft', 'farRight'] as const;
          const rawMap = playerMap as unknown as Record<string, string>;
          orderedSlots.forEach((slot, idx) => {
            const mid = rawMap[slot];
            if (mid) {
              normalizedPlayerMap[`p${idx}`] = mid;
            }
          });
          // Backwards compatibility: if map already uses p0..p3, keep it
          if (Object.keys(normalizedPlayerMap).length === 0) {
            Object.assign(normalizedPlayerMap, rawMap);
          }

          await api.assignPlayersToMatch(matchId, normalizedPlayerMap);
          console.log('✅ Player mapping saved:', normalizedPlayerMap);
        } catch (err) {
          console.error('Failed to save player mapping:', err);
        }

        // BUG-3 FIX: Open SSE FIRST so the Redis subscriber is registered
        // BEFORE the CV pipeline starts publishing. In fakeredis mode (local dev),
        // messages published with NO active subscriber are dropped forever.
        // Previously, SSE opened 500ms AFTER processMatch fired — guaranteed race.
        const vidParam = rtmpUrl || youtubeUrl || (filename ? `${MEDIA_URL}/media/uploads/${filename}` : "");
        setPipelineActive(true);
        setTimerActive(true);
        document.title = `⚡ ${matchDetails?.title || "Live"} — PadelEngine`;
        // Open SSE now — phase transitions (starting → buffering → ready → live)
        // are driven by the SSE onmessage handler below. DO NOT force "live" here.
        openSSE(vidParam, cards, matchId);
        // Give the SSE endpoint 800ms to subscribe to Redis channels BEFORE
        // the pipeline starts publishing. Real Redis needs <1ms; fakeredis ~50ms.
        await new Promise(resolve => setTimeout(resolve, 800));

        // BUG-9 FIX: Do NOT setPhase("live") here. The phase FSM is driven by
        // SSE messages: "starting" → (first frames) → "buffering" → "ready" → "live".
        // Forcing "live" immediately skips the startup checklist and shows all-zeros.

        try {
          const job = await api.processMatch(matchId, {
            stages: [
              "ingestion", "court_detection", "ball_tracking", "player_tracking",
              "event_recognition", "analytics",
            ],
            config: {
              // points clicked just now, or automatic court detection
              use_calibration: calibratedRef.current,
            },
          });
          console.log('🚀 CV pipeline started:', job);

          const pollJob = async () => {
            let completed = false;
            let attempts = 0;
            const MAX_ATTEMPTS = 7200;
            while (!completed && attempts < MAX_ATTEMPTS) {
              await new Promise(resolve => setTimeout(resolve, 3000));
              attempts++;
              try {
                const status = await api.getJobStatus(job.job_id);
                console.log('📊 CV Job progress:', status.progress, '% -', status.status);
                if (["COMPLETED", "FAILED", "CANCELLED"].includes(status.status)) {
                  completed = true;
                  if (status.error) console.error('❌ CV processing failed:', status.error);
                }
              } catch (err) {
                console.error('Failed to poll job status:', err);
                completed = true;
              }
            }
          };
          pollJob();
        } catch (err) {
          console.error('Failed to trigger CV pipeline:', err);
          setPipelineActive(false);
          setPhase("ready");
          setCvError(`The analysis could not be started: ${err instanceof Error ? err.message : err}`);
        }

      } catch (err) {
        console.error("Failed to start CV:", err);
        setCvError("Failed to create match record");
      } finally {
        // FIX-H8: release the re-entry guard regardless of success/failure so a
        // user can retry after a failed launch. Without this clear, a single
        // error in the launch path would permanently lock the Confirm button.
        launchingRef.current = false;
      }
    };
    launch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [players, playerList, matchDetails, filename, youtubeUrl, rtmpUrl, courtId, clubIdProp, addMatch, openSSE]);

  // ── video controls ───────────────────────────────────────────────────────────
  const handlePlay = () => {
    if (phase !== "ready" && phase !== "live") return;
    setPhase("live");
    setIsPaused(false); isPausedRef.current = false;
    videoRef.current?.play().catch(() => { });
  };
  // Start by itself as soon as a few seconds are analysed
  useEffect(() => {
    if (phase !== "ready" || matchStopped || cvError) return;
    if (rtmpUrl || liveStream || youtubeUrl) { setPhase("live"); return; }
    const iv = setInterval(() => {
      const reserve = analysedRef.current / videoFPS.current - (videoRef.current?.currentTime || 0);
      if (reserve > 4 || hasCompletedRef.current) { clearInterval(iv); handlePlay(); }
    }, 250);
    return () => clearInterval(iv);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [phase, matchStopped, cvError, liveStream, rtmpUrl, youtubeUrl]);
  const handlePause = () => {
    setIsPaused(v => { isPausedRef.current = !v; return !v; });
    if (!isPaused) videoRef.current?.pause();
    else videoRef.current?.play().catch(() => { });
  };
  const handleStop = () => {
    // FIX-H12: Full teardown on explicit Stop — previously only the video was
    // paused and the SSE closed, but:
    //   • the backend pipeline kept running (no POST to /stop-live)
    //   • pipelineActive stayed true so the header dot kept pulsing
    //   • launchingRef could still be locked from a prior launch
    //   • if the user then hit Retry, openSSE fired against a running-but-
    //     unsubscribed match and the UI wedged.
    // We now explicitly: pause video, close SSE, cancel pending reconnects,
    // mark pipeline inactive, reset the launch guard, and fire-and-forget a
    // backend stop-live call so the backend flushes stats and shuts down.
    videoRef.current?.pause();
    pipelineActiveRef.current = false;
    setMatchStopped(true);
    setPipelineActive(false);
    hasCompletedRef.current = true;
    launchingRef.current = false;
    if (reconnectTimerRef.current) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    try { esRef.current?.close(); } catch { /* ignore */ }
    setIsConnected(false);
    if (liveMatchId && !liveMatchId.startsWith('local_')) {
      const token = localStorage.getItem('token') || '';
      fetch(`${API_URL}/matches/${liveMatchId}/stop-live`, {
        method: 'POST',
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      }).catch((err) => console.warn('[LiveDashboard] stop-live failed:', err));
    }
  };
  const handleSeek = (e: React.ChangeEvent<HTMLInputElement>) => {
    const video = videoRef.current; if (!video) return;
    video.currentTime = parseFloat(e.target.value);
  };
  const handleSkip = (secs: number) => {
    const video = videoRef.current; if (!video) return;
    video.currentTime = Math.max(0, Math.min(video.duration || 0, video.currentTime + secs));
  };

  // Share dialog state — opened after a successful save so the club manager
  // can email the report to players without leaving the live page.
  const [shareOpen, setShareOpen] = useState(false);
  const [sharePlayers, setSharePlayers] = useState<SharePlayer[]>([]);

  const scoreRef = useRef<{ sets: { t1: number; t2: number }[] } | null>(null);

  // ── save ─────────────────────────────────────────────────────────────────────
  const handleSave = async () => {
    const dur = Math.max(1, Math.round(
      (analysedRef.current > 0 ? analysedRef.current / videoFPS.current : (Date.now() - startRef.current) / 1000) / 60));
    const slots = slotIds as string[];
    const stats: Record<string, any> = {};
    slots.forEach((id, i) => {
      const c = playerCards[i]; if (!id || !c) return;
      stats[id] = {
        playerId: id, shotCount: c.shots, maxSpeed: +c.topSpeed.toFixed(1),
        distance: Math.round(c.distance),
        groundstrokes: shotLog.filter(s => s.player === c.name && ['groundstroke', 'serve', 'forehand', 'backhand'].includes(s.type)).length,
        lobs: shotLog.filter(s => s.player === c.name && s.type === 'lob').length,
        smashes: shotLog.filter(s => s.player === c.name && ['smash', 'bandeja'].includes(s.type)).length,
        volleys: shotLog.filter(s => s.player === c.name && s.type === 'volley').length,
      };
    });
    document.title = 'PadelEngine';

    const meta = {
      team1: [players?.p1 || '', players?.p2 || ''],
      team2: [players?.p3 || '', players?.p4 || ''],
      playerStats: stats, shotLog, duration: dur,
      ...(scoreRef.current?.sets.length ? { sets: scoreRef.current.sets } : {}),
      title: matchDetails?.title, level: matchDetails?.level,
      location: matchDetails?.location, notes: matchDetails?.notes,
    };

    // Build the roster for the share dialog BEFORE navigating — we still
    // have access to playerList/players at this point.
    const roster: SharePlayer[] = slots.map((id, i) => ({ id, i })).filter(r => r.id).map(({ id, i }) => {
      const pl = playerList?.find(p => p.id === id);
      return {
        id,
        name : pl?.name || playerCards[i]?.name || `Player ${i + 1}`,
        email: (pl as any)?.email || null,
        team : i < 2 ? 1 : 2,
      };
    });
    setSharePlayers(roster);

    if (liveMatchId && !liveMatchId.startsWith('local_')) {
      try {
        // 1) Stop the live pipeline so it flushes PlayerStatistics rows + summary.
        try {
          const token = localStorage.getItem('token') || '';
          await fetch(`${API_URL}/matches/${liveMatchId}/stop-live`, {
            method: 'POST',
            headers: token ? { Authorization: `Bearer ${token}` } : {},
          });
        } catch (stopErr) {
          console.warn('[LiveDashboard] stop-live failed (continuing):', stopErr);
        }
        // 2) Persist UI-aggregated metadata + stats.
        await api.updateMatch(liveMatchId, { metadata: meta, duration: dur, status: 'COMPLETED' } as any);
        if (Object.keys(stats).length > 0) {
          await api.saveMatchStats(liveMatchId, stats, dur);
        }
        // FIX-H14: Optimistically update the local matches cache AND refetch
        // the canonical record. Without this, /matches/{id} rendered the
        // stale `addMatch` snapshot (all zeros) because AppDataContext never
        // rehydrated after the PUT.
        try {
          patchMatch(liveMatchId, {
            playerStats: stats as any,
            shotLog,
            duration: dur,
            status: 'completed',
          });
        } catch { /* non-fatal */ }
        // Fire-and-forget refetch so the backend-merged metadata wins
        // eventually even if the optimistic patch diverges.
        reloadMatch(liveMatchId).catch(() => { /* non-fatal */ });
        // 3) Open share dialog — do NOT navigate away yet.
        setShareOpen(true);
        return;
      } catch (e) { console.error('Save error:', e); }
    }
    const tid = await addMatch({
      title: matchDetails?.title || 'Match', level: matchDetails?.level,
      location: matchDetails?.location, notes: matchDetails?.notes,
      date: new Date().toISOString().split('T')[0], duration: dur,
      team1: [players?.p1 || '', players?.p2 || ''] as [string, string],
      team2: [players?.p3 || '', players?.p4 || ''] as [string, string],
      scoreTeam1: 0, scoreTeam2: 0, sets: [], status: 'completed',
      courtId: courtId || undefined, playerStats: stats,
      videoSource: rtmpUrl || filename || youtubeUrl, shotLog,
    } as any);
    if (typeof tid === 'string' && tid.startsWith('local_')) navigate('/matches');
    else navigate(`/matches/${tid}`);
  };

  // ─────────────────────────────────────────────────────────────────────────────
  // RENDER: CALIBRATION
  // ─────────────────────────────────────────────────────────────────────────────
  if (phase === "calibrating") return (
    <div className="min-h-screen bg-[#0d0d0d] text-white flex flex-col">
      <div className="flex-shrink-0 px-4 py-3 border-b border-[#393939] bg-[#111]">
        <h1 className="text-base font-bold">🎾 Court Calibration</h1>
        <p className="text-xs text-[#8d8d8d]">{sourceName} — click 12 court keypoints in order</p>
      </div>
      {/* Box = exactly the picture, so a click's percentage is the picture's percentage */}
      <div className="flex-shrink-0 w-full bg-black flex justify-center">
        <div className="relative" style={{ aspectRatio: frameRatio, width: `min(100%, calc(72vh * ${frameRatio}))` }}>
          {frameLoading && (
            <div className="absolute inset-0 flex items-center justify-center bg-black z-10">
              <Loader2 className="w-8 h-8 animate-spin text-[#0f62fe]" />
              <span className="ml-3 text-sm text-[#8d8d8d]">Extracting frame…</span>
            </div>
          )}
          {calibrationFrame ? (
            <img src={calibrationFrame} alt="Court" onLoad={e => setFrameRatio(e.currentTarget.naturalWidth / e.currentTarget.naturalHeight || 16 / 9)} className="absolute inset-0 w-full h-full object-contain" draggable={false} />
          ) : !frameLoading && (
            // FIX-2 & FIX-3: Show error with retry button instead of silent black void
            <div className="absolute inset-0 flex flex-col items-center justify-center bg-[#0a0a0a] gap-3">
              {frameError ? (
                <>
                  <AlertCircle className="w-8 h-8 text-amber-400" />
                  <p className="text-amber-400 text-sm font-semibold text-center px-8">{frameError}</p>
                  <p className="text-[#525252] text-xs text-center px-8">You can still click to place calibration points, or retry frame extraction.</p>
                  <button
                    onClick={() => frameSrc && fetchFrame(frameSrc)}
                    className="flex items-center gap-2 px-3 py-1.5 bg-amber-500/20 border border-amber-500/40 text-amber-300 text-xs hover:bg-amber-500/30 rounded"
                  >
                    <RefreshCw className="w-3 h-3" /> Retry Frame Extraction
                  </button>
                </>
              ) : (
                <p className="text-[#525252] text-sm text-center px-8">No preview — click anywhere to place calibration points</p>
              )}
            </div>
          )}
          <CourtCalibration points={calibPts} setPoints={setCalibPts} onComplete={handleCalibComplete} videoWidth={1920} videoHeight={1080} />
        </div>
      </div>
      {/* FIX-4: show court error on calibration screen if courtId lookup failed */}
      {cvError && (
        <div className="flex-shrink-0 px-4 py-3 bg-red-500/10 border-t border-red-500/30 flex items-center gap-3">
          <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0" />
          <p className="text-xs text-red-300">{cvError}</p>
          <button onClick={() => setCvError(null)} className="ml-auto text-red-400 hover:text-red-300 text-xs">Dismiss</button>
        </div>
      )}
      <CalibrationStrip points={calibPts} onUndo={handleCalibUndo} onReset={handleCalibReset} />
      <div className="px-4 py-3 bg-[#0d0d0d] flex items-center gap-3">
        <button
          onClick={() => { calibratedRef.current = false; setPhase("positioning"); }}
          className="px-3 py-1.5 bg-[#0f62fe] hover:bg-[#0353e9] text-white text-xs font-bold"
        >
          Skip — detect the court automatically
        </button>
        <span className="text-xs text-[#8d8d8d]">Works when the whole court is filmed from behind one end. Otherwise click the 12 points.</span>
      </div>
    </div>
  );

  // ─────────────────────────────────────────────────────────────────────────────
  // RENDER: POSITIONING
  // ─────────────────────────────────────────────────────────────────────────────
  if (phase === "positioning" && players) return (
    <div className="min-h-screen bg-[#0d0d0d] text-white overflow-y-auto flex flex-col">
      {/* Always show errors on the positioning screen so the user sees them */}
      {cvError && (
        <div className="flex-shrink-0 px-4 py-3 bg-red-500/10 border-b border-red-500/30 flex items-center gap-3">
          <AlertCircle className="w-4 h-4 text-red-400 flex-shrink-0" />
          <p className="text-xs text-red-300 flex-1">{cvError}</p>
          <button onClick={() => navigate('/')} className="text-xs text-red-400 underline hover:text-red-300 flex-shrink-0">← Back to dashboard</button>
          <button onClick={() => setCvError(null)} className="text-red-400 hover:text-red-300 text-xs ml-2">✕</button>
        </div>
      )}
      <PlayerPositioningStep players={players} playerList={(playerList || []).map(p => ({ ...p, photoUrl: p.photoUrl ?? undefined }))} onConfirm={handlePositioningConfirm} />
    </div>
  );

  // ─────────────────────────────────────────────────────────────────────────────
  // RENDER: STARTUP — product-quality minimal loader (FIX-H15)
  //
  // Previously this screen exposed implementation internals to end users —
  // "Loading AI models (TrackNet, YOLO)", "Building court homography",
  // "Running ball tracker (TrackNet)". Those labels leaked the tech stack
  // and made a short wait feel like a debug console.
  //
  // New design: a single warm status line paired with an indeterminate
  // shimmer and a soft forward-motion bar. The label rotates through four
  // human-friendly phases as time advances, but the UI never names a model,
  // never shows a percentage, never shows a "Xs elapsed / Ys remaining"
  // countdown (which just makes people watch a clock). Calibration + player
  // positioning remain interactive screens — only the *non-interactive*
  // waiting surfaces are simplified here.
  // ─────────────────────────────────────────────────────────────────────────────
  if (phase === "starting") {
    const STAGES = [
      { from: 0,  label: "Setting up the court" },
      { from: 8,  label: "Warming up"            },
      { from: 20, label: "Finding players"       },
      { from: 40, label: "Getting ready"         },
    ];
    const active = [...STAGES].reverse().find(s => startupElapsed >= s.from) || STAGES[0];

    return (
      <div className="min-h-screen bg-[#0d0d0d] text-white flex flex-col items-center justify-center p-6">
        <div className="w-full max-w-sm">
          {/* Title */}
          <div className="text-center mb-10">
            <h1 className="text-lg font-semibold tracking-tight text-white/90">
              {matchDetails?.title || "Live match"}
            </h1>
            <p className="mt-1 text-xs text-white/40">Preparing your match</p>
          </div>

          {/* Animated indicator — soft blue pulse ring */}
          <div className="flex items-center justify-center mb-10">
            <div className="relative w-16 h-16">
              <div className="absolute inset-0 rounded-full bg-[#0f62fe]/10 animate-[ping_2.2s_cubic-bezier(0,0,0.2,1)_infinite]" />
              <div className="absolute inset-2 rounded-full bg-[#0f62fe]/20 animate-[ping_2.2s_cubic-bezier(0,0,0.2,1)_infinite_400ms]" />
              <div className="absolute inset-4 rounded-full bg-[#0f62fe]/80 shadow-[0_0_24px_rgba(15,98,254,0.6)]" />
            </div>
          </div>

          {/* Rotating friendly status line */}
          <div className="text-center mb-6 h-5">
            <span
              key={active.label}
              className="text-sm text-white/80 animate-[fadeIn_600ms_ease-out]"
            >
              {active.label}
            </span>
          </div>

          {/* Soft indeterminate shimmer bar — no percentages, no countdown */}
          <div className="relative h-[3px] w-full overflow-hidden rounded-full bg-white/5">
            <div
              className="absolute h-full w-1/3 bg-gradient-to-r from-transparent via-[#0f62fe] to-transparent
                         animate-[shimmer_1.8s_ease-in-out_infinite]"
            />
          </div>

          <p className="mt-6 text-center text-[11px] text-white/30">
            This usually takes less than a minute.
          </p>

          {cvError && (
            <div className="mt-5 flex items-start gap-2 bg-amber-500/10 border border-amber-500/20 rounded px-3 py-2">
              <RefreshCw className="w-3.5 h-3.5 text-amber-400 mt-0.5 flex-shrink-0 animate-spin" />
              <p className="text-xs text-amber-300/90">{cvError}</p>
            </div>
          )}
        </div>

        {/* Scoped keyframes — stays local to this screen */}
        <style>{`
          @keyframes shimmer {
            0%   { transform: translateX(-120%); }
            100% { transform: translateX(420%); }
          }
          @keyframes fadeIn {
            from { opacity: 0; transform: translateY(4px); }
            to   { opacity: 1; transform: translateY(0); }
          }
        `}</style>
      </div>
    );
  }

  // ─────────────────────────────────────────────────────────────────────────────
  // RENDER: BUFFERING — minimal "almost ready" state (FIX-H15)
  //
  // Replaces the old debug-console panel that showed "TrackNet",
  // "YOLOv8 player detection", raw frame counts and ball-detection tallies.
  // Keeps a discreet progress cue so the user isn't staring at a static
  // screen, but hides all implementation details. The underlying minNeeded
  // threshold still controls when we transition to "ready" — we just don't
  // show the number.
  // ─────────────────────────────────────────────────────────────────────────────
  if (phase === "buffering") {
    const buffered  = bufferFrames;
    const minNeeded = Math.max(1, Math.round(videoFPS.current * 2));
    const pct       = Math.min(99, Math.round((buffered / minNeeded) * 100));

    return (
      <div className="min-h-screen bg-[#0d0d0d] text-white flex flex-col items-center justify-center p-6">
        <div className="w-full max-w-sm">
          {/* Title */}
          <div className="text-center mb-10">
            <h1 className="text-lg font-semibold tracking-tight text-white/90">
              {matchDetails?.title || "Live match"}
            </h1>
            <p className="mt-1 text-xs text-white/40">Almost there</p>
          </div>

          {/* Soft emerald pulse — the "ready" color */}
          <div className="flex items-center justify-center mb-10">
            <div className="relative w-16 h-16">
              <div className="absolute inset-0 rounded-full bg-emerald-500/10 animate-[ping_2s_cubic-bezier(0,0,0.2,1)_infinite]" />
              <div className="absolute inset-2 rounded-full bg-emerald-500/25 animate-[ping_2s_cubic-bezier(0,0,0.2,1)_infinite_300ms]" />
              <div className="absolute inset-4 rounded-full bg-emerald-500/80 shadow-[0_0_24px_rgba(16,185,129,0.55)]" />
            </div>
          </div>

          {/* Friendly status */}
          <div className="text-center mb-6 h-5">
            <span className="text-sm text-white/80">
              {pct < 50 ? "Catching up" : pct < 95 ? "Syncing playback" : "Starting playback"}
            </span>
          </div>

          {/* Determinate but minimal bar */}
          <div className="relative h-[3px] w-full overflow-hidden rounded-full bg-white/5">
            <div
              className="h-full bg-gradient-to-r from-emerald-500/60 via-emerald-400 to-emerald-500/60 transition-all duration-300"
              style={{ width: `${pct}%` }}
            />
          </div>

          <p className="mt-6 text-center text-[11px] text-white/30">
            Playback starts automatically in a moment.
          </p>
        </div>
      </div>
    );
  }



  // ─────────────────────────────────────────────────────────────────────────────
  // RENDER: MAIN DASHBOARD (ready / live / stopped)
  // ─────────────────────────────────────────────────────────────────────────────
  const isLivePhase = phase === "live";
  const isReady = phase === "ready";

  return (
    <div className="h-screen bg-[#0d0d0d] text-white flex flex-col overflow-hidden">
      {/* ── header ── */}
      <div className="flex-shrink-0 px-4 py-2 border-b border-[#393939] flex items-center justify-between bg-[#111]">
        <div className="flex items-center gap-2">
          <div className={`w-2 h-2 rounded-full ${cvError ? "bg-red-500" : matchStopped ? "bg-gray-500" : isPaused ? "bg-amber-500" : pipelineActive ? "bg-blue-500 animate-pulse" : isConnected && isLivePhase ? "bg-emerald-500 animate-pulse" : isConnected ? "bg-blue-500" : "bg-[#525252]"}`} />
          <div>
            <span className="text-sm font-bold">{matchDetails?.title || "Live Match"}</span>
            <span className="text-[10px] text-[#8d8d8d] ml-2">
              {pipelineActive && isLivePhase ? `⚡ ${pipelineStatus || 'Analysing'}${progressPct != null ? ` · ${Math.round(progressPct)}%` : ''}` : isReady ? "Starting…" : isLivePhase ? `🔴 LIVE · ${elapsedSec}s` : cvError ? "⚠️ ERROR" : "⏳ LOADING"}
            </span>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <button onClick={() => setShowTrackers(v => !v)} className="p-1.5 hover:bg-[#262626] rounded" title="Toggle trackers">
            {showTrackers ? <Eye className="w-4 h-4" /> : <EyeOff className="w-4 h-4" />}
          </button>
          {!matchStopped ? (
            <>
              {isReady && <button onClick={handlePlay} className="px-3 py-1.5 bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-bold rounded flex items-center gap-1"><Play className="w-3 h-3 fill-current" /> Play</button>}
              {isLivePhase && !youtubeUrl && !rtmpUrl && <button onClick={handlePause} className="p-1.5 hover:bg-[#262626] rounded">{isPaused ? <Play className="w-4 h-4" /> : <Pause className="w-4 h-4" />}</button>}
              <button onClick={handleStop} className="p-1.5 hover:bg-red-500/20 text-red-400 rounded"><Square className="w-4 h-4" /></button>
            </>
          ) : (
            <button onClick={handleSave} className="px-3 py-1.5 bg-[#0f62fe] hover:bg-[#0353e9] text-white text-xs font-bold rounded">SAVE MATCH</button>
          )}
        </div>
      </div>

      {/* ── 3-column layout: left analytics | center video | right score+heatmaps ── */}
      <div className="flex-1 flex flex-row gap-0 min-h-0 overflow-hidden">

        {/* ── LEFT: analytics only (scrollable) ── */}
        <div className="w-64 xl:w-72 flex-shrink-0 flex flex-col gap-3 overflow-y-auto overflow-x-hidden p-3 border-r border-[#1e1e1e] bg-[#0d0d0d]">
          <div className="grid grid-cols-2 gap-2">
            {[
              { icon: <Zap className="w-3 h-3 text-yellow-400" />, label: "Fastest shot", val: `${maxSpeed.toFixed(0)} km/h`, col: "text-[#0f62fe]" },
              { icon: <TrendingUp className="w-3 h-3 text-green-400" />, label: "Distance", val: `${totalDist.toFixed(0)} m`, col: "text-amber-400" },
              { icon: <Activity className="w-3 h-3 text-purple-400" />, label: "Shots", val: `${shotLog.length}`, col: "text-emerald-400" },
              { icon: <Target className="w-3 h-3 text-blue-400" />, label: "Time", val: `${elapsedSec}s`, col: "text-purple-400" },
            ].map(k => (
              <div key={k.label} className="bg-[#161616] p-3 border border-[#393939]">
                <div className="flex items-center gap-1 text-[10px] text-[#8d8d8d] mb-1">{k.icon}{k.label}</div>
                <div className={`text-xl font-bold ${k.col}`}>{k.val}</div>
              </div>
            ))}
          </div>

          <div className="bg-[#161616] border border-[#393939] p-3">
            <div className="text-xs font-bold mb-2 flex items-center gap-1"><Users className="w-3 h-3 text-[#0f62fe]" />PLAYERS</div>
            <div className="space-y-2">
              {playerCards.map(c => (
                <div key={c.id} className="bg-[#0d0d0d] p-2 border border-[#393939]">
                  <div className="flex items-center justify-between mb-1">
                    <span className="text-xs font-semibold truncate">{c.name}</span>
                    <span className={`text-[9px] px-1 ml-1 flex-shrink-0 text-white ${c.team === 1 ? "bg-blue-600" : "bg-green-600"}`}>T{c.team}</span>
                  </div>
                  <div className="grid grid-cols-3 gap-1 text-[10px] text-center">
                    <div><div className="text-[#8d8d8d] text-[9px]">Dist</div><div className="font-bold">{c.distance.toFixed(0)}m</div></div>
                    <div><div className="text-[#8d8d8d] text-[9px]">Shots</div><div className="font-bold">{c.shots}</div></div>
                    <div><div className="text-[#8d8d8d] text-[9px]">km/h</div><div className="font-bold">{c.speed > 0 ? c.speed.toFixed(0) : "—"}</div></div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <div className="bg-[#161616] border border-[#393939] p-3">
            <div className="text-xs font-bold mb-2 flex items-center gap-1"><Activity className="w-3 h-3 text-[#0f62fe]" />SHOT FEED</div>
            <div className="space-y-1">
              {shotLog.length === 0
                ? <div className="text-[11px] text-[#525252] text-center py-3">Waiting for shots…</div>
                : shotLog.slice(0, 30).map((s, i) => (
                  <div key={i} className="flex items-center justify-between text-[10px] bg-[#0d0d0d] px-2 py-1 border border-[#393939]">
                    <span className="capitalize font-medium">{s.type}</span>
                    <span className="text-[#8d8d8d] mx-1 truncate max-w-[50px]">{s.player}</span>
                    {!!s.speed && <span className="text-[#0f62fe] font-mono flex-shrink-0">{s.speed.toFixed(0)}km/h</span>}
                  </div>
                ))
              }
            </div>
          </div>
        </div>

        {/* ── CENTER: video + canvas overlay ── */}
        <div className="flex-1 min-w-0 flex flex-col gap-2 p-3">
          <div className="relative w-full h-full bg-black flex items-center justify-center overflow-hidden">
            {(rtmpUrl || liveStream) && liveMatchId ? (
              <LiveView matchId={liveMatchId} running={!matchStopped} />
            ) : youtubeUrl ? (
              <iframe src={videoUrl} className="w-full h-full border-0" title="YouTube"
                allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowFullScreen />
            ) : rtmpUrl ? (
              <span className="text-xs text-[#8d8d8d]">Connecting to the live picture…</span>
            ) : (
              <video ref={videoRef} src={videoUrl}
                className="absolute inset-0 w-full h-full object-contain"
                muted playsInline
                onPlay={() => { setPhase("live"); setIsPaused(false); }}
                onPause={() => setIsPaused(true)}
                onTimeUpdate={() => setCurrentTime(videoRef.current?.currentTime || 0)}
              />
            )}

            {!youtubeUrl && !rtmpUrl && (
              <canvas
                ref={canvasRef}
                className="absolute pointer-events-none"
                style={{ zIndex: 20, display: showTrackers ? "block" : "none" }}
              />
            )}

            {isReady && !matchStopped && (
              <div className="absolute inset-0 flex flex-col items-center justify-center bg-black/70 gap-4" style={{ zIndex: 30 }}>
                <div className="text-center space-y-2">
                  <div className="w-16 h-16 rounded-full bg-emerald-600 flex items-center justify-center mx-auto cursor-pointer hover:bg-emerald-500 transition-colors" onClick={handlePlay}>
                    <Play className="w-8 h-8 fill-current text-white ml-1" />
                  </div>
                  <p className="text-emerald-400 font-bold text-sm">{pipelineActive ? "Starting…" : "Analysis complete"}</p>
                </div>
              </div>
            )}

            {offline && !matchStopped && (
              <div className="absolute top-3 left-1/2 -translate-x-1/2 flex items-center gap-2 bg-black/80 px-3 py-1.5 rounded" style={{ zIndex: 30 }}>
                <Loader2 className="w-4 h-4 animate-spin text-[#4589ff]" />
                <span className="text-xs text-white">{pipelineStatus || "Reconnecting to the camera"}…</span>
              </div>
            )}

            {notice && !cvError && (
              <div className="absolute bottom-3 left-3 right-3 flex items-center gap-2 bg-amber-500/20 border border-amber-500/40 px-3 py-2" style={{ zIndex: 31 }}>
                <AlertCircle className="w-4 h-4 text-amber-400 flex-shrink-0" />
                <span className="text-xs text-amber-100 flex-1">{notice}</span>
                <button onClick={() => setNotice(null)} className="text-xs text-amber-300">Dismiss</button>
              </div>
            )}

            {!isConnected && !cvError && isConnectingPhase && (
              <div className="absolute inset-0 flex flex-col items-center justify-center bg-black/75" style={{ zIndex: 30 }}>
                <Loader2 className="w-8 h-8 animate-spin text-emerald-400 mb-2" />
                <span className="text-sm text-emerald-400 font-mono">CONNECTING TO CV PIPELINE…</span>
              </div>
            )}

            {cvError && (
              <div className="absolute inset-0 flex flex-col items-center justify-center bg-black/80 gap-3" style={{ zIndex: 30 }}>
                <AlertCircle className="w-10 h-10 text-red-400" />
                <div className="text-sm font-bold text-red-400">CV PIPELINE ERROR</div>
                <div className="text-xs text-red-300 text-center max-w-xs px-4">{cvError}</div>
                {/* FIX-H11: only show Retry for real mid-flight errors.
                    If the pipeline already finished (complete event received
                    or user pressed Stop), reconnecting to the dead match_id
                    would just spin forever. Route the user to "New match"
                    instead — starting a new match creates a new match_id
                    with its own fresh pipeline. */}
                {!hasCompletedRef.current ? (
                  <button onClick={() => { setCvError(null); frameStore.current.clear(); if (sseVidRef.current && sseCardsRef.current.length > 0) openSSE(sseVidRef.current, sseCardsRef.current, sseMatchIdRef.current ?? undefined); }}
                    className="mt-1 px-3 py-1.5 bg-red-500/20 border border-red-500/40 text-red-300 text-xs flex items-center gap-1 hover:bg-red-500/30 rounded">
                    <RefreshCw className="w-3 h-3" /> Retry
                  </button>
                ) : (
                  <button onClick={() => navigate('/live')}
                    className="mt-1 px-3 py-1.5 bg-blue-500/20 border border-blue-500/40 text-blue-300 text-xs flex items-center gap-1 hover:bg-blue-500/30 rounded">
                    <RefreshCw className="w-3 h-3" /> Start new match
                  </button>
                )}
              </div>
            )}
          </div>

          {/* Video controls bar — only for local video files */}
          {!youtubeUrl && !rtmpUrl && (isLivePhase || isReady) && (
            <div className="bg-[#161616] border border-[#393939] px-3 py-2 flex items-center gap-3">
              <button onClick={isPaused ? handlePlay : handlePause}
                className="text-white hover:text-[#4589ff] transition-colors flex-shrink-0">
                {isPaused ? <Play className="w-5 h-5 fill-current" /> : <Pause className="w-5 h-5" />}
              </button>
              <button onClick={() => handleSkip(-10)} className="text-[#8d8d8d] hover:text-white transition-colors flex-shrink-0">
                <SkipForward className="w-4 h-4 rotate-180" />
              </button>
              {/* FIX-5: use currentTime state instead of stale ref */}
              <input type="range" min={0} max={videoRef.current?.duration || 100} step={0.1}
                value={currentTime}
                onChange={handleSeek}
                className="flex-1 h-1 accent-[#0f62fe] cursor-pointer"
                title="Seek to time (trackers follow automatically)"
              />
              <button onClick={() => handleSkip(10)} className="text-[#8d8d8d] hover:text-white transition-colors flex-shrink-0">
                <SkipForward className="w-4 h-4" />
              </button>
              <span className="text-[11px] text-[#8d8d8d] font-mono flex-shrink-0">
                {Math.floor(currentTime / 60).toString().padStart(2, '0')}:
                {Math.floor(currentTime % 60).toString().padStart(2, '0')}
              </span>
              <span className="text-[10px] text-[#525252] font-mono flex-shrink-0">
                f{Math.round(currentTime * videoFPS.current)}
              </span>
            </div>
          )}
        </div>

        {/* ── RIGHT: live score + heatmaps (scrollable) ── */}
        <div className="w-56 xl:w-64 flex-shrink-0 flex flex-col gap-3 overflow-y-auto overflow-x-hidden p-3 border-l border-[#1e1e1e] bg-[#0d0d0d]">
          {/* Live Score Widget */}
          <ScoreManager auto={autoScore} matchId={pipelineActive ? liveMatchId : null}
            onCorrected={setAutoScore}
            onScoreChange={s => { scoreRef.current = s; }} />

          {/* Player Heatmaps */}
          <div className="bg-[#161616] border border-[#393939] p-3 flex-1 flex flex-col min-h-0">
            <div className="text-xs font-bold mb-2 flex flex-shrink-0 items-center gap-1"><Target className="w-3 h-3 text-[#0f62fe]" />HEATMAPS</div>
            {playerCards.length > 0 ? (
              <div className="flex flex-col flex-1 min-h-0">
                <div className="flex flex-shrink-0 bg-[#0d0d0d] border border-[#262626] rounded mb-2 overflow-hidden">
                  {playerCards.map((c, i) => (
                    <button
                      key={c.id}
                      onClick={() => setActiveHeatmapTab(i)}
                      className={`flex-1 text-[9px] py-1.5 px-1 truncate transition-colors ${activeHeatmapTab === i ? 'bg-[#0f62fe] text-white font-bold' : 'text-[#8d8d8d] hover:text-white hover:bg-[#1f1f1f]'}`}
                    >
                      {c.name.split(' ')[0]}
                    </button>
                  ))}
                </div>
                {playerCards[activeHeatmapTab] && (
                  <div className="flex-1 min-h-0 space-y-1">
                    <div className="flex items-center justify-between">
                      <span className="text-[9px] text-[#8d8d8d] truncate">{playerCards[activeHeatmapTab].name}</span>
                      <span className={`text-[8px] px-1 text-white flex-shrink-0 ${playerCards[activeHeatmapTab].team === 1 ? "bg-blue-700" : "bg-green-700"}`}>T{playerCards[activeHeatmapTab].team}</span>
                    </div>
                    <div className="w-full h-full pb-6">
                      <PlayerHeatmap positions={playerCards[activeHeatmapTab].positionHistory} />
                    </div>
                  </div>
                )}
              </div>
            ) : (
                <div className="text-[10px] text-[#525252] text-center py-4">Waiting for tracking data…</div>
            )}
          </div>
        </div>

      </div>

      {/* Post-match share dialog — opens after Stop + Save succeeds */}
      {shareOpen && liveMatchId && !liveMatchId.startsWith('local_') && (
        <ShareMatchDialog
          matchId={liveMatchId}
          matchTitle={matchDetails?.title || 'Live padel match'}
          players={sharePlayers}
          onClose={() => {
            setShareOpen(false);
            navigate(`/matches/${liveMatchId}`);
          }}
          onDone={() => {
            // Keep dialog open so user sees confirmation; they'll click Done to close.
          }}
        />
      )}
    </div>
  );
}
