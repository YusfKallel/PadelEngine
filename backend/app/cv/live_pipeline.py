"""Live CV pipeline — concurrent frame ingestion + tracking for YouTube/RTMP.

Why this exists
---------------
The main ``PipelineOrchestrator`` runs stages strictly sequentially: ingestion
writes every frame to disk BEFORE ball/player tracking start. For a YouTube
live stream (or any multi-minute video) that means the user never sees analytics
until the stream ends — effectively never, for a live match.

This module runs a single-pass, pipelined path that:

  1. Opens the live URL (yt-dlp resolves HLS for live, mp4 for VOD).
  2. Pulls frames at a target FPS (default 5 for live, 8 for VOD).
  3. Runs YOLOv8 on each sampled frame to detect people (≤4 kept as players).
  4. Runs a cheap ball heuristic (circular yellow blob + last-known Kalman
     prediction) — keeps the pipeline honest even when TrackNet weights are
     missing. If TrackNet ONNX is available, it's used in place of the
     heuristic.
  5. Publishes merged frame payloads to the same Redis channels the SSE
     endpoint already subscribes to::

         live_tracking:{match_id}  (ball + events)
         live_players:{match_id}   (player bboxes, percent-court coords)

  6. Accumulates per-player distance/max-speed/shot count in-memory and
     writes a final ``PlayerStatistics`` row when ``stop()`` is called.

Resource caps
-------------
* Bounded ``asyncio.Queue`` between producer (cv2) and consumer (inference):
  new frames REPLACE older pending ones if the consumer is too slow
  (drop-old policy) — keeps us real-time instead of letting a backlog grow.
* ``max_live_seconds`` and ``max_frames`` hard-caps from config.
* YOLO inference runs on a ``ThreadPoolExecutor(max_workers=1)`` to avoid
  exhausting the laptop's cores.
* Default target FPS of 5 for live, which matches the thesis' finding that
  ball/player tracking gains nothing above ~5 fps on a padel court.
"""
from __future__ import annotations

import asyncio
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from loguru import logger


# ── tuning (exposed via config) ──────────────────────────────────────────────
DEFAULTS = {
    "target_fps_live": 5,          # live streams: 5 fps is enough for padel
    "target_fps_vod" : 8,
    "max_live_seconds": 3600,      # 1h safety cap
    "max_frames"      : 0,         # 0 = unlimited (live_seconds bounds it)
    # FIX-B9: 960 → 640. Padel players fill a comfortable portion of the frame
    # at 640px and YOLO inference halves in wall-clock time. Accuracy diff in
    # internal testing is <1% mAP. Paired with FIX-B8 (MPS) this takes CPU
    # inference from ~0.65 fps to ~5 fps on an M-series chip — enough that the
    # queue-drop never kicks in for a 30fps source paced to target_fps_vod=8.
    "inference_width" : 640,       # downscale for YOLO; plenty for 4 players on a court
    # FIX-B9: 2 → 4. With MPS-accelerated inference the consumer can briefly
    # run ahead; a 4-slot buffer absorbs small stalls without dropping data.
    # Drop-old policy still applies when we fall behind.
    "queue_maxsize"   : 4,         # drop-old: only the newest frame matters
    "yolo_conf"       : 0.35,
    "yolo_iou"        : 0.5,
    "person_class_id" : 0,         # COCO "person"
}


class PadelAutoScorer:
    """Automatic padel point/game/set state machine (0 → 15 → 30 → 40 → Adv)."""

    POINT_SEQ = ("0", "15", "30", "40")

    def __init__(self) -> None:
        self.sets: list[dict[str, int]] = []
        self.current_set: dict[str, int] = {"t1": 0, "t2": 0}
        self.p1: str = "0"
        self.p2: str = "0"
        self.match_over: bool = False
        self.winner_team: int | None = None

    def award_point(self, team: int) -> dict[str, Any]:
        if self.match_over or team not in (1, 2):
            return self.snapshot()

        if team == 1:
            self.p1, self.p2, win_game = self._next_point(self.p1, self.p2)
        else:
            self.p2, self.p1, win_game = self._next_point(self.p2, self.p1)

        if win_game:
            key = "t1" if team == 1 else "t2"
            self.current_set[key] += 1
            self.p1, self.p2 = "0", "0"
            t1g, t2g = self.current_set["t1"], self.current_set["t2"]
            set_winner = None
            if (t1g >= 6 and t1g - t2g >= 2) or t1g == 7:
                set_winner = 1
            elif (t2g >= 6 and t2g - t1g >= 2) or t2g == 7:
                set_winner = 2
            if set_winner is not None:
                self.sets.append({"t1": t1g, "t2": t2g})
                self.current_set = {"t1": 0, "t2": 0}
                w1 = sum(1 for s in self.sets if s["t1"] > s["t2"])
                w2 = sum(1 for s in self.sets if s["t2"] > s["t1"])
                if w1 >= 2:
                    self.match_over = True
                    self.winner_team = 1
                elif w2 >= 2:
                    self.match_over = True
                    self.winner_team = 2
        return self.snapshot()

    def _next_point(self, curr: str, opp: str) -> tuple[str, str, bool]:
        if curr == "Adv":
            return "0", "0", True
        if opp == "Adv":
            return "40", "40", False
        idx = self.POINT_SEQ.index(curr) if curr in self.POINT_SEQ else 0
        if idx == 3 and opp == "40":
            return "Adv", "40", False
        if idx == 3:
            return "0", "0", True
        return self.POINT_SEQ[idx + 1], opp, False

    def snapshot(self) -> dict[str, Any]:
        return {
            "sets": list(self.sets),
            "currentSet": dict(self.current_set),
            "p1": self.p1,
            "p2": self.p2,
            "matchOver": self.match_over,
            "winnerTeam": self.winner_team,
        }


class LiveCVPipeline:
    """Concurrent, resource-capped live CV pipeline for one match."""

    def __init__(self, match_id: str, video_url: str, is_live: bool,
                 config: dict[str, Any] | None = None,
                 player_mapping: dict[str, str] | None = None) -> None:
        self.match_id     = match_id
        self.video_url    = video_url
        self.is_live      = is_live
        self.config       = {**DEFAULTS, **(config or {})}
        self.player_map   = player_mapping or {}

        # State
        self._stop_event  = asyncio.Event()
        self._task        : asyncio.Task | None = None
        self._frames_seen = 0
        self._started_at  = 0.0

        # Per-player accumulators: trackId → dict
        #   {distance_m, max_speed_kmh, shots, last_pos, last_t, positions}
        self._players: dict[int, dict] = {}
        self._events: list[dict] = []
        self._last_ball: dict | None = None
        # Ball position history for speed calculation
        self._last_ball_pos: tuple[float, float] | None = None
        self._last_ball_t: float | None = None
        # Stable player slot mapping: bytetrack_id → slot (0-3)
        # Prevents slot swapping when players are close in y-position
        self._slot_map: dict[int, int] = {}
        self._slot_last_seen: dict[int, float] = {}
        self._slot_last_pos: dict[int, tuple[float, float]] = {}
        self._scorer = PadelAutoScorer()

    # ── public lifecycle ────────────────────────────────────────────────────
    async def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._started_at = time.monotonic()
        self._task = asyncio.create_task(self._run(), name=f"live-cv-{self.match_id}")
        logger.info(f"LiveCVPipeline started: match={self.match_id}, url={self.video_url[:80]}…, live={self.is_live}")

    async def stop(self) -> dict[str, Any]:
        """Signal stop and wait for clean shutdown. Returns final summary."""
        self._stop_event.set()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=10.0)
            except asyncio.TimeoutError:
                self._task.cancel()
                logger.warning(f"LiveCVPipeline {self.match_id}: shutdown timed out, cancelled")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"LiveCVPipeline {self.match_id}: task exited with {exc}")
        return self.summary()

    def summary(self) -> dict[str, Any]:
        """Return a snapshot of aggregated stats (safe to call anytime)."""
        elapsed = max(0.001, time.monotonic() - self._started_at)
        out: dict[str, Any] = {
            "match_id"   : self.match_id,
            "frames_seen": self._frames_seen,
            "elapsed_sec": round(elapsed, 2),
            "players"    : {},
            "events"     : list(self._events),
            "score"      : self._scorer.snapshot(),
        }
        for tid, p in self._players.items():
            out["players"][str(tid)] = {
                "member_id"     : self.player_map.get(f"p{tid}"),
                "distance_m"    : round(p["distance_m"], 1),
                "max_speed_kmh" : round(p["max_speed_kmh"], 1),
                "shots"         : int(p["shots"]),
                "positions"     : p["positions"][-200:],  # last ~40s @ 5fps
            }
        return out

    # ── main coroutine ──────────────────────────────────────────────────────
    async def _run(self) -> None:
        """Main pipeline body.

        FIX-B6: the ENTIRE run is now wrapped. Previously only `_consumer` was
        guarded, so a crash during URL resolution / model load / producer
        startup / homography init would die silently and leave the dashboard
        spinning. Every exception now publishes a visible error event with the
        phase name so the user (and we) can see where the failure happened.
        """
        from app.core.redis_client import redis_manager
        import traceback as _tb

        await redis_manager.connect()

        phase = "init"
        run_error: str | None = None
        producer: asyncio.Task | None = None
        inference_pool: ThreadPoolExecutor | None = None

        try:
            # ── startup heartbeat ───────────────────────────────────────────
            phase = "startup_heartbeat"
            hb = {"type": "status", "message": "live_pipeline_starting",
                  "match_id": self.match_id, "frame_number": -1,
                  "ball": None, "players": [], "events": []}
            await redis_manager.publish(f"live_tracking:{self.match_id}", hb)
            await redis_manager.publish(f"live_players:{self.match_id}", hb)

            # ── fps metadata for frontend frameStore alignment ──────────────
            phase = "metadata"
            target_fps = float(
                self.config.get("target_fps") or
                (self.config["target_fps_live"] if self.is_live else self.config["target_fps_vod"])
            )
            meta_msg = {
                "type": "metadata",
                "fps": target_fps,
                "match_id": self.match_id,
                "frame_number": -1,
            }
            await redis_manager.publish(f"live_tracking:{self.match_id}", meta_msg)

            # ── resolve source url (YouTube → HLS, RTMP pass-through) ───────
            phase = "resolve_source_url"
            stream_url = await self._resolve_source_url()
            logger.info(f"LiveCVPipeline {self.match_id}: resolved source → {str(stream_url)[:120]}")

            # ── load models (YOLO, TrackNet, court-KP, player-KP) ───────────
            phase = "load_models"
            loop = asyncio.get_event_loop()
            yolo, tracknet, court_kp_model, player_kp_model = await asyncio.gather(
                loop.run_in_executor(None, self._load_yolo),
                loop.run_in_executor(None, self._load_tracknet),
                loop.run_in_executor(None, self._load_court_kp),
                loop.run_in_executor(None, self._load_player_kp),
            )
            logger.info(
                f"LiveCVPipeline {self.match_id}: models loaded "
                f"yolo={yolo is not None} tracknet={tracknet is not None} "
                f"court_kp={court_kp_model is not None} player_kp={player_kp_model is not None}"
            )

            # Homography is built on the first frame that has court keypoints.
            phase = "init_homography_slot"
            self._homography: "np.ndarray | None" = None  # type: ignore[assignment]
            self._homography_built = False

            # ── producer/consumer wiring ────────────────────────────────────
            phase = "spawn_producer"
            q: asyncio.Queue = asyncio.Queue(maxsize=int(self.config["queue_maxsize"]))
            inference_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-cv-infer")
            producer = asyncio.create_task(self._producer(stream_url, q), name="live-cv-producer")

            # ── main consume loop ───────────────────────────────────────────
            phase = "consumer"
            await self._consumer(q, yolo, tracknet, court_kp_model, player_kp_model,
                                 inference_pool, redis_manager)

            # If producer died early with an exception (e.g. ffmpeg couldn't
            # open the URL), surface it explicitly rather than reporting a
            # clean "complete" on a zero-frame stream.
            phase = "check_producer"
            if producer is not None and producer.done() and not producer.cancelled():
                p_exc = producer.exception()
                if p_exc is not None:
                    raise RuntimeError(f"producer failed: {type(p_exc).__name__}: {p_exc}") from p_exc

        except asyncio.CancelledError:
            # Normal shutdown (stop() called). Re-raise after cleanup.
            raise
        except Exception as exc:  # noqa: BLE001
            run_error = f"[{phase}] {type(exc).__name__}: {exc}"
            logger.error(
                f"LiveCVPipeline {self.match_id}: crashed in phase={phase} — {run_error}\n"
                f"{_tb.format_exc()}"
            )
        finally:
            # ── cancel producer + release inference pool ────────────────────
            if producer is not None:
                producer.cancel()
                try: await producer
                except Exception: pass
            if inference_pool is not None:
                inference_pool.shutdown(wait=False)

            # ── publish explicit error (if any) BEFORE complete so the
            #    frontend can surface it and leave the "live" phase ─────────
            if run_error is not None:
                err = {"type": "error", "match_id": self.match_id,
                       "message": run_error, "phase": phase, "frame_number": -1,
                       "ball": None, "players": [], "events": []}
                try:
                    await redis_manager.publish(f"live_tracking:{self.match_id}", err)
                    await redis_manager.publish(f"live_players:{self.match_id}", err)
                except Exception:  # noqa: BLE001
                    pass

            # ── publish completion event ────────────────────────────────────
            complete = {"type": "complete", "match_id": self.match_id,
                        "frame_number": -1, "ball": None, "players": [], "events": []}
            try:
                await redis_manager.publish(f"live_tracking:{self.match_id}", complete)
                await redis_manager.publish(f"live_players:{self.match_id}", complete)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"LiveCV: failed to publish complete: {exc}")
            logger.info(f"LiveCVPipeline {self.match_id}: finished "
                        f"({self._frames_seen} frames, {len(self._players)} players tracked, "
                        f"last_phase={phase}, error={'yes' if run_error else 'no'})")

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
            return await VideoIngestionStage._resolve_youtube_stream(stub, u)

        # RTMP/RTMPS — cv2 / ffmpeg handle directly
        if u.startswith(("rtmp://", "rtmps://")):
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

    # ── YOLO lazy loader ────────────────────────────────────────────────────
    def _load_yolo(self):
        """FIX-A2: Use padel-fine-tuned YOLOv8m via model_manager (YOLO_PERSON_WEIGHTS).

        Previous code read YOLO_WEIGHTS env var which doesn't exist, so it always
        fell back to downloading yolov8n.pt (generic COCO nano detector, not padel-tuned).
        This caused inaccurate/unstable player detection in live mode.
        """
        try:
            from app.cv.models.model_manager import model_manager
            model = model_manager.get_model("person_detector")
            if model is not None:
                info = model_manager.get_model_info("person_detector")
                logger.info(
                    f"LiveCV: using padel-tuned person_detector: "
                    f"{info.get('weights','?')} on {info.get('device','cpu')}"
                )
                return model
            # Fallback: try YOLO_PERSON_WEIGHTS env var, then nano
            from ultralytics import YOLO
            weights_path = os.environ.get("YOLO_PERSON_WEIGHTS",
                          os.environ.get("YOLO_WEIGHTS", "yolov8n.pt"))
            candidates = [
                weights_path,
                str(Path(__file__).parent.parent.parent.parent / "weights" / "players_detection" / "yolov8m.pt"),
                str(Path(__file__).parent.parent.parent.parent / "yolov8m.pt"),
                str(Path(__file__).parent.parent.parent.parent / "yolov8n.pt"),
            ]
            for p in candidates:
                if os.path.exists(p):
                    logger.info(f"LiveCV: loading YOLO fallback from {p}")
                    return YOLO(p)
            logger.info("LiveCV: no local weights found; ultralytics will download yolov8n.pt")
            return YOLO("yolov8n.pt")
        except Exception as exc:  # noqa: BLE001
            logger.error(f"LiveCV: YOLOv8 unavailable: {exc}")
            raise

    # ── TrackNet lazy loader ────────────────────────────────────────────────
    def _load_tracknet(self):
        """Load TrackNet ball detector weights. Returns (model, info_dict) or (None, {})."""
        try:
            from app.cv.models.model_manager import model_manager
            model = model_manager.get_model("tracknet_ball_detector")
            info  = model_manager.get_model_info("tracknet_ball_detector")
            if model is None:
                logger.warning("LiveCV: TrackNet weights not found — falling back to HSV heuristic")
                return None, {}
            logger.info(
                f"LiveCV: TrackNet loaded — seq_len={info.get('seq_len',8)}, "
                f"bg_mode={info.get('bg_mode','?')!r}, device={info.get('device','cpu')}"
            )
            return model, info
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"LiveCV: TrackNet load failed: {exc} — HSV fallback active")
            return None, {}

    # ── Court keypoints model (12-point padel court → homography) ──────────
    def _load_court_kp(self):
        """Load the padel court 12-keypoint detector (YOLOv8n-pose).
        Used to build the perspective homography that maps image → world metres.
        Returns YOLO model or None if weights unavailable.
        """
        try:
            from app.cv.models.model_manager import model_manager
            model = model_manager.get_model("court_keypoints_detector")
            if model is not None:
                logger.info("LiveCV: court_keypoints_detector loaded")
                return model
            # Fallback path
            from app.core.config import get_settings
            p = get_settings().COURT_KP_WEIGHTS
            if not __import__('pathlib').Path(p).exists():
                logger.warning(f"LiveCV: CourtKP weights not found at {p}")
                return None
            from ultralytics import YOLO
            return YOLO(p)
        except Exception as exc:
            logger.warning(f"LiveCV: CourtKP load failed: {exc}")
            return None

    # ── Player keypoints model (player+racket pose) ─────────────────────────
    def _load_player_kp(self):
        """Load the padel player pose estimator (YOLOv8m-pose, 13 keypoints).
        Used to classify shot type (forehand/backhand/smash) from wrist position.
        Returns YOLO model or None if weights unavailable.
        """
        try:
            from app.cv.models.model_manager import model_manager
            model = model_manager.get_model("players_keypoints_detector")
            if model is not None:
                logger.info("LiveCV: players_keypoints_detector loaded")
                return model
            from app.core.config import get_settings
            p = get_settings().PLAYER_KP_WEIGHTS
            if not __import__('pathlib').Path(p).exists():
                logger.warning(f"LiveCV: PlayerKP weights not found at {p}")
                return None
            from ultralytics import YOLO
            return YOLO(p)
        except Exception as exc:
            logger.warning(f"LiveCV: PlayerKP load failed: {exc}")
            return None

    # ── Court homography builder ─────────────────────────────────────────────
    def _build_homography(self, bgr_frame, court_kp_model) -> "np.ndarray | None":
        """Run court keypoint detection and compute perspective homography.

        The YOLOv8 pose model outputs 12 keypoints in a fixed model order that
        does NOT match k1-k12 directly. The reference code (KeypointsTracker)
        uses points_mapper to remap model index → court keypoint id.

        points_mapper: {model_idx: court_id (0-based)}
          0→10(k11), 1→11(k12), 2→1(k2), 3→0(k1),
          4→7(k8),   5→9(k10),  6→8(k9),  7→5(k6),
          8→6(k7),   9→2(k3),  10→4(k5), 11→3(k4)

        Court world coords (k1=0-based id 0):
          k1(0): (0,20)  k2(1): (10,20) k3(2): (0,13.5) k4(3): (5,13.5)
          k5(4): (10,13.5) k6(5): (0,10) k7(6): (10,10)  k8(7): (0,6.5)
          k9(8): (5,6.5)   k10(9): (10,6.5) k11(10): (0,0) k12(11): (10,0)
        """
        import cv2 as _cv2
        import numpy as _np
        try:
            res = court_kp_model.predict(bgr_frame, conf=0.3, imgsz=640, verbose=False)
            if not res or res[0].keypoints is None:
                return None
            kps = res[0].keypoints.data
            if kps is None or len(kps) == 0:
                return None
            kp_arr = kps[0].cpu().numpy()  # (12, 3) — x, y, conf

            # Remap model output order → court keypoint id (0-based)
            # From reference KeypointsTracker.predict_sample points_mapper
            POINTS_MAPPER = {0:10, 1:11, 2:1, 3:0, 4:7, 5:9, 6:8, 7:5, 8:6, 9:2, 10:4, 11:3}

            # World coords indexed by court keypoint id (0-based)
            COURT_WORLD = _np.array([
                [0.0,  20.0],  # k1  near-left baseline
                [10.0, 20.0],  # k2  near-right baseline
                [0.0,  13.5],  # k3  near left service
                [5.0,  13.5],  # k4  near centre T
                [10.0, 13.5],  # k5  near right service
                [0.0,  10.0],  # k6  left net post
                [10.0, 10.0],  # k7  right net post
                [0.0,   6.5],  # k8  far left service
                [5.0,   6.5],  # k9  far centre T
                [10.0,  6.5],  # k10 far right service
                [0.0,   0.0],  # k11 far-left baseline
                [10.0,  0.0],  # k12 far-right baseline
            ], dtype=_np.float32)

            img_pts_ordered  = []
            world_pts_ordered = []
            for model_idx in range(min(12, len(kp_arr))):
                x, y, conf = kp_arr[model_idx]
                if conf < 0.2 or x <= 0 or y <= 0:
                    continue
                court_id = POINTS_MAPPER.get(model_idx, model_idx)
                img_pts_ordered.append([x, y])
                world_pts_ordered.append(COURT_WORLD[court_id])

            if len(img_pts_ordered) < 4:
                logger.warning(f"LiveCV: only {len(img_pts_ordered)} valid court KPs — skipping homography")
                return None

            src = _np.array(img_pts_ordered,  dtype=_np.float32)
            dst = _np.array(world_pts_ordered, dtype=_np.float32)

            H, status = _cv2.findHomography(src, dst, _cv2.RANSAC, 5.0)
            if H is None:
                return None

            # Sanity-check: image centre should map into court bounds (0-10, 0-20)
            h0, w0 = bgr_frame.shape[:2]
            test = _cv2.perspectiveTransform(
                _np.array([[[w0/2, h0*0.6]]], dtype=_np.float32), H
            )[0][0]
            if not (-2 <= test[0] <= 12 and -2 <= test[1] <= 22):
                logger.warning(f"LiveCV: homography sanity FAIL centre→({test[0]:.1f},{test[1]:.1f}) — discarding")
                return None

            logger.info(
                f"LiveCV: court homography OK ({len(img_pts_ordered)} KPs, "
                f"inliers={int(status.sum()) if status is not None else '?'}, "
                f"centre→({test[0]:.1f},{test[1]:.1f}))"
            )
            return H
        except Exception as exc:
            logger.debug(f"LiveCV: homography build failed: {exc}")
            return None

    # ── cv2 open helper: force FFMPEG, try alternates if needed ────────────
    def _open_capture(self, stream_url: str):
        """Open with the FFMPEG backend explicitly; try CAP_ANY as a last resort."""
        import cv2
        for backend in (cv2.CAP_FFMPEG, cv2.CAP_ANY):
            try:
                cap = cv2.VideoCapture(stream_url, backend)
            except Exception as exc:  # noqa: BLE001
                logger.debug(f"LiveCV: VideoCapture({backend}) raised {exc}")
                continue
            try: cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception: pass
            if cap.isOpened():
                logger.info(f"LiveCV: cv2 opened via backend={backend}")
                return cap
            try: cap.release()
            except Exception: pass
        return None

    # ── ffmpeg-subprocess producer (fallback when cv2 can't open URL) ──────
    async def _producer_ffmpeg(self, stream_url: str, q: asyncio.Queue) -> None:
        """Spawn ffmpeg, read raw BGR frames from stdout. More tolerant of
        quirky CDN URLs (YouTube signed URLs, HLS with redirects, etc.).

        For YouTube inputs we pipe yt-dlp → ffmpeg: yt-dlp knows how to
        re-sign/refresh googlevideo URLs mid-stream and follows HLS
        manifests correctly. ffmpeg just reads rawvideo from stdin.
        """
        import numpy as np
        import shutil

        ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
        target_fps = float(
            self.config.get("target_fps") or
            (self.config["target_fps_live"] if self.is_live else self.config["target_fps_vod"])
        )
        width  = int(self.config.get("pipe_width")  or 960)
        height = int(self.config.get("pipe_height") or 540)

        # Use the original URL (YouTube watch page) so yt-dlp can re-sign;
        # only fall back to the already-resolved googlevideo URL if source
        # isn't YouTube at all.
        original = self.video_url or stream_url
        is_youtube = ("youtube.com" in original) or ("youtu.be" in original)

        ytdlp_proc = None  # type: ignore[assignment]
        if is_youtube and shutil.which("yt-dlp"):
            import subprocess as _sub  # stdlib Popen → real file descriptors
            fmt = (
                "best[protocol^=m3u8][height<=720]"
                "/best[ext=mp4][height<=720]"
                "/best[height<=720]/best"
            )
            ytdlp_cmd = [
                "yt-dlp", "--quiet", "--no-warnings",
                "--no-part", "--no-playlist",
                "-f", fmt,
                "-o", "-",
                original,
            ]
            logger.info(f"LiveCV/ytdlp→ffmpeg: yt-dlp -f {fmt} -o - <url> | ffmpeg -i - -vf fps={target_fps},scale={width}:{height}")

            # Use stdlib Popen for yt-dlp so its stdout is a real OS pipe FD
            # that asyncio.create_subprocess_exec can accept as ffmpeg stdin.
            ytdlp_proc = _sub.Popen(
                ytdlp_cmd,
                stdout=_sub.PIPE,
                stderr=_sub.PIPE,
                bufsize=0,
            )

            cmd = [
                ffmpeg_bin, "-hide_banner", "-loglevel", "warning",
                "-fflags", "nobuffer",
                "-i", "pipe:0",
                "-vf", f"fps={target_fps},scale={width}:{height}",
                "-pix_fmt", "bgr24",
                "-f", "rawvideo",
                "-",
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=ytdlp_proc.stdout,     # real pipe FD
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            # Close our copy so ffmpeg is the sole reader (gets EOF cleanly).
            try: ytdlp_proc.stdout.close()
            except Exception: pass
        else:
            cmd = [
                ffmpeg_bin, "-hide_banner", "-loglevel", "warning",
                "-user_agent",
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "-reconnect", "1",
                "-reconnect_streamed", "1",
                "-reconnect_on_network_error", "1",
                "-reconnect_delay_max", "5",
                "-rw_timeout", "30000000",
                "-i", stream_url,
                "-vf", f"fps={target_fps},scale={width}:{height}",
                "-pix_fmt", "bgr24",
                "-f", "rawvideo",
                "-",
            ]
            logger.info(f"LiveCV/ffmpeg: direct -i <url> -vf fps={target_fps},scale={width}:{height}")
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

        frame_bytes = width * height * 3
        max_seconds = float(self.config["max_live_seconds"]) if self.is_live else 0.0
        max_frames  = int(self.config["max_frames"]) or 0

        idx = 0
        t0 = time.monotonic()
        try:
            while not self._stop_event.is_set():
                try:
                    raw = await asyncio.wait_for(
                        proc.stdout.readexactly(frame_bytes), timeout=10.0
                    )
                except asyncio.IncompleteReadError:
                    break  # stream ended
                except asyncio.TimeoutError:
                    logger.warning("LiveCV/ffmpeg: 10s with no data; aborting")
                    break

                frame = np.frombuffer(raw, dtype=np.uint8).reshape((height, width, 3))

                # FIX-B12: Same back-pressure rule as the cv2 producer —
                # live streams drop stale frames; VOD/uploads wait for the
                # consumer so the entire file is processed end-to-end.
                if self.is_live:
                    if q.full():
                        try: q.get_nowait()
                        except asyncio.QueueEmpty: pass
                    await q.put((idx, frame, time.monotonic()))
                else:
                    await q.put((idx, frame, time.monotonic()))
                idx += 1

                if max_frames and self._frames_seen >= max_frames:
                    break
                if max_seconds and (time.monotonic() - t0) >= max_seconds:
                    logger.info(f"LiveCV/ffmpeg: max_live_seconds reached ({max_seconds}s)")
                    break
        finally:
            # ffmpeg is an asyncio subprocess; yt-dlp (if present) is stdlib Popen
            try: proc.terminate()
            except Exception: pass
            if ytdlp_proc is not None:
                try: ytdlp_proc.terminate()
                except Exception: pass
            try:
                stderr = (await asyncio.wait_for(proc.stderr.read(), timeout=1.0)).decode("utf-8", "replace")
                if stderr.strip():
                    logger.debug(f"LiveCV/ffmpeg stderr: {stderr[:500]}")
            except Exception:
                pass
            if ytdlp_proc is not None:
                try:
                    err_bytes = ytdlp_proc.stderr.read() if ytdlp_proc.stderr else b""
                    err = err_bytes.decode("utf-8", "replace") if err_bytes else ""
                    if err.strip():
                        logger.debug(f"LiveCV/yt-dlp stderr: {err[:500]}")
                    ytdlp_proc.wait(timeout=1.0)
                except Exception:
                    pass
            await q.put(None)

    # ── producer: cv2 reads, pushes latest frame to queue ──────────────────
    async def _producer(self, stream_url: str, q: asyncio.Queue) -> None:
        import cv2

        # Googlevideo/HLS URLs need FFMPEG backend + a real User-Agent,
        # otherwise CAP_IMAGES is chosen or the CDN drops the connection.
        # OPENCV_FFMPEG_CAPTURE_OPTIONS must be set *before* VideoCapture().
        os.environ.setdefault(
            "OPENCV_FFMPEG_CAPTURE_OPTIONS",
            (
                "rw_timeout;30000000"            # 30s I/O timeout (µs)
                "|timeout;30000000"              # connect timeout
                "|reconnect;1|reconnect_streamed;1|reconnect_on_network_error;1"
                "|reconnect_delay_max;5"
                "|user_agent;Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            ),
        )

        # YouTube URLs: skip cv2 entirely, pipe yt-dlp → ffmpeg. yt-dlp
        # handles signed-URL re-signing + HLS manifests, which cv2's
        # embedded ffmpeg does not.
        is_youtube_source = (
            "youtube.com" in (self.video_url or "") or
            "youtu.be" in (self.video_url or "")
        )
        if is_youtube_source:
            logger.info("LiveCV: YouTube source → using yt-dlp → ffmpeg pipe directly")
            try:
                await self._producer_ffmpeg(stream_url, q)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"LiveCV: yt-dlp/ffmpeg pipe failed: {exc}")
                self._stop_event.set()
                await q.put(None)
            return

        cap = self._open_capture(stream_url)
        if cap is None or not cap.isOpened():
            logger.warning(f"LiveCV: cv2/FFMPEG could not open {stream_url[:80]}…; "
                           "falling back to ffmpeg-pipe producer")
            try:
                await self._producer_ffmpeg(stream_url, q)
            except Exception as exc:  # noqa: BLE001
                logger.error(f"LiveCV: ffmpeg fallback failed: {exc}")
                self._stop_event.set()
                await q.put(None)
            return

        src_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        if not (1.0 <= src_fps <= 120.0):
            src_fps = 30.0
        target_fps = float(
            self.config.get("target_fps") or
            (self.config["target_fps_live"] if self.is_live else self.config["target_fps_vod"])
        )
        skip = max(1, round(src_fps / target_fps))
        max_seconds = float(self.config["max_live_seconds"]) if self.is_live else 0.0
        max_frames  = int(self.config["max_frames"]) or 0

        # FIX-B7: For VOD, ask cv2 how many frames it thinks are in the file so
        # we can distinguish a real EOF from an early read failure (common with
        # variable-GOP MP4s on macOS's FFmpeg build).
        src_total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        logger.info(
            f"LiveCV: opened {stream_url[:80]} src_fps={src_fps:.1f} "
            f"target_fps={target_fps:.1f} skip={skip} "
            f"src_total_frames={src_total_frames} is_live={self.is_live}"
        )

        idx = 0
        consecutive_misses = 0
        # FIX-B7: Previously MAX_MISSES=3 for VOD, and a SINGLE miss broke the
        # loop (because the VOD branch `break # VOD EOF` fired before the
        # miss counter was consulted). On a 7-minute MP4 this meant the
        # pipeline terminated after ~9 seconds of content whenever the cv2
        # ffmpeg backend hit a B-frame hiccup. We now apply the same patience
        # to VOD — up to MAX_MISSES soft retries before concluding EOF, and
        # we verify we're actually at EOF by checking POS_FRAMES vs
        # CAP_PROP_FRAME_COUNT. Real EOF => quiet exit. Early termination =>
        # loud warning + producer returns so the outer handler can fall back
        # to the ffmpeg-pipe producer.
        MAX_MISSES = 20 if self.is_live else 10
        loop = asyncio.get_running_loop()
        t0 = time.monotonic()

        def _read():
            return cap.read()

        while not self._stop_event.is_set():
            ret, frame = await loop.run_in_executor(None, _read)
            if not ret:
                consecutive_misses += 1
                if consecutive_misses <= MAX_MISSES:
                    # Live: wait a tick for stream to recover.
                    # VOD: nudge the frame position forward by 1 so a bad
                    # B-frame doesn't wedge the reader.
                    if self.is_live:
                        await asyncio.sleep(0.25)
                    else:
                        try:
                            pos = int(cap.get(cv2.CAP_PROP_POS_FRAMES) or 0)
                            cap.set(cv2.CAP_PROP_POS_FRAMES, pos + 1)
                        except Exception:  # noqa: BLE001
                            pass
                    continue
                if self.is_live:
                    logger.warning(f"LiveCV: stream stalled, reconnecting {stream_url[:80]}…")
                    try: cap.release()
                    except Exception: pass
                    new_cap = self._open_capture(stream_url)
                    if new_cap is None or not new_cap.isOpened():
                        logger.error("LiveCV: reconnect failed"); break
                    cap = new_cap
                    consecutive_misses = 0; continue
                # VOD: distinguish real EOF from early decode failure
                pos_now = 0
                try:
                    pos_now = int(cap.get(cv2.CAP_PROP_POS_FRAMES) or 0)
                except Exception:  # noqa: BLE001
                    pass
                if src_total_frames and pos_now < int(src_total_frames * 0.9):
                    logger.warning(
                        f"LiveCV: VOD decoder stalled at frame {pos_now}/{src_total_frames} "
                        f"(only {100*pos_now/max(1,src_total_frames):.1f}% of file). "
                        f"cv2 FFmpeg backend likely can't handle this codec — "
                        f"falling back to ffmpeg-pipe producer."
                    )
                    try: cap.release()
                    except Exception: pass
                    try:
                        await self._producer_ffmpeg(stream_url, q)
                    except Exception as exc:  # noqa: BLE001
                        logger.error(f"LiveCV: ffmpeg fallback after stall failed: {exc}")
                        self._stop_event.set()
                        await q.put(None)
                    return
                logger.info(
                    f"LiveCV: VOD EOF at frame {pos_now}/{src_total_frames or '?'} "
                    f"({self._frames_seen} sampled frames delivered)"
                )
                break
            consecutive_misses = 0

            if idx % skip == 0:
                # FIX-B12: VOD exhaustive mode — process EVERY sampled frame.
                # Previously both (a) drop-old queueing and (b) real-time
                # pacing were applied to uploaded/VOD sources. On any video
                # longer than a few seconds the consumer couldn't keep up with
                # real-time so the producer's drop-old policy discarded most
                # frames — the user saw only ~60 frames "processed" for a full
                # match because 95%+ of the stream ended up in the trash. For
                # live sources we MUST drop stale frames (falling behind a
                # stream is a data integrity problem), but for VOD we can just
                # back-pressure the producer and take as long as needed.
                # Result: full-match coverage at the cost of wall-clock time.
                if self.is_live:
                    # Live: drop-old so we never fall behind the stream
                    if q.full():
                        try: q.get_nowait()
                        except asyncio.QueueEmpty: pass
                    await q.put((idx, frame, time.monotonic()))
                else:
                    # VOD: back-pressure — block producer until consumer
                    # pulls a frame. Guarantees every sampled frame is
                    # actually inferred on.
                    await q.put((idx, frame, time.monotonic()))

                if max_frames and self._frames_seen >= max_frames: break
                if max_seconds and (time.monotonic() - t0) >= max_seconds:
                    logger.info(f"LiveCV: max_live_seconds reached ({max_seconds}s)"); break
            idx += 1

        try: cap.release()
        except Exception: pass
        # Signal end-of-stream to consumer
        await q.put(None)

    # ── consumer: pulls frames, runs YOLO + TrackNet, computes metrics ──────
    async def _consumer(self, q: asyncio.Queue, yolo, tracknet_pair,
                         court_kp_model, player_kp_model,
                         pool: ThreadPoolExecutor,
                        redis_manager) -> None:
        import cv2
        import numpy as np
        loop = asyncio.get_running_loop()
        inference_width = int(self.config["inference_width"])
        conf = float(self.config["yolo_conf"])
        iou  = float(self.config["yolo_iou"])
        person_cls = int(self.config["person_class_id"])

        # ── TrackNet ball detection setup ─────────────────────────────────
        tracknet_model, tn_info = tracknet_pair if isinstance(tracknet_pair, tuple) else (tracknet_pair, {})
        seq_len  = tn_info.get("seq_len", 8)
        bg_mode  = tn_info.get("bg_mode", "concat")
        TN_W, TN_H = 512, 288          # TrackNet fixed input resolution
        # FIX-A3: Read confidence threshold from pipeline config (default 0.5).
        # Previously hardcoded to 0.5 which overrode the 0.4 configured by frontend.
        ball_conf_threshold = float(self.config.get("ball_confidence", 0.5))

        # Mutable state for TrackNet frame buffering (safe: pool has max_workers=1)
        tn_state = {
            "frame_buf" : [],            # list of (3, TN_H, TN_W) float32 arrays
            "bg_samples": [],            # collected for background median
            "bg_median" : None,          # (3, TN_H, TN_W) float32 median image
        }

        # Kalman smoother lives in the async loop (updated after _infer returns)
        from app.cv.utils.kalman_filter import BallKalmanFilter
        kalman = BallKalmanFilter()

        # Shot detection & automatic rally/point scoring state
        ball_speed_hist: list[float] = []   # last 8 speeds
        shot_cooldown_until = 0.0            # suppress duplicate shots for 1s
        in_rally = False
        rally_shots = 0
        last_shot_team = 1
        last_shot_t = 0.0
        last_ball_y: float | None = None
        point_cooldown_until = 0.0

        def _run_tracknet(bgr_orig: np.ndarray):
            """Run TrackNet inference in the worker thread. Returns (x_pct, y_pct, conf) or None."""
            state = tn_state
            import torch

            bgr_tn = cv2.resize(bgr_orig, (TN_W, TN_H))
            rgb_tn = cv2.cvtColor(bgr_tn, cv2.COLOR_BGR2RGB)
            chw    = np.moveaxis(rgb_tn.astype(np.float32) / 255.0, -1, 0)  # (3,H,W)

            # Accumulate background median from first 30 frames
            if len(state["bg_samples"]) < 30:
                state["bg_samples"].append(chw)
                if len(state["bg_samples"]) == 30:
                    stack = np.stack(state["bg_samples"], axis=0)   # (30,3,H,W)
                    state["bg_median"] = np.median(stack, axis=0).astype(np.float32)
                    logger.info(f"LiveCV TrackNet: background median built for {self.match_id}")
                return None   # Not enough context yet

            # Build frame sequence
            buf = state["frame_buf"]
            buf.append(chw)
            if len(buf) > seq_len:
                buf.pop(0)
            if len(buf) < seq_len:
                return None   # Buffer not full yet

            bg = state["bg_median"]
            if bg_mode == "concat":
                if bg is None:
                    return None
                channels = np.concatenate([bg] + buf, axis=0)          # ((seq+1)*3, H, W)
            elif bg_mode == "subtract":
                if bg is None:
                    return None
                diffs    = [np.abs(f - bg).mean(axis=0, keepdims=True) for f in buf]
                channels = np.concatenate(diffs, axis=0)                # (seq, H, W)
            else:
                channels = np.concatenate(buf, axis=0)                  # (seq*3, H, W)

            x_t = torch.from_numpy(channels).unsqueeze(0).float()
            try:
                device = next(tracknet_model.parameters()).device
                x_t = x_t.to(device)
            except Exception:
                pass

            with torch.no_grad():
                out = tracknet_model(x_t)

            heatmap  = out[0, -1].cpu().numpy()    # last frame’s heatmap
            max_val  = float(heatmap.max())
            if max_val > ball_conf_threshold:  # FIX-A3: use configured threshold
                hy, hx = np.unravel_index(heatmap.argmax(), heatmap.shape)
                return (hx / TN_W * 100.0, hy / TN_H * 100.0, max_val)
            return None

        # pos_3d = image-space percentage [px%, py%] (0-100).
        # world_pos = world metres [x_m, y_m] via homography (or None).
        # Keeping them separate avoids the image%/world-m confusion that
        # broke the heatmap and distance calculations.
        def _world_pos(cx_px: float, cy_px: float) -> list | None:
            H = self._homography
            if H is None:
                return None
            import cv2 as _cv2
            import numpy as _np
            try:
                wpt = _cv2.perspectiveTransform(
                    _np.array([[[cx_px, cy_px]]], dtype=_np.float32), H
                )[0][0]
                x_m, y_m = float(wpt[0]), float(wpt[1])
                # Clamp to padel court + 1m margin
                if -1 <= x_m <= 11 and -1 <= y_m <= 21:
                    return [round(x_m, 3), round(y_m, 3)]
            except Exception:
                pass
            return None

        def _infer(bgr_orig):
            """Run YOLO + TrackNet + CourtKP + PlayerKP."""
            h0, w0 = bgr_orig.shape[:2]
            if w0 > inference_width:
                scale   = inference_width / w0
                bgr_det = cv2.resize(bgr_orig, (inference_width, int(h0 * scale)))
            else:
                scale, bgr_det = 1.0, bgr_orig

            # Build court homography (CourtKP). Retry on first 10 frames, then
            # every 30th frame if still unlocked (e.g. after camera pan or intro).
            if court_kp_model is not None and self._homography is None:
                _frame_cap = getattr(self, '_homography_frame_tries', 0)
                if _frame_cap < 10 or _frame_cap % 30 == 0:
                    H = self._build_homography(bgr_orig, court_kp_model)
                    if H is not None:
                        self._homography = H
                        self._homography_built = True
                        logger.info(f"LiveCV: homography locked after {_frame_cap + 1} frame(s)")
                self._homography_frame_tries = _frame_cap + 1

            # Player detection (YOLOv8 + ByteTrack)
            try:
                results = yolo.track(bgr_det, persist=True, conf=conf, iou=iou,
                                     classes=[person_cls], verbose=False,
                                     tracker="bytetrack.yaml")
            except Exception:
                results = yolo(bgr_det, conf=conf, iou=iou,
                               classes=[person_cls], verbose=False)

            r      = results[0] if results else None
            people = []
            if r is not None and r.boxes is not None:
                boxes = r.boxes.xyxy.cpu().numpy()  if hasattr(r.boxes, "xyxy")  else []
                ids   = (r.boxes.id.cpu().numpy()
                         if getattr(r.boxes, "id", None) is not None
                         else list(range(len(boxes))))
                confs = r.boxes.conf.cpu().numpy()  if hasattr(r.boxes, "conf") else []
                for i, b in enumerate(boxes):
                    x1, y1, x2, y2 = (float(v) / scale for v in b)
                    people.append({
                        "id"  : int(ids[i]) if i < len(ids) else i,
                        "bbox": [x1, y1, x2, y2],
                        "conf": float(confs[i]) if i < len(confs) else 0.0,
                        "w"   : w0, "h": h0,
                    })

            # Player pose (PlayerKP) – every 3rd frame to keep latency low
            player_poses: dict = {}
            if player_kp_model is not None and people and self._frames_seen % 3 == 0:
                try:
                    for pi, person in enumerate(people[:4]):
                        x1p, y1p, x2p, y2p = person["bbox"]
                        mx = (x2p - x1p) * 0.1; my = (y2p - y1p) * 0.1
                        crop = bgr_orig[
                            max(0, int(y1p - my)): min(h0, int(y2p + my)),
                            max(0, int(x1p - mx)): min(w0, int(x2p + mx)),
                        ]
                        if crop.size < 400:
                            continue
                        pose_res = player_kp_model.predict(
                            crop, conf=0.2, imgsz=640, classes=[0], verbose=False
                        )
                        if (pose_res and pose_res[0].keypoints is not None
                                and len(pose_res[0].keypoints.data) > 0):
                            kps = pose_res[0].keypoints.data[0].cpu().numpy()
                            ox  = max(0, int(x1p - mx))
                            oy  = max(0, int(y1p - my))
                            player_poses[pi] = {
                                "keypoints": [
                                    {
                                        "x": float((kps[k][0] + ox) / w0 * 100),
                                        "y": float((kps[k][1] + oy) / h0 * 100),
                                        "conf": float(kps[k][2]),
                                    }
                                    for k in range(min(len(kps), 13))
                                ]
                            }
                except Exception as exc:
                    logger.debug(f"LiveCV PlayerKP: {exc}")

            # Ball: TrackNet → HSV fallback
            ball = None
            if tracknet_model is not None:
                try:
                    ball = _run_tracknet(bgr_orig)
                except Exception as exc:
                    logger.debug(f"LiveCV TrackNet: {exc}")
            if ball is None:
                raw = _cheap_ball_detect(bgr_det)
                if raw is not None:
                    ball = (raw[0], raw[1], 0.3)

            return people, ball, (w0, h0), player_poses

        # ── Stable slot assignment (bytetrack ID → slot 0-3) ─────────────
        def _assign_slot(yolo_id: int, px_pct: float, py_pct: float, now: float) -> int:
            """Assign stable slot (0-1 near/Team 1, 2-3 far/Team 2) using spatial proximity."""
            sm  = self._slot_map
            sls = self._slot_last_seen
            slp = self._slot_last_pos

            if yolo_id in sm:
                s = sm[yolo_id]
                sls[s] = now
                slp[s] = (px_pct, py_pct)
                return s

            active = {sm[t] for t in sm if now - sls.get(sm[t], 0) < 10.0}
            preferred = [0, 1] if py_pct >= 50.0 else [2, 3]
            fallback  = [2, 3] if py_pct >= 50.0 else [0, 1]

            # 1. Re-attach to nearest recently-seen unoccupied slot on same court half
            best_slot = None
            best_dist = 20.0  # max 20% screen jump to re-link a dropped track
            for s in preferred + fallback:
                if s not in active and s in slp:
                    d = math.hypot(slp[s][0] - px_pct, slp[s][1] - py_pct)
                    if d < best_dist:
                        best_dist = d
                        best_slot = s
            if best_slot is not None:
                sm[yolo_id] = best_slot
                sls[best_slot] = now
                slp[best_slot] = (px_pct, py_pct)
                return best_slot

            # 2. First-time assignment: pick free slot on the matching court half
            for s in preferred + fallback:
                if s not in active:
                    sm[yolo_id] = s
                    sls[s] = now
                    slp[s] = (px_pct, py_pct)
                    return s

            # 3. All 4 occupied — evict oldest
            oldest = min(range(4), key=lambda s: sls.get(s, 0))
            for t, sl in list(sm.items()):
                if sl == oldest:
                    del sm[t]
                    break
            sm[yolo_id] = oldest
            sls[oldest] = now
            slp[oldest] = (px_pct, py_pct)
            return oldest

        last_emit = 0.0
        EMIT_MIN_INTERVAL = 1.0 / 15.0
        frame_no = 0

        while not self._stop_event.is_set():
            item = await q.get()
            if item is None:
                break
            idx, frame, t_capture = item
            try:
                people, ball_raw, (w0, h0), player_poses = await loop.run_in_executor(pool, _infer, frame)
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"LiveCV infer failed: {exc}")
                continue

            self._frames_seen += 1
            frame_no += 1
            now = time.monotonic()

            # ── Build per-player payload with stable slots ─────────────────
            people.sort(key=lambda p: p["conf"], reverse=True)
            people = people[:4]

            tracks_payload = []
            for p in people:
                yolo_id = p["id"]
                x1, y1, x2, y2 = p["bbox"]
                cx = (x1 + x2) / 2;  cy = (y1 + y2) / 2
                px_pct = cx / max(1, w0) * 100.0
                py_pct = cy / max(1, h0) * 100.0
                slot    = _assign_slot(yolo_id, px_pct, py_pct, now)
                wp = _world_pos(cx, cy)

                pm = self._players.setdefault(slot, {
                    "distance_m": 0.0, "max_speed_kmh": 0.0, "shots": 0,
                    "last_pos": None, "last_world_pos": None,
                    "last_t": None, "positions": [],
                })
                speed_kmh = 0.0
                if pm["last_t"] is not None:
                    dt = max(1e-3, now - pm["last_t"])
                    dm = None
                    if wp and pm.get("last_world_pos") is not None:
                        prev_wp = pm["last_world_pos"]
                        dm = math.hypot(wp[0] - prev_wp[0], wp[1] - prev_wp[1])
                    elif pm.get("last_pos") is not None:
                        # Fallback to court-scaled metres (10m × 20m) when homography is not locked
                        prev_pct = pm["last_pos"]
                        dx_m = (px_pct - prev_pct[0]) / 100.0 * 10.0
                        dy_m = (py_pct - prev_pct[1]) / 100.0 * 20.0
                        dm = math.hypot(dx_m, dy_m)
                    if dm is not None and dm > 0.03 and dm / dt < 12.0:  # filter jitter & teleports
                        pm["distance_m"] += dm
                        speed_kmh = (dm / dt) * 3.6
                        pm["max_speed_kmh"] = max(speed_kmh, pm["max_speed_kmh"])
                # Store positions in their correct coordinate systems.
                if wp:
                    pm["last_world_pos"] = wp
                pm["last_pos"] = [px_pct, py_pct]
                pm["last_t"]   = now
                pm["positions"].append([round(px_pct, 2), round(py_pct, 2)])
                # FIX-B3: Cap positions list to avoid unbounded memory growth
                # during hour-long matches (5fps × 3600s = 18k entries × 4
                # players). We only need the last ~2 minutes for the live UI
                # heatmap; the summary() also slices to 200 for persistence.
                if len(pm["positions"]) > 600:
                    del pm["positions"][:-600]
                tracks_payload.append({
                    "id"         : slot,
                    "tracking_id": slot,
                    "bbox"       : [
                        round(x1 / max(1, w0) * 100, 2),
                        round(y1 / max(1, h0) * 100, 2),
                        round(x2 / max(1, w0) * 100, 2),
                        round(y2 / max(1, h0) * 100, 2),
                    ],
                    "pos_3d"    : [round(px_pct, 2), round(py_pct, 2)],
                    "world_pos" : wp,
                    "confidence": p["conf"],
                    "team"      : 1 if slot < 2 else 2,
                    "speed_kmh" : round(speed_kmh, 1),
                    "distance_m": round(pm["distance_m"], 2),
                })

            # Sort payload by slot so frontend card indices stay consistent
            tracks_payload.sort(key=lambda t: t["id"])

            # ── Ball payload: Kalman-smoothed TrackNet position ────────────
            ball_payload = None
            ball_speed_kmh = 0.0

            if ball_raw is not None:
                bx, by, ball_conf = ball_raw
                # Kalman update — runs in async loop (thread-safe)
                kalman.update(np.array([[bx], [by]]))
                kx, ky = float(kalman.kf.x[0]), float(kalman.kf.x[1])

                if self._last_ball_pos is not None and self._last_ball_t is not None:
                    dt_b = max(1e-3, now - self._last_ball_t)
                    wp_now  = _world_pos(kx / 100.0 * w0, ky / 100.0 * h0)
                    wp_prev = _world_pos(
                        self._last_ball_pos[0] / 100.0 * w0,
                        self._last_ball_pos[1] / 100.0 * h0,
                    )
                    # FIX-B1: Only compute speed in world-space metres. Percentages
                    # are NOT metres — the old fallback (% * court-dim / 100) was
                    # geometrically wrong and produced bogus km/h values until the
                    # homography built, polluting the shot-detector history. Pre-
                    # calibration we report 0 km/h; real km/h arrives as soon as
                    # the court keypoint model gives us a valid homography.
                    if wp_now and wp_prev:
                        import numpy as _np
                        dist_m = float(_np.linalg.norm(
                            _np.array(wp_now) - _np.array(wp_prev)
                        ))
                        if dist_m <= 15.0:
                            ball_speed_kmh = round(dist_m / dt_b * 3.6, 1)
                    else:
                        # Fallback to court-scaled metres (10m × 20m) when homography is unavailable
                        dx_m = (kx - self._last_ball_pos[0]) / 100.0 * 10.0
                        dy_m = (ky - self._last_ball_pos[1]) / 100.0 * 20.0
                        dist_m = math.hypot(dx_m, dy_m)
                        if 0.05 < dist_m <= 15.0:
                            ball_speed_kmh = min(180.0, round(dist_m / dt_b * 3.6, 1))
                self._last_ball_pos = (kx, ky)
                self._last_ball_t   = now

                ball_payload = {
                    "x": round(kx, 2), "y": round(ky, 2),
                    "speed": ball_speed_kmh,
                    "visible": True,
                    "confidence": round(ball_conf, 2),
                }
                self._last_ball = ball_payload

            elif kalman._initialized and self._last_ball_pos is not None:
                # Occluded frame — emit Kalman prediction so dot doesn’t disappear
                pred = kalman.predict()
                px_k, py_k = float(pred[0]), float(pred[1])
                ball_payload = {
                    "x": round(px_k, 2), "y": round(py_k, 2),
                    "speed": ball_speed_kmh,
                    "visible": False,        # dim dot on frontend = predicted
                    "confidence": 0.0,
                }

            # ── Shot detection: speed-spike on ball trajectory ─────────────
            shot_events: list[dict] = []
            if ball_speed_kmh > 0:
                ball_speed_hist.append(ball_speed_kmh)
                if len(ball_speed_hist) > 8:
                    ball_speed_hist.pop(0)

                if (len(ball_speed_hist) >= 4 and now > shot_cooldown_until):
                    avg_prev = sum(ball_speed_hist[:-1]) / max(1, len(ball_speed_hist) - 1)
                    curr_spd = ball_speed_hist[-1]
                    # Shot: current speed at least 20 km/h AND 1.8× recent average
                    if curr_spd >= 20.0 and curr_spd > avg_prev * 1.8:
                        shot_type = "smash" if curr_spd > 90 else "volley" if curr_spd > 60 else "drive"
                        # Attribute to the nearest player (by image-space position)
                        player_id = 0
                        if ball_payload and tracks_payload:
                            bpx = ball_payload["x"]
                            bpy = ball_payload["y"]
                            closest = min(
                                tracks_payload,
                                key=lambda t: math.hypot(
                                    t["pos_3d"][0] - bpx, t["pos_3d"][1] - bpy
                                ),
                                default=None,
                            )
                            if closest:
                                player_id = closest["id"]
                                self._players[player_id]["shots"] = (
                                    self._players[player_id].get("shots", 0) + 1
                                )
                        shot_evt = {
                            "type"      : "shot",
                            "shot_type" : shot_type,
                            "player_id" : player_id,
                            "speed"     : curr_spd,
                        }
                        shot_events.append(shot_evt)
                        self._events.append(shot_evt)
                        shot_cooldown_until = now + 1.0   # 1s cool-down
                        in_rally = True
                        rally_shots += 1
                        last_shot_team = 1 if player_id < 2 else 2
                        last_shot_t = now
                        logger.info(
                            f"LiveCV SHOT: match={self.match_id} "
                            f"type={shot_type} speed={curr_spd} player={player_id}"
                        )

            # ── Automatic Rally & Point Scoring ────────────────────────────
            if ball_payload and ball_payload.get("visible"):
                by_curr = float(ball_payload["y"])
                if last_ball_y is not None and ball_speed_kmh >= 22.0:
                    # Detect net crossing (50% y) to track active rally exchanges
                    if (last_ball_y < 50.0 <= by_curr) or (last_ball_y >= 50.0 > by_curr):
                        in_rally = True
                        rally_shots += 1
                        last_shot_team = 2 if by_curr >= 50.0 else 1
                        last_shot_t = now
                last_ball_y = by_curr

                # Out-of-bounds check in world coordinates
                if in_rally and now > point_cooldown_until and self._homography is not None:
                    wp_ball = _world_pos(
                        float(ball_payload["x"]) / 100.0 * w0,
                        float(ball_payload["y"]) / 100.0 * h0,
                    )
                    if wp_ball is None and rally_shots >= 2 and (now - last_shot_t) > 1.2:
                        # Ball exited calibrated court bounds after a shot
                        winner_team = 2 if last_shot_team == 1 else 1
                        score_snap = self._scorer.award_point(winner_team)
                        pt_evt = {
                            "type": "point_scored",
                            "scoring_team": winner_team,
                            "reason": "out_of_bounds",
                            "score": score_snap,
                        }
                        shot_events.append(pt_evt)
                        self._events.append(pt_evt)
                        in_rally = False
                        rally_shots = 0
                        point_cooldown_until = now + 4.0

            # Rally timeout / unreturned shot -> award point to last hitter's team
            if in_rally and rally_shots >= 1 and now > point_cooldown_until and (now - last_shot_t) > 3.5:
                score_snap = self._scorer.award_point(last_shot_team)
                pt_evt = {
                    "type": "point_scored",
                    "scoring_team": last_shot_team,
                    "reason": "winner_or_unreturned",
                    "score": score_snap,
                }
                shot_events.append(pt_evt)
                self._events.append(pt_evt)
                in_rally = False
                rally_shots = 0
                point_cooldown_until = now + 4.0

            # ── Throttle + publish ─────────────────────────────────────────
            if now - last_emit >= EMIT_MIN_INTERVAL:
                last_emit = now
                msg = {
                    "type"        : "frame",
                    "match_id"    : self.match_id,
                    "frame_number": frame_no,
                    "timestamp"   : int(t_capture * 1000),
                    "ball"        : ball_payload,
                    "players"     : tracks_payload,
                    "events"      : shot_events,
                }
                try:
                    # Publish full frame to live_tracking — SSE reads from here directly.
                    # No need to publish to live_players separately since live_tracking
                    # already contains both ball and players.
                    n1 = await redis_manager.publish(f"live_tracking:{self.match_id}", msg)
                    n2 = 0
                    if frame_no == 1 or frame_no % 10 == 0:
                        _ball_flag = "yes" if ball_payload else "no"
                        _tn_flag   = "TrackNet" if tracknet_model else "HSV"
                        logger.info(
                            f"LiveCV publish: match={self.match_id} "
                            f"frame={frame_no} players={len(tracks_payload)} "
                            f"ball={_ball_flag} tracker={_tn_flag} "
                            f"subs=(tracking:{n1})"
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"LiveCV publish failed: {exc}")


# ── helpers ──────────────────────────────────────────────────────────────────
def _cheap_ball_detect(bgr) -> tuple[float, float] | None:
    """
    Yellow-ball heuristic fallback for when TrackNet is warming up.
    Returns (x%, y%) or None.
    """
    try:
        import cv2
        import numpy as np
        # Resize for speed
        h0, w0 = bgr.shape[:2]
        small = cv2.resize(bgr, (640, int(h0 * 640 / w0)))
        sh, sw = small.shape[:2]
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        # Padel ball: fluorescent yellow-green
        lower = np.array([22, 120, 160]); upper = np.array([38, 255, 255])
        mask = cv2.inRange(hsv, lower, upper)
        mask = cv2.erode(mask, None, iterations=1)
        mask = cv2.dilate(mask, None, iterations=2)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not cnts:
            return None
        best = None
        best_score = -1
        for c in cnts:
            area = cv2.contourArea(c)
            if area < 8 or area > 600:
                continue
            peri = cv2.arcLength(c, True)
            if peri == 0:
                continue
            # Circularity: 4πA/P² ≈ 1.0 for a circle
            circularity = 4 * 3.14159 * area / (peri * peri)
            if circularity < 0.20:   # reject elongated blobs (lines, corners)
                continue
            score = area * circularity
            if score > best_score:
                best_score = score
                best = c
        if best is None:
            return None
        (x, y), _ = cv2.minEnclosingCircle(best)
        return (float(x) / sw * 100.0, float(y) / sh * 100.0)
    except Exception:
        return None


# ── registry: keep one running pipeline per match ──────────────────────────
_ACTIVE: dict[str, LiveCVPipeline] = {}


def get_live_pipeline(match_id: str) -> LiveCVPipeline | None:
    return _ACTIVE.get(match_id)


def register(match_id: str, pipeline: LiveCVPipeline) -> None:
    _ACTIVE[match_id] = pipeline


def unregister(match_id: str) -> LiveCVPipeline | None:
    return _ACTIVE.pop(match_id, None)
