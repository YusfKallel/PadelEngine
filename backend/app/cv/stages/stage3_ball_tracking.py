"""Stage 3: Ball tracking — TrackNet with sliding-window ensemble.

Fixes applied:
  - Publishes to BOTH live_tracking AND live_players so SSE merge never deadlocks
  - Correct pixel→percentage conversion even when no homography
  - Processes ALL frames (no chunk stride bug)
  - Streams results immediately frame-by-frame
  - Memory-efficient: loads WINDOW_KEEP frames at a time, evicts old ones
"""
from __future__ import annotations

import asyncio
import math
import os
import time
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger

HEIGHT, WIDTH = 288, 512
BATCH_SIZE    = 4      # TrackNet windows per GPU call
WINDOW_KEEP   = 32     # frames held in RAM at once (seq_len=8 needs at least 8)
POLL_INTERVAL = 0.3    # seconds between polls when waiting for new frames
IDLE_TIMEOUT  = 20.0   # seconds with no new frames → ingestion done


class BallTrackingStage:
    def __init__(
        self,
        match_id: str,
        ingestion_data: dict[str, Any],
        court_data: dict[str, Any],
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.ingestion_data = ingestion_data
        self.court_data = court_data
        self.config = config
        from app.core.config import get_settings as _gs
        self.confidence_threshold = float(
            config.get("ball_confidence", _gs().BALL_DETECTION_CONFIDENCE)
        )

    async def run(self) -> dict[str, Any]:
        from app.core.redis_client import redis_manager
        await redis_manager.connect()

        frames_path = self.ingestion_data.get("frames_path")
        if not frames_path:
            return {"trajectories": [], "total_detections": 0}

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, self._run, frames_path, loop)
        logger.info(
            f"Ball tracking complete: match={self.match_id}, "
            f"detections={result['total_detections']}"
        )
        asyncio.create_task(self._save_trajectories(result["trajectories"]))
        return result

    # ── helpers ───────────────────────────────────────────────────────────────

    @staticmethod
    def _ensemble_weight(seq_len: int) -> np.ndarray:
        """Later positions in the window get higher weight (from padel_analytics repo)."""
        w = np.ones(seq_len, dtype=np.float32)
        for i in range(math.ceil(seq_len / 2)):
            w[i] = i + 1
            w[seq_len - i - 1] = i + 1
        return w / w.sum()

    @staticmethod
    def _predict_location(heatmap_uint8: np.ndarray):
        """Return (cx, cy) of largest contour — sub-pixel accuracy."""
        import cv2 as _cv2
        cnts, _ = _cv2.findContours(
            heatmap_uint8, _cv2.RETR_EXTERNAL, _cv2.CHAIN_APPROX_SIMPLE
        )
        if not cnts:
            return 0, 0
        rects = [_cv2.boundingRect(c) for c in cnts]
        bx, by, bw, bh = max(rects, key=lambda r: r[2] * r[3])
        return bx + bw / 2.0, by + bh / 2.0

    # ── main ──────────────────────────────────────────────────────────────────

    def _run(self, frames_path: str, loop=None) -> dict[str, Any]:
        import asyncio as _asyncio
        import cv2
        import torch
        from app.cv.models.model_manager import get_inference_device, model_manager
        from app.cv.utils.kalman_filter import BallKalmanFilter
        from app.core.redis_client import redis_manager

        def _publish(channel: str, payload: dict) -> None:
            if loop is None:
                return
            try:
                _asyncio.run_coroutine_threadsafe(
                    redis_manager.publish(channel, payload), loop
                ).result(timeout=1.0)
            except Exception as exc:
                logger.debug(f"_publish {channel}: {exc}")

        model = model_manager.get_model("tracknet_ball_detector")
        if model is None:
            logger.warning("tracknet_ball_detector not loaded — skipping ball tracking")
            return {"trajectories": [], "total_detections": 0}

        info    = model_manager.get_model_info("tracknet_ball_detector")
        seq_len = info.get("seq_len", 8)
        bg_mode = info.get("bg_mode", "concat")
        device  = get_inference_device()
        weight  = self._ensemble_weight(seq_len)

        # Use the fps that ingestion actually extracted at (e.g. 8fps)
        fps = float(self.ingestion_data.get("fps", 8.0))
        orig_w = int(self.ingestion_data.get("width", 1280))
        orig_h = int(self.ingestion_data.get("height", 720))

        H = np.array(self.court_data["homography_matrix"], dtype=np.float32) \
            if self.court_data.get("homography_matrix") else None

        frames_dir   = Path(frames_path)
        expected     = int(self.ingestion_data.get("total_frames", 0))
        all_trajs: dict[int, dict] = {}
        kalman = BallKalmanFilter()
        prev_world_pos: np.ndarray | None = None

        # ── discover all frame files (wait for ingestion if streaming) ────────
        processed_up_to = -1
        last_new_at     = time.monotonic()
        median_chw: np.ndarray | None = None
        median_built = False

        logger.info(f"stage3: starting, frames_dir={frames_dir}, expected={expected}")

        while True:
            # Collect all unprocessed frame files
            all_files: list[tuple[int, Path]] = []
            for fp in sorted(frames_dir.glob("*.jpg")):
                try:
                    idx = int(fp.stem.split("_")[-1])
                    if idx > processed_up_to:
                        all_files.append((idx, fp))
                except ValueError:
                    continue
            all_files.sort(key=lambda x: x[0])

            if all_files:
                last_new_at = time.monotonic()

            # Build background median once we have enough frames
            if not median_built and bg_mode in ("concat", "subtract"):
                all_so_far = sorted(frames_dir.glob("*.jpg"))
                if len(all_so_far) >= max(seq_len, 10):
                    step    = max(1, len(all_so_far) // 20)
                    samples = []
                    for fp in all_so_far[::step][:20]:
                        img = cv2.imread(str(fp))
                        if img is not None:
                            rgb = cv2.cvtColor(cv2.resize(img, (WIDTH, HEIGHT)), cv2.COLOR_BGR2RGB)
                            samples.append(np.moveaxis(rgb.astype(np.float32) / 255.0, -1, 0))
                    if samples:
                        median_chw = np.median(np.stack(samples, axis=0), axis=0).astype(np.float32)
                        median_built = True
                        logger.info(f"stage3: bg median built from {len(samples)} frames")
            elif not median_built and bg_mode not in ("concat", "subtract"):
                median_built = True  # no median needed

            # Process new frames in sliding windows
            if median_built and len(all_files) >= seq_len:
                # Load frames into memory (WINDOW_KEEP at a time)
                to_process = all_files[:WINDOW_KEEP]
                loaded: dict[int, np.ndarray] = {}
                for idx, fp in to_process:
                    img = cv2.imread(str(fp))
                    if img is None:
                        continue
                    rgb = cv2.cvtColor(cv2.resize(img, (WIDTH, HEIGHT)), cv2.COLOR_BGR2RGB)
                    loaded[idx] = np.moveaxis(rgb.astype(np.float32) / 255.0, -1, 0)

                available = sorted(loaded.keys())
                if len(available) >= seq_len:
                    # Temporal ensemble over all windows in this chunk
                    acc: dict[int, list] = {}
                    batch_inputs: list[np.ndarray] = []
                    batch_starts: list[int]        = []

                    def _flush():
                        if not batch_inputs:
                            return
                        x = torch.from_numpy(np.stack(batch_inputs, axis=0)).float().to(device)
                        with torch.no_grad():
                            y = model(x).cpu().numpy()  # (B, seq_len, H, W)
                        for b_i, win_start in enumerate(batch_starts):
                            wi = available.index(win_start)
                            for pos in range(seq_len):
                                if wi + pos >= len(available):
                                    continue
                                fidx = available[wi + pos]
                                w    = float(weight[pos])
                                hm   = y[b_i, pos]
                                if fidx not in acc:
                                    acc[fidx] = [hm * w, w]
                                else:
                                    acc[fidx][0] += hm * w
                                    acc[fidx][1] += w
                        batch_inputs.clear()
                        batch_starts.clear()

                    for i in range(len(available) - seq_len + 1):
                        win_idxs = available[i: i + seq_len]
                        if any(idx not in loaded for idx in win_idxs):
                            continue
                        window_frames = [loaded[idx] for idx in win_idxs]

                        if bg_mode == "concat":
                            if median_chw is None:
                                continue
                            channels = np.concatenate([median_chw] + window_frames, axis=0)
                        elif bg_mode == "subtract":
                            if median_chw is None:
                                continue
                            diffs = [np.abs(f - median_chw).mean(axis=0, keepdims=True) for f in window_frames]
                            channels = np.concatenate(diffs, axis=0)
                        else:
                            channels = np.concatenate(window_frames, axis=0)

                        batch_inputs.append(channels)
                        batch_starts.append(available[i])
                        if len(batch_inputs) == BATCH_SIZE:
                            _flush()
                    _flush()

                    # Extract detections and publish immediately
                    for fidx in sorted(acc.keys()):
                        if fidx in all_trajs:
                            continue
                        heatmap      = acc[fidx][0] / acc[fidx][1]
                        max_val      = float(heatmap.max())
                        timestamp_ms = (fidx / fps) * 1000
                        detection    = {"x": 0.0, "y": 0.0, "z": 0.0, "confidence": 0.0, "visible": False}

                        if max_val > self.confidence_threshold:
                            thresh_u8 = ((heatmap > self.confidence_threshold) * 255).astype(np.uint8)
                            cx_m, cy_m = self._predict_location(thresh_u8)
                            if cx_m == 0 and cy_m == 0:
                                cy_m, cx_m = np.unravel_index(heatmap.argmax(), heatmap.shape)
                            # Scale from heatmap coords to original frame coords
                            cx_orig = float(cx_m * (orig_w / WIDTH))
                            cy_orig = float(cy_m * (orig_h / HEIGHT))
                            kalman.update(np.array([[cx_orig], [cy_orig]]))
                            detection = {"x": cx_orig, "y": cy_orig, "z": 0.0,
                                         "confidence": max_val, "visible": True}
                        elif kalman._initialized:
                            predicted = kalman.predict()
                            detection = {"x": float(predicted[0]), "y": float(predicted[1]),
                                         "z": 0.0, "confidence": 0.0, "visible": False}

                        # x,y = IMAGE pixel percentage (for canvas overlay)
                        # world_x/world_y = metres via H (for speed/analytics only)
                        speed_kmh = 0.0
                        # FIX-C1: Validate H shape before calling perspectiveTransform.
                        # A malformed H (wrong rank / wrong shape) would otherwise
                        # crash the whole stage.
                        if (H is not None and getattr(H, "shape", None) == (3, 3)
                                and detection["visible"]):
                            try:
                                pt = np.array([[[detection["x"], detection["y"]]]],
                                              dtype=np.float32)
                                world_pt = cv2.perspectiveTransform(pt, H)[0][0]
                            except Exception as _exc:  # noqa: BLE001
                                logger.debug(f"stage3: perspectiveTransform failed: {_exc}")
                                world_pt = None

                            # Reject off-court detections (false positives)
                            # Padel court is 10m wide x 20m long with 2m margin
                            if (world_pt is not None
                                    and -2.0 <= world_pt[0] <= 12.0
                                    and -2.0 <= world_pt[1] <= 22.0):
                                detection["world_x"] = float(world_pt[0])
                                detection["world_y"] = float(world_pt[1])

                                if prev_world_pos is not None:
                                    dist_m = float(np.linalg.norm(world_pt - prev_world_pos))
                                    # Reject physically impossible jumps (>8m in one frame)
                                    if dist_m <= 8.0:
                                        # FIX-C2: Padel ball peak ~220 km/h. The old 180
                                        # cap clipped legitimate smashes.
                                        speed_kmh = min(dist_m * fps * 3.6, 220.0)
                                        detection["speed_kmh"] = speed_kmh
                                        detection["speed"] = speed_kmh
                                prev_world_pos = world_pt
                            else:
                                # Off-court or transform failed: not visible
                                detection["visible"] = False
                                detection["confidence"] = 0.0

                        # ALWAYS keep x,y as image-space percentage (no H applied)
                        detection["x"] = float(np.clip(detection["x"] / orig_w * 100, 0.0, 100.0))
                        detection["y"] = float(np.clip(detection["y"] / orig_h * 100, 0.0, 100.0))

                        # FIX-C3: Removed incorrect image-% speed fallback. The
                        # court almost never fills the frame, so scaling a frame
                        # percentage by court metres produced wildly wrong km/h
                        # values (one source of the "ball speed 0 or garbage"
                        # bug). We now emit 0 km/h until a valid homography
                        # exists — once it does, every subsequent frame has
                        # real-world km/h.
                        if "speed" not in detection:
                            detection["speed"] = 0.0

                        entry = {"frame_number": fidx, "timestamp_ms": timestamp_ms,
                                 **detection, "acceleration": 0.0}
                        all_trajs[fidx] = entry

                        ball_data = {
                            "x": detection["x"], "y": detection["y"],
                            "z": detection.get("z", 0.0),
                            "speed": detection.get("speed", 0.0),
                            "visible": detection["visible"],
                            "confidence": detection["confidence"],
                        }
                        frame_payload = {
                            "type": "frame", "match_id": self.match_id,
                            "frame_number": fidx, "timestamp": int(timestamp_ms),
                            "ball": ball_data, "players": [], "events": [],
                        }
                        # FIX: Publish to BOTH channels so SSE merge never deadlocks.
                        # Stage 4 will overwrite players when it processes this frame.
                        _publish(f"live_tracking:{self.match_id}", frame_payload)
                        _publish(f"live_players:{self.match_id}", {
                            "type": "players", "match_id": self.match_id,
                            "frame_number": fidx, "timestamp": int(timestamp_ms),
                            "players": [],  # stage4 will overwrite with real players
                        })

                    if acc:
                        processed_up_to = max(acc.keys())
                        logger.debug(
                            f"stage3: processed up to frame {processed_up_to}, "
                            f"{sum(1 for t in all_trajs.values() if t['visible'])} total detections"
                        )

                    del loaded  # free memory immediately

            # Check completion
            total_processed = len(all_trajs)
            idle_s = time.monotonic() - last_new_at

            if expected > 0 and total_processed >= expected:
                logger.info(f"stage3: all {expected} frames processed")
                break
            if idle_s > IDLE_TIMEOUT and total_processed > 0:
                logger.info(f"stage3: no new frames for {idle_s:.1f}s — done ({total_processed} frames)")
                break
            if not all_files and total_processed == 0 and idle_s > IDLE_TIMEOUT:
                logger.warning(f"stage3: no frames found after {idle_s:.1f}s — aborting")
                break

            if not all_files or len(all_files) < seq_len:
                time.sleep(POLL_INTERVAL)

        trajectories = [all_trajs[k] for k in sorted(all_trajs.keys())]
        trajectories = self._linear_fill(trajectories)
        # FIX-C4: Median-filter the speed series (window=5) to remove per-frame
        # spikes caused by TrackNet heatmap noise — smashes still pass through
        # because a median over 5 frames preserves sustained speed changes.
        trajectories = self._smooth_speeds(trajectories, window=5)
        total_det    = sum(1 for t in trajectories if t.get("visible", False))
        logger.info(f"stage3: {len(trajectories)} frames, {total_det} detections ({total_det/max(len(trajectories),1)*100:.1f}%)")
        return {"trajectories": trajectories, "total_detections": total_det}

    @staticmethod
    def _smooth_speeds(trajectories: list[dict], window: int = 5) -> list[dict]:
        """Median-filter speed to remove noise spikes without attenuating real
        shots. Leaves x/y untouched (they are already Kalman-smoothed)."""
        if not trajectories or window < 2:
            return trajectories
        speeds = [float(t.get("speed", 0.0)) for t in trajectories]
        n = len(speeds)
        half = window // 2
        smoothed = list(speeds)
        for i in range(n):
            lo = max(0, i - half)
            hi = min(n, i + half + 1)
            w = sorted(speeds[lo:hi])
            smoothed[i] = w[len(w) // 2]
        for i, t in enumerate(trajectories):
            t["speed"] = smoothed[i]
            if "speed_kmh" in t:
                t["speed_kmh"] = smoothed[i]
        return trajectories

    @staticmethod
    def _linear_fill(trajectories: list[dict]) -> list[dict]:
        """Fill short gaps (≤6 frames) with linear interpolation."""
        if not trajectories:
            return trajectories
        xs  = [t["x"] for t in trajectories]
        ys  = [t["y"] for t in trajectories]
        vis = [t.get("visible", False) for t in trajectories]
        n   = len(trajectories)
        for i in range(n):
            if not vis[i]:
                prev_i = next((j for j in range(i - 1, -1, -1) if vis[j]), None)
                next_i = next((j for j in range(i + 1, n) if vis[j]), None)
                if prev_i is not None and next_i is not None and (next_i - prev_i) <= 6:
                    t      = (i - prev_i) / (next_i - prev_i)
                    xs[i]  = xs[prev_i] + t * (xs[next_i] - xs[prev_i])
                    ys[i]  = ys[prev_i] + t * (ys[next_i] - ys[prev_i])
        for i, t in enumerate(trajectories):
            t["x"] = xs[i]
            t["y"] = ys[i]
        return trajectories

    async def _save_trajectories(self, trajectories: list[dict]) -> None:
        from app.core.database import db_client
        from datetime import datetime, timezone
        UTC = timezone.utc
        db  = db_client.client
        batch = [
            {
                "matchId"     : self.match_id,
                "frameNumber" : t["frame_number"],
                "timestamp"   : datetime.fromtimestamp(t["timestamp_ms"] / 1000, UTC),
                "x": t["x"], "y": t["y"], "z": t.get("z", 0.0),
                "speed"       : t.get("speed"),
                "acceleration": t.get("acceleration"),
                "isVisible"   : t["visible"],
                "confidence"  : t["confidence"],
            }
            for t in trajectories if t.get("visible", False)
        ]
        for i in range(0, len(batch), 200):
            await db.balltrajectory.create_many(data=batch[i:i + 200], skip_duplicates=True)
