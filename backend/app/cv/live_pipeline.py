"""Runs the match analysis for one match and streams it to the dashboard.

    video source ──(reader thread)──► chunks of frames ──► MatchAnalyzer ──► Redis

Uploaded files and finished YouTube videos are analysed completely: the reader
waits for the analysis. A live match cannot wait. The analysis then first saves
work (it looks for the players less often) and only if that is not enough drops
whole chunks, because the ball network needs consecutive frames. A lost
connection is re-opened until someone presses Stop.

All analysis lives in ``analyzer.py`` and works on video time. This module only
moves data around: source, worker thread, Redis messages, bookkeeping.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys
import threading
import time
from collections import Counter, deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from loguru import logger

DEFAULTS: dict[str, Any] = {
    "ball_fps": 15,             # analysed frames per second of video
    "give_up_after": 30 * 60,   # s without a single picture before a live match is closed
    "queue_chunks": 3,
    "live_queue_chunks": 10,    # about 5 s of reserve for a live match
    "ball_confidence": 0.5,     # TrackNet's training threshold
    "person_confidence": 0.3,
    "deuce_rule": None,         # "advantage", "golden", "star"; None = find out from the match
}
CHUNK = 8                       # frames handed over at a time

LIVE_SCHEMES = ("rtmp://", "rtmps://", "rtsp://", "rtsps://", "camera:")


def open_capture(source: str) -> Any:
    """OpenCV reader for a file, a network stream or ``camera:0``."""
    import cv2
    if source.startswith("camera:"):
        n = int(source.split(":", 1)[1].strip() or 0)
        cap = cv2.VideoCapture(n, cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_ANY)
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        return cap
    # TCP: a lost UDP packet would smear the picture and hide the ball
    os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp" if source.startswith("rtsp") else ""
    return cv2.VideoCapture(source, cv2.CAP_FFMPEG, [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 15000,
                                                     cv2.CAP_PROP_READ_TIMEOUT_MSEC, 15000])


# The models are shared between matches and are not re-entrant.
_INFER_LOCK = threading.Lock()


def stop_key(match_id: str) -> str:
    """Redis key that asks a pipeline in any process to stop."""
    return f"cv_stop:{match_id}"


def ffmpeg_exe() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        return "ffmpeg"


def _limit(frame: Any, width: int = 1280) -> Any:
    """Smaller pictures: ten seconds of full-size video would fill the memory."""
    import cv2
    h, w = frame.shape[:2]
    return frame if w <= width else cv2.resize(frame, (width, round(h * width / w)), interpolation=cv2.INTER_AREA)


class LiveCVPipeline:
    """Analysis of one match."""

    def __init__(self, match_id: str, video_url: str, is_live: bool,
                 config: dict[str, Any] | None = None,
                 player_mapping: dict[str, str] | None = None,
                 calibration: list[dict] | None = None) -> None:
        self.match_id = match_id
        self.video_url = video_url
        self.is_live = is_live
        self.user_config = config or {}
        self.config = {**DEFAULTS, **self.user_config}
        self.player_map = player_mapping or {}
        self.calibration = calibration
        self.error: str | None = None
        self.stopped = False

        self._stop = threading.Event()
        self._task: asyncio.Task | None = None
        self._started_at = time.monotonic()
        self._duration = 0.0            # s, 0 = unknown
        self._fps = float(self.config["ball_fps"])
        self._work_size = (1280, 720)
        self._analyzer: Any = None
        self._frames_seen = 0
        self._video_t = 0.0
        self._dropped = 0
        # what later goes to the database
        self.events: list[dict] = []
        self.ball_log: list[tuple[int, float, float, float, float, float]] = []
        self.player_log: list[tuple[int, float, int, float, float, float, float, tuple]] = []
        self._positions: dict[int, list[list[float]]] = {}
        self._last_player_log = -1.0
        # live picture for the dashboard: (video time, JPEG with the overlay)
        self.preview: deque[tuple[float, bytes]] = deque(maxlen=240)
        self._pics: dict[float, Any] = {}
        self._names: list[str] = []
        self._load = 0.0                # analysis time / video time, smoothed
        self._offline: str | None = None
        self._read_frames = 0
        self._read_t = 0.0
        self._room = 3

    # ── lifecycle ───────────────────────────────────────────────────────────
    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._started_at = time.monotonic()
        self._task = asyncio.create_task(self._run(), name=f"live-cv-{self.match_id}")
        logger.info(f"CV {self.match_id}: started, url={self.video_url[:80]}, live={self.is_live}")

    async def wait(self) -> None:
        if self._task:
            await self._task

    async def stop(self) -> dict[str, Any]:
        """Ask for a clean stop, wait for it, return the final summary."""
        self.stopped = True
        self._stop.set()
        if self._task:
            try:
                await asyncio.wait_for(asyncio.shield(self._task), timeout=20.0)
            except asyncio.TimeoutError:
                logger.warning(f"CV {self.match_id}: still finishing its last frames")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"CV {self.match_id}: ended with {exc}")
        return self.summary()

    def summary(self) -> dict[str, Any]:
        """Aggregated results; safe to call at any time."""
        a = self._analyzer.summary() if self._analyzer else {}
        shots: dict[int, Counter] = {}
        speeds: dict[int, list[float]] = {}
        for e in self.events:
            if e["type"] == "shot":
                shots.setdefault(e["player_id"], Counter())[e["shot_type"]] += 1
                if e["speed"]:
                    speeds.setdefault(e["player_id"], []).append(e["speed"])
        errors, winners = Counter(), Counter()
        for r in a.get("rallies", []):
            if r["reason"] == "winner":
                winners[r["last_player"]] += 1
            elif r["reason"] == "error":
                errors[r["last_player"]] += 1
        players = {}
        for slot, st in a.get("players", {}).items():
            sp = speeds.get(slot, [])
            players[str(slot)] = {
                "member_id": self.player_map.get(f"p{slot}"),
                "team": 1 if slot < 2 else 2,
                **st,
                "shots": sum(shots.get(slot, {}).values()),
                "shot_types": dict(shots.get(slot, {})),
                "avg_shot_kmh": round(sum(sp) / len(sp), 1) if sp else 0.0,
                "max_shot_kmh": round(max(sp), 1) if sp else 0.0,
                "winners": winners[slot],
                "errors": errors[slot],
                "positions": self._positions.get(slot, []),
            }
        return {
            "match_id": self.match_id,
            "frames_seen": self._frames_seen,
            "elapsed_sec": round(self._video_t, 1),       # seconds of *video*
            "processing_sec": round(time.monotonic() - self._started_at, 1),
            "players": players,
            "events": list(self.events),
            "rallies": a.get("rallies", []),
            "score": a.get("score"),
            "ball_visible_pct": a.get("ball_visible_pct", 0.0),
            "court_source": a.get("court_source", "none"),
        }

    # ── main coroutine ──────────────────────────────────────────────────────
    async def _run(self) -> None:
        from app.core.redis_client import redis_manager as bus
        self._bus = bus
        self._loop = asyncio.get_running_loop()
        reader_pool = ThreadPoolExecutor(1, thread_name_prefix="cv-read")
        infer_pool = ThreadPoolExecutor(1, thread_name_prefix="cv-infer")
        q: asyncio.Queue = asyncio.Queue()
        reader: asyncio.Future | None = None
        phase = "connect"
        try:
            await bus.connect() if bus._client is None else None  # noqa: SLF001
            await bus.delete(stop_key(self.match_id))
            await self._status("Loading the AI models")
            phase = "load_models"
            self._analyzer = await self._loop.run_in_executor(infer_pool, self._build_analyzer)
            phase = "open_video"
            await self._status("Opening the video")
            source = await self._resolve_source_url()
            self._room = int(self.config["live_queue_chunks" if self.is_live else "queue_chunks"])
            reader = self._loop.run_in_executor(reader_pool, self._read, source, q)
            phase = "analyse"
            await self._consume(q, infer_pool)
            await reader                       # surfaces reader errors
            if self._frames_seen == 0 and not self._stop.is_set():
                raise RuntimeError("no frame could be read from the video")
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.error = f"{exc}" if phase != "analyse" else f"{type(exc).__name__}: {exc}"
            logger.opt(exception=True).error(f"CV {self.match_id}: failed in {phase}")
        finally:
            self._stop.set()
            while not q.empty():               # let a blocked reader go
                q.get_nowait()
            reader_pool.shutdown(wait=False)
            infer_pool.shutdown(wait=False)
            logger.info(
                f"CV {self.match_id}: finished, {self._frames_seen} frames, "
                f"{self._video_t:.0f}s of video in {time.monotonic() - self._started_at:.0f}s, "
                f"{len(self.events)} events, dropped={self._dropped}, error={self.error}")

    def _build_analyzer(self) -> Any:
        from app.cv.analyzer import MatchAnalyzer, Models
        from app.cv.models.model_manager import model_manager as mm
        person = mm.get_model("person_detector")
        if person is None:
            raise RuntimeError("the player detection model could not be loaded (see the backend log)")
        ball = mm.get_model("tracknet_ball_detector")
        court = mm.get_model("court_keypoints_detector")
        if ball is None:
            logger.warning(f"CV {self.match_id}: no ball model, ball and shots will be missing")
        if court is None and not self.calibration:
            logger.warning(f"CV {self.match_id}: no court model and no calibration, no distances or speeds")
        return MatchAnalyzer(
            Models(person=person, ball=ball, court=court, device=mm.inference_device(),
                   ball_conf=float(self.config["ball_confidence"]),
                   person_conf=float(self.config["person_confidence"])),
            calibration=self.calibration, deuce_rule=self.config["deuce_rule"])

    # ── source resolution ──────────────────────────────────────────────────
    async def _resolve_source_url(self) -> str:
        """YouTube → HLS/MP4; RTMP stays as-is; local file / our-own-media
        URLs are resolved to an absolute filesystem path (cv2 handles those
        faster & more reliably than HTTP loopback)."""
        from app.core.config import get_settings
        settings = get_settings()

        u = (self.video_url or "").strip()
        if not u:
            raise RuntimeError("LiveCVPipeline: empty video_url")

        # YouTube — let the hardened resolver handle it
        if "youtube.com" in u or "youtu.be" in u:
            from app.cv.stages.stage1_ingestion import VideoIngestionStage
            stub = VideoIngestionStage.__new__(VideoIngestionStage)
            stub.is_live_source = False
            stub.live_source_duration = None
            resolved = await VideoIngestionStage._resolve_youtube_stream(stub, u)
            # A finished YouTube video must be analysed completely, not sampled
            # as if it were running away from us.
            if "is_live" not in self.user_config:
                self.is_live = bool(stub.is_live_source)
            self._duration = float(stub.live_source_duration or 0)
            return resolved

        # RTMP/RTMPS — cv2 / ffmpeg handle directly
        if u.startswith(LIVE_SCHEMES):
            self.is_live = True
            return u

        # Our own media server: http://localhost:8000/media/uploads/<file>
        OWN = ("http://localhost:8000", "http://127.0.0.1:8000")
        for origin in OWN:
            if u.startswith(origin + "/media/"):
                rel = u[len(origin) + len("/media/"):]
                for sub in ("uploads", "media/uploads", "matches", "videos", ""):
                    candidate = Path(settings.LOCAL_STORAGE_DIR) / sub / rel if sub \
                                else Path(settings.LOCAL_STORAGE_DIR) / rel
                    if candidate.exists():
                        logger.info(f"LiveCV: resolved own-media URL → {candidate}")
                        return str(candidate)
                # Fall through: let ffmpeg/cv2 try the HTTP URL
                return u

        # /media/<path> relative URL
        if u.startswith("/media/"):
            rel = u[len("/media/"):]
            for sub in ("uploads", "media/uploads", "matches", "videos", ""):
                candidate = Path(settings.LOCAL_STORAGE_DIR) / sub / rel if sub \
                            else Path(settings.LOCAL_STORAGE_DIR) / rel
                if candidate.exists():
                    logger.info(f"LiveCV: resolved /media URL → {candidate}")
                    return str(candidate)

        # Absolute local path
        p = Path(u)
        if p.is_absolute() and p.exists():
            return str(p)

        # Anything else — hand to cv2/ffmpeg as-is (http, https, remote file, etc.)
        return u

    # ── reading frames (worker thread) ──────────────────────────────────────
    def _put(self, q: asyncio.Queue, item: Any) -> None:
        """Hand a chunk over: wait for room, or for live drop the oldest."""
        def offer() -> bool:
            if q.qsize() >= self._room:
                if not self.is_live:
                    return False
                q.get_nowait()
                self._dropped += CHUNK
            q.put_nowait(item)
            return True

        async def attempt() -> bool:
            return offer()

        while not self._stop.is_set():
            if asyncio.run_coroutine_threadsafe(attempt(), self._loop).result(timeout=30):
                return
            time.sleep(0.02)

    def _read(self, source: str, q: asyncio.Queue) -> None:
        try:
            youtube = "youtube.com" in self.video_url or "youtu.be" in self.video_url
            if self.is_live:
                self._read_live(source, q, youtube)
            elif youtube:
                self._read_ffmpeg(source, q, youtube=True)
            else:
                self._read_cv2(source, q)
        finally:
            async def end() -> None:
                q.put_nowait(None)
            asyncio.run_coroutine_threadsafe(end(), self._loop)

    def _set_clock(self, fps: float) -> None:
        self._fps = fps
        asyncio.run_coroutine_threadsafe(self._publish({
            "type": "metadata", "fps": fps, "frame_number": -1,
            "duration_sec": self._duration, "is_live": self.is_live}), self._loop)

    def _read_live(self, source: str, q: asyncio.Queue, youtube: bool) -> None:
        """Read until Stop. Whenever the stream breaks, connect again; the match
        clock keeps running meanwhile, so the statistics stay in step."""
        t0 = last = time.monotonic()
        wait = 1.0
        while not self._stop.is_set():
            before = self._read_frames
            why = "the stream ended"
            try:
                if youtube:
                    self._read_ffmpeg(source, q, youtube=True, offset=self._next_t(t0))
                else:
                    self._read_stream(source, q, self._next_t(t0))
            except Exception as exc:  # noqa: BLE001
                why = str(exc)
            if self._stop.is_set():
                return
            if self._read_frames > before:
                last, wait = time.monotonic(), 1.0
            elif time.monotonic() - last > float(self.config["give_up_after"]):
                logger.warning(f"CV {self.match_id}: no picture for a long time, closing the match")
                if not self._read_frames:
                    raise RuntimeError(f"no picture arrived from the stream ({why})")
                return
            self._offline = "Connection to the camera lost, reconnecting" if self._read_frames \
                else "Waiting for the live picture"
            logger.warning(f"CV {self.match_id}: {self._offline} ({why})")
            self._stop.wait(wait)
            wait = min(10.0, wait * 1.6)

    def _next_t(self, t0: float) -> float:
        """Match time at which a new connection starts."""
        return max(self._read_t + 0.5, time.monotonic() - t0) if self._read_frames else 0.0

    def _read_stream(self, source: str, q: asyncio.Queue, offset: float) -> None:
        import cv2
        cap = open_capture(source)
        try:
            if not cap.isOpened():
                raise RuntimeError("cannot connect")
            fps = cap.get(cv2.CAP_PROP_FPS) or 0
            if not 5 <= fps <= 120:                 # streams often do not say: measure
                n, a = 0, time.monotonic()
                while n < 60 and time.monotonic() - a < 4 and cap.grab():
                    n += 1
                fps = min(120.0, max(5.0, n / max(0.2, time.monotonic() - a)))
            step = max(1, round(fps / float(self.config["ball_fps"])))
            if abs(fps / step - self._fps) > 0.01 or not self._read_frames:
                self._set_clock(fps / step)
            chunk, i, first, t = [], 0, None, offset
            while not self._stop.is_set() and cap.grab():
                ms = cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0
                first = ms if first is None else first
                guess = offset + i / fps
                stamp = offset + (ms - first) / 1000
                if i % step == 0:
                    ok, frame = cap.retrieve()
                    if ok:
                        # the stream's own clock, unless it is missing or jumps
                        now = stamp if abs(stamp - guess) < 1.0 + 0.02 * i / fps else guess
                        t = max(t + 0.2 / fps, now)
                        chunk.append((t, _limit(frame)))
                        self._read_frames += 1
                        self._read_t, self._offline = t, None
                        if len(chunk) == CHUNK:
                            self._put(q, chunk)
                            chunk = []
                i += 1
        finally:
            cap.release()

    def _read_cv2(self, source: str, q: asyncio.Queue) -> None:
        import cv2
        cap = open_capture(source)
        if not cap.isOpened():
            cap.release()
            logger.warning(f"CV {self.match_id}: OpenCV cannot open the source, trying ffmpeg")
            return self._read_ffmpeg(source, q)
        src_fps = cap.get(cv2.CAP_PROP_FPS) or 0
        if not 5 <= src_fps <= 240:
            src_fps = 30.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self._duration = total / src_fps if total > 0 else 0.0
        step = max(1, round(src_fps / float(self.config["ball_fps"])))
        self._set_clock(src_fps / step)
        chunk, i, misses = [], 0, 0
        while not self._stop.is_set():
            if not cap.grab():
                misses += 1
                if misses <= 5:
                    continue
                break
            misses = 0
            if i % step == 0:
                ok, frame = cap.retrieve()
                if ok:
                    chunk.append((i / src_fps, frame))
                    if len(chunk) == CHUNK:
                        self._put(q, chunk)
                        chunk = []
            i += 1
        cap.release()
        if chunk:
            self._put(q, chunk)
        if not self._stop.is_set() and total and i < 0.9 * total:
            logger.warning(f"CV {self.match_id}: OpenCV stopped at frame {i}/{total}; continuing with ffmpeg")
            self._read_ffmpeg(source, q, start=i / src_fps)

    def _read_ffmpeg(self, source: str, q: asyncio.Queue, youtube: bool = False,
                     start: float = 0.0, offset: float = 0.0) -> None:
        """Raw frames through an ffmpeg pipe; copes with sources OpenCV refuses."""
        import subprocess
        import tempfile

        import numpy as np
        w, h, fps = 1280, 720, float(self.config["ball_fps"])
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        ytdlp = None
        if youtube:
            ytdlp = subprocess.Popen(
                [sys.executable, "-m", "yt_dlp", "--quiet", "--no-warnings", "--no-part", "--no-playlist",
                 "-f", "bestvideo[height<=1080][vcodec^=avc1]/best[height<=1080]/best", "-o", "-", self.video_url],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **flags)
            src = ["-i", "pipe:0"]
        else:
            net = source.startswith(("http://", "https://"))
            src = (["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"] if net else [])
            src += (["-ss", f"{start:.3f}"] if start else []) + ["-i", source]
        with tempfile.TemporaryFile() as err:
            proc = subprocess.Popen(
                [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", *src,
                 "-vf", f"fps={fps},scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
                 "-an", "-pix_fmt", "bgr24", "-f", "rawvideo", "-"],
                stdin=ytdlp.stdout if ytdlp else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=err, bufsize=w * h * 3, **flags)
            if ytdlp:
                ytdlp.stdout.close()
            if not start:
                self._set_clock(fps)
            else:
                fps = float(self.config["ball_fps"])
            chunk, i, size = [], 0, w * h * 3
            try:
                while not self._stop.is_set():
                    raw = proc.stdout.read(size)
                    if len(raw) < size:
                        break
                    self._read_t = offset + start + i / fps
                    self._read_frames += 1
                    self._offline = None
                    chunk.append((self._read_t, np.frombuffer(raw, np.uint8).reshape(h, w, 3)))
                    i += 1
                    if len(chunk) == CHUNK:
                        self._put(q, chunk)
                        chunk = []
                if chunk:
                    self._put(q, chunk)
            finally:
                for p in (proc, ytdlp):
                    if p is not None and p.poll() is None:
                        p.kill()
                proc.wait()
            if i == 0 and not start and not self._stop.is_set():
                err.seek(0)
                msg = err.read().decode("utf-8", "replace").strip().splitlines()
                raise RuntimeError("the video could not be opened" + (f": {msg[-1][:200]}" if msg else ""))

    # ── analysing and publishing ────────────────────────────────────────────
    async def _consume(self, q: asyncio.Queue, pool: ThreadPoolExecutor) -> None:
        first, last_status, last_poll = True, 0.0, time.monotonic()
        await self._status("Finding the court and the players")

        def work(chunk: list | None) -> list:
            with _INFER_LOCK:
                began = time.monotonic()
                if chunk is None:
                    out = self._analyzer.finish()
                else:
                    out = []
                    for t, frame in chunk:
                        h, w = frame.shape[:2]
                        self._work_size = (w, h) if w <= 1280 else (1280, round(h * 1280 / w))
                        if self.is_live:
                            self._pics[t] = _limit(frame, 960)
                        out += self._analyzer.push(t, frame)
                    self._pace(time.monotonic() - began, len(chunk) / self._fps)
                if self.is_live:
                    self._draw(out)
                return out

        while not self._stop.is_set():
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=2.0)
            except asyncio.TimeoutError:          # nothing arrives: say so, keep waiting
                await self._status(self._offline or "Waiting for the video")
                if await self._bus.exists(stop_key(self.match_id)):
                    self.stopped = True
                    self._stop.set()
                continue
            samples = await self._loop.run_in_executor(pool, work, chunk)
            if chunk:
                self._frames_seen += len(chunk)
                self._video_t = chunk[-1][0]
            for s in samples:
                await self._publish(self._message(s))
            first = first and not samples
            if chunk is None:
                break
            now = time.monotonic()
            if now - last_status > 1.0:
                last_status = now
                await self._status(self._offline or (
                    "Analysing the match" if not first else "Finding the court and the players"))
            if now - last_poll > 1.0:
                last_poll = now
                if await self._bus.exists(stop_key(self.match_id)):
                    self.stopped = True
                    self._stop.set()
        else:
            for s in await self._loop.run_in_executor(pool, work, None):
                await self._publish(self._message(s))

    def _pace(self, spent: float, video: float) -> None:
        """Keep the analysis faster than the match: when time gets short, look
        for the players less often (their movement is smooth, the ball's is not)."""
        self._load += 0.12 * (spent / video - self._load)
        self._paced = getattr(self, "_paced", 0) + 1
        if self._paced < 12:                      # learn a change's effect before the next one
            return
        steps = (2, 3, 4, 6)
        k = steps.index(self._analyzer.person_every)
        want = k + 1 if self._load > 0.85 and k < 3 else k - 1 if self._load < 0.45 and k > 0 else k
        if want != k:
            self._analyzer.person_every, self._paced = steps[want], 0
        if want != k or self._paced % 240 == 12:
            logger.info(f"CV {self.match_id}: running at {1 / max(0.01, self._load):.1f}x match speed, "
                        f"players every {self._analyzer.person_every} frames, dropped={self._dropped}")

    def _draw(self, samples: list) -> None:
        """Live picture with the overlay burnt in, for the dashboard."""
        import cv2
        for s in samples:
            pic = self._pics.pop(s.t, None)
            if pic is None:
                continue
            f = pic.shape[1] / self._work_size[0]
            for slot, p in s.players.items():
                x1, y1, x2, y2 = (int(v * f) for v in p["box"])
                col = (254, 98, 15) if slot < 2 else (72, 161, 36)
                cv2.rectangle(pic, (x1, y1), (x2, y2), col, 2)
                name = self._names[slot] if slot < len(self._names) and self._names[slot] else f"P{slot + 1}"
                y = max(16, y1)
                cv2.rectangle(pic, (x1 - 1, y - 16), (x1 + 9 * len(name) + 6, y), col, -1)
                cv2.putText(pic, name, (x1 + 3, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
            if s.ball is not None and (s.seen or s.conf == 0.0):
                cv2.circle(pic, (int(s.ball[0] * f), int(s.ball[1] * f)), 6, (61, 255, 216), 2, cv2.LINE_AA)
            ok, jpg = cv2.imencode(".jpg", pic, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok:
                self.preview.append((s.t, jpg.tobytes()))
        if samples:
            for t in [t for t in self._pics if t <= samples[-1].t]:
                del self._pics[t]

    async def correct_score(self, sets: list[dict], games: dict, p1: str, p2: str) -> dict[str, Any]:
        """The real score, typed in by a person; the automatic count goes on from it."""
        def work() -> dict[str, Any]:
            with _INFER_LOCK:
                self._analyzer.score.correct(sets, games, p1, p2)
                return self._analyzer.score.snapshot()
        return await asyncio.get_running_loop().run_in_executor(None, work)

    def _message(self, s: Any) -> dict[str, Any]:
        """One analysed frame in the shape the dashboard expects. Positions are
        percentages of the picture; court positions are percentages/metres."""
        w, h = self._work_size
        no = round(s.t * self._fps)
        ball = None
        if s.ball is not None and (s.seen or s.conf == 0.0):
            x, y = 100 * s.ball[0] / w, 100 * s.ball[1] / h
            ball = {"x": round(x, 2), "y": round(y, 2), "speed": s.speed if s.seen else 0.0,
                    "visible": bool(s.seen), "confidence": round(s.conf, 2)}
            if s.seen:
                self.ball_log.append((no, s.t, x, y, s.speed, s.conf))
        log_players = s.t - self._last_player_log >= 0.5
        if log_players and s.players:
            self._last_player_log = s.t
        players = []
        for slot, p in sorted(s.players.items()):
            x1, y1, x2, y2 = p["box"]
            box = [round(100 * x1 / w, 2), round(100 * y1 / h, 2), round(100 * x2 / w, 2), round(100 * y2 / h, 2)]
            wp = p["world"]
            pos = [round(wp[0] * 10, 2), round(wp[1] * 5, 2)] if wp else None
            players.append({
                "id": slot, "tracking_id": slot, "team": 1 if slot < 2 else 2, "bbox": box,
                "pos_3d": pos, "world_pos": [round(wp[0], 2), round(wp[1], 2)] if wp else None,
                "confidence": round(p["conf"], 2),
                "speed_kmh": p["speed_kmh"], "distance_m": p["distance_m"]})
            if log_players and wp:
                self._positions.setdefault(slot, []).append(pos)
                self.player_log.append((no, s.t, slot, (box[0] + box[2]) / 2, box[3],
                                        p["speed_kmh"], p["distance_m"], tuple(box)))
        self.events.extend(s.events)
        return {"type": "frame", "frame_number": no, "fps": self._fps, "video_time": round(s.t, 3),
                "timestamp": int(s.t * 1000), "ball": ball, "players": players, "events": s.events}

    async def _publish(self, msg: dict[str, Any]) -> None:
        await self._bus.publish(f"live_tracking:{self.match_id}", {"match_id": self.match_id, **msg})

    async def _status(self, text: str) -> None:
        pct = round(100 * self._video_t / self._duration, 1) if self._duration else None
        await self._publish({"type": "status", "message": text, "frame_number": -1,
                             "analysed_sec": round(self._video_t, 1), "duration_sec": self._duration,
                             "speed": round(1 / self._load, 2) if self._load > 0.01 else None,
                             "is_live": self.is_live, "offline": self._offline is not None,
                             "progress": min(100.0, pct) if pct is not None else None})

    @property
    def progress(self) -> float:
        return min(99.0, 100 * self._video_t / self._duration) if self._duration else 0.0


# ── registry: one running pipeline per match (in this process) ──────────────
_ACTIVE: dict[str, LiveCVPipeline] = {}


def get_live_pipeline(match_id: str) -> LiveCVPipeline | None:
    return _ACTIVE.get(match_id)


def register(match_id: str, pipeline: LiveCVPipeline) -> None:
    _ACTIVE[match_id] = pipeline


def unregister(match_id: str) -> LiveCVPipeline | None:
    return _ACTIVE.pop(match_id, None)
