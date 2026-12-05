"""Stage 3: Ball detection with TrackNet and Kalman Filter — STREAMING MODE.

FIX-006: This stage now publishes to Redis IMMEDIATELY after processing each frame,
enabling real-time tracking data flow to frontend via WebSocket/SSE.

Key changes from batch mode:
  1. Connect to Redis at stage START (not end)
  2. Publish after EACH frame (not batch at end)
  3. Include frame_number, timestamp for synchronization
  4. Rate limit to target FPS (prevent overwhelming Redis)
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger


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
        self.confidence_threshold = float(config.get("ball_confidence", 0.50))
        self.target_fps = int(config.get("target_fps", 30))

    async def run(self) -> dict[str, Any]:
        from app.core.redis_client import redis_manager
        
        # FIX-006: Connect to Redis at START for streaming
        await redis_manager.connect()
        
        frames_path = self.ingestion_data.get("frames_path")
        if not frames_path:
            return {"trajectories": [], "total_detections": 0}

        # BUG-1 FIX: Capture the running event loop HERE (in async context)
        # BEFORE dispatching to the thread-pool. Inside a ThreadPoolExecutor
        # there is no running event loop, so asyncio.create_task() would raise
        # RuntimeError — silently swallowing every Redis publish.
        event_loop = asyncio.get_running_loop()

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None, 
            self._process_frames_streaming,  # ← Use streaming version
            frames_path,
            event_loop,   # ← pass loop so sync fn can schedule coroutines
        )
        
        logger.info(
            f"Ball tracking complete: match={self.match_id}, "
            f"detections={result['total_detections']}"
        )
        
        # Persist to DB in background (don't block pipeline)
        asyncio.create_task(self._save_trajectories(result["trajectories"]))
        
        return result

    def _process_frames_streaming(self, frames_path: str, event_loop=None) -> dict[str, Any]:
        """Process frames with immediate Redis publishing for real-time streaming.
        
        BUG-1 FIX: event_loop is captured in the async run() method above and
        passed here so we can safely schedule coroutines from this sync thread
        using asyncio.run_coroutine_threadsafe() instead of asyncio.create_task().
        """
        from app.cv.models.model_manager import get_inference_device, model_manager
        from app.cv.utils.kalman_filter import BallKalmanFilter
        from app.core.config import get_settings
        from app.core.redis_client import redis_manager
        import cv2
        import torch

        # Load model
        model = model_manager.get_model("tracknet_ball_detector")
        if model is None:
            logger.warning(f"tracknet_ball_detector model is None for match={self.match_id}")
        
        tracknet_info = model_manager.get_model_info("tracknet_ball_detector")
        seq_len = tracknet_info.get("seq_len", 8)
        bg_mode = tracknet_info.get("bg_mode", "concat")

        kalman = BallKalmanFilter()
        trajectories: list[dict] = []
        frame_files = sorted(Path(frames_path).glob("*.jpg"))
        fps = float(self.ingestion_data.get("fps", 30))
        homography = self.court_data.get("homography_matrix")
        H = np.array(homography) if homography else None

        HEIGHT, WIDTH = 288, 512
        settings = get_settings()
        device = get_inference_device()

        # Build background median
        median_rgb: np.ndarray | None = None
        if bg_mode in ("concat", "subtract") and len(frame_files) > 0:
            step = max(1, len(frame_files) // 400)
            median_samples = []
            for fp in frame_files[::step][:400]:
                img = cv2.imread(str(fp))
                if img is not None:
                    rgb = cv2.cvtColor(cv2.resize(img, (WIDTH, HEIGHT)), cv2.COLOR_BGR2RGB)
                    median_samples.append(rgb)
            if median_samples:
                stack = np.stack(median_samples, axis=0).astype(np.float32) / 255.0
                median_np = np.median(stack, axis=0)
                median_rgb = np.moveaxis(median_np, -1, 0)
                logger.info(f"stage3 TrackNet: bg median built from {len(median_samples)} frames")

        frame_buffer: list[np.ndarray] = []
        prev_world_pos: np.ndarray | None = None

        # FIX-D: Rate limiting now controls only the PUBLISH step, NOT buffer accumulation.
        # Previous code put the rate-limit check at the top of the loop with `continue`,
        # which skipped frame_buffer.append() too — so the seq_len=8 buffer never
        # filled and TrackNet never ran at all on busy pipelines.
        frame_interval = 1.0 / self.target_fps
        last_publish_time = 0.0

        for idx, frame_path in enumerate(frame_files):
            img = cv2.imread(str(frame_path))
            if img is None:
                continue

            orig_h, orig_w = img.shape[:2]
            rgb_resized = cv2.cvtColor(cv2.resize(img, (WIDTH, HEIGHT)), cv2.COLOR_BGR2RGB)
            frame_chw = np.moveaxis(rgb_resized.astype(np.float32) / 255.0, -1, 0)

            # Always accumulate buffer — rate limit only gating the publish step below.
            frame_buffer.append(frame_chw)
            if len(frame_buffer) > seq_len:
                frame_buffer.pop(0)

            timestamp_ms = (idx / fps) * 1000
            detection = {"x": 0.0, "y": 0.0, "z": 0.0, "confidence": 0.0, "visible": False}

            if model is not None and len(frame_buffer) == seq_len:
                if bg_mode == "concat":
                    if median_rgb is None:
                        # Warm-up: emit Kalman prediction so dot doesn't vanish during bg build
                        if kalman._initialized:
                            predicted = kalman.predict()
                            detection = {
                                "x": float(predicted[0]), "y": float(predicted[1]),
                                "z": 0.0, "confidence": 0.0, "visible": False,
                            }
                    else:
                        channels = np.concatenate([median_rgb] + frame_buffer, axis=0)
                elif bg_mode == "subtract":
                    if median_rgb is None:
                        if kalman._initialized:
                            predicted = kalman.predict()
                            detection = {
                                "x": float(predicted[0]), "y": float(predicted[1]),
                                "z": 0.0, "confidence": 0.0, "visible": False,
                            }
                    else:
                        diffs = [np.abs(f - median_rgb).mean(axis=0, keepdims=True) for f in frame_buffer]
                        channels = np.concatenate(diffs, axis=0)
                else:
                    channels = np.concatenate(frame_buffer, axis=0)

                if median_rgb is not None:
                    x_tensor = torch.from_numpy(channels).unsqueeze(0).float().to(device)

                    with torch.no_grad():
                        y_pred = model(x_tensor)

                    heatmap = y_pred[0, -1].cpu().numpy()
                    max_val = float(heatmap.max())

                    if max_val > self.confidence_threshold:
                        cy, cx = np.unravel_index(heatmap.argmax(), heatmap.shape)
                        cx_orig = float(cx * (orig_w / WIDTH))
                        cy_orig = float(cy * (orig_h / HEIGHT))
                        kalman.update(np.array([[cx_orig], [cy_orig]]))
                        detection = {
                            "x": cx_orig,
                            "y": cy_orig,
                            "z": 0.0,
                            "confidence": max_val,
                            "visible": True
                        }
                    else:
                        if kalman._initialized:
                            predicted = kalman.predict()
                            detection = {
                                "x": float(predicted[0]),
                                "y": float(predicted[1]),
                                "z": 0.0,
                                "confidence": 0.0,
                                "visible": False,
                            }
            elif model is not None and kalman._initialized:
                # Buffer not yet full — emit Kalman prediction to keep dot visible
                predicted = kalman.predict()
                detection = {
                    "x": float(predicted[0]), "y": float(predicted[1]),
                    "z": 0.0, "confidence": 0.0, "visible": False,
                }

            # Apply homography and convert to percentage
            speed_kmh = 0.0
            if H is not None and detection["visible"]:
                pt = np.array([[[detection["x"], detection["y"]]]], dtype=np.float32)
                world_pt = cv2.perspectiveTransform(pt, H)[0][0]
                
                # Store world coordinates in meters
                detection["world_x"] = float(world_pt[0])
                detection["world_y"] = float(world_pt[1])
                
                # Convert to percentage for frontend (0-100 range)
                detection["x"] = float(world_pt[0] / 10.0 * 100)
                detection["y"] = float(world_pt[1] / 20.0 * 100)
                
                # FIX-010: Calculate real-world speed in km/h
                if prev_world_pos is not None:
                    dist_m = float(np.linalg.norm(world_pt - prev_world_pos))
                    speed_ms = dist_m * fps
                    speed_kmh = min(speed_ms * 3.6, 250.0)  # Cap at 250 km/h
                    detection["speed_kmh"] = speed_kmh
                
                prev_world_pos = world_pt

            detection["speed"] = kalman.get_speed(fps)
            if speed_kmh > 0:
                detection["speed"] = speed_kmh  # Use real-world speed

            trajectory_entry = {
                "frame_number": idx,
                "timestamp_ms": timestamp_ms,
                **detection,
                "acceleration": 0.0,
            }
            trajectories.append(trajectory_entry)

            # FIX-D: Rate-limit gate is HERE (before publish), NOT at the top of
            # the loop. Buffer accumulation runs every frame so TrackNet always
            # has a full seq_len=8 context window. Only the Redis publish is throttled.
            now_mono = time.monotonic()
            should_publish = (now_mono - last_publish_time >= frame_interval)
            if not should_publish:
                # Still append to trajectories for post-processing continuity
                trajectory_entry = {
                    "frame_number": idx,
                    "timestamp_ms": timestamp_ms,
                    **detection,
                    "acceleration": 0.0,
                }
                trajectories.append(trajectory_entry)
                continue
            last_publish_time = now_mono

            frame_payload = {
                "type": "frame",
                "match_id": self.match_id,
                "frame_number": idx,
                "timestamp": int(timestamp_ms),
                "ball": {
                    "x": detection["x"],
                    "y": detection["y"],
                    "z": detection.get("z", 0.0),
                    "speed": detection.get("speed", 0.0),
                    "visible": detection["visible"],
                    "confidence": detection["confidence"],
                },
                "players": [],  # Will be filled by stage 4
                "events": [],
            }

            if event_loop is not None:
                asyncio.run_coroutine_threadsafe(
                    redis_manager.publish(
                        f"live_tracking:{self.match_id}",
                        frame_payload,
                    ),
                    event_loop,
                )

        # Apply InpaintNet for gap filling (post-processing)
        import pandas as pd
        df = pd.DataFrame(trajectories)
        if not df.empty:
            df.loc[df['visible'] == False, ['x', 'y']] = np.nan

            inpaint_model = model_manager.get_model("inpaintnet")
            if inpaint_model is not None:
                try:
                    import torch
                    res_str = self.ingestion_data.get("resolution", "1920x1080")
                    try:
                        frame_w, frame_h = [int(v) for v in res_str.split("x")]
                    except (ValueError, AttributeError):
                        frame_w, frame_h = 1920, 1080

                    xy_vals = df[['x', 'y']].fillna(0).values.astype(np.float32)
                    if H is not None:
                        xy_norm = xy_vals / np.array([[10.0, 20.0]], dtype=np.float32)
                    else:
                        xy_norm = xy_vals / np.array([[frame_w, frame_h]], dtype=np.float32)

                    vis_vals = (~df['x'].isna()).astype(float).values
                    xy_tensor = torch.tensor(xy_norm, dtype=torch.float32).unsqueeze(0)
                    mask_tensor = torch.tensor(vis_vals[:, None], dtype=torch.float32).unsqueeze(0)

                    with torch.no_grad():
                        imputed = inpaint_model(xy_tensor, mask_tensor)

                    imputed_np = imputed[0].cpu().numpy()
                    if H is not None:
                        scale = np.array([10.0, 20.0], dtype=np.float32)
                    else:
                        scale = np.array([frame_w, frame_h], dtype=np.float32)

                    for i, row in df.iterrows():
                        if pd.isna(row['x']):
                            df.at[i, 'x'] = float(imputed_np[i, 0] * scale[0])
                            df.at[i, 'y'] = float(imputed_np[i, 1] * scale[1])
                    logger.info("InpaintNet ball trajectory imputation applied")
                except Exception as e:
                    logger.warning(f"InpaintNet imputation failed: {e}")
                    df['x'] = df['x'].interpolate(method='linear', limit=5)
                    df['y'] = df['y'].interpolate(method='linear', limit=5)
            else:
                df['x'] = df['x'].interpolate(method='linear', limit=5)
                df['y'] = df['y'].interpolate(method='linear', limit=5)

            df['x'] = df['x'].ffill().bfill()
            df['y'] = df['y'].ffill().bfill()
            trajectories = df.to_dict('records')

        return {"trajectories": trajectories, "total_detections": sum(1 for t in trajectories if t.get("visible", False))}

    def _process_frames(self, frames_path: str) -> dict[str, Any]:
        """Legacy batch processing method (kept for backward compatibility)."""
        return self._process_frames_streaming(frames_path)

    async def _save_trajectories(self, trajectories: list[dict]) -> None:
        from app.core.database import db_client
        from app.core.redis_client import redis_manager
        from datetime import datetime, timezone
        UTC = timezone.utc
        db = db_client.client

        await redis_manager.connect()

        batch = [
            {
                "matchId": self.match_id,
                "frameNumber": t["frame_number"],
                "timestamp": datetime.fromtimestamp(t["timestamp_ms"] / 1000, UTC),
                "x": t["x"],
                "y": t["y"],
                "z": t.get("z", 0.0),
                "speed": t.get("speed"),
                "acceleration": t.get("acceleration"),
                "isVisible": t["visible"],
                "confidence": t["confidence"],
            }
            for t in trajectories
        ]

        # Save to database in batches
        for i in range(0, len(batch), 500):
            await db.balltrajectory.create_many(data=batch[i:i+500], skip_duplicates=True)
