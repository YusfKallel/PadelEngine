"""Stage 4: Player detection with YOLOv8 + ByteTracker — STREAMING MODE.

FIX-006: This stage now publishes to Redis IMMEDIATELY after processing each frame.
FIX-008: Player coordinates normalized to percentage (0-100) for frontend.

Key changes:
  1. Connect to Redis at stage START
  2. Publish after EACH frame (not batch at end)
  3. Normalize coordinates to percentage (0-100)
  4. Fuse with ball data for synchronized streaming
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger


class PlayerTrackingStage:
    def __init__(
        self,
        match_id: str,
        ingestion_data: dict[str, Any],
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.ingestion_data = ingestion_data
        self.config = config
        self.target_fps = int(config.get("target_fps", 30))

    async def run(self) -> dict[str, Any]:
        from app.core.redis_client import redis_manager
        
        # FIX-006: Connect to Redis at START for streaming
        await redis_manager.connect()
        
        frames_path = self.ingestion_data.get("frames_path")
        if not frames_path:
            return {"players": {}, "total_frames": 0}

        # BUG-1 FIX: Capture running event loop before entering executor thread.
        # asyncio.create_task() inside run_in_executor raises RuntimeError because
        # there is no event loop running in the worker thread.
        event_loop = asyncio.get_running_loop()

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            self._process_frames_streaming,
            frames_path,
            event_loop,   # ← pass loop so sync fn can schedule coroutines
        )
        
        logger.info(
            f"Player tracking complete: match={self.match_id}, "
            f"unique_tracks={len(result['players'])}"
        )
        
        # Persist to DB in background
        asyncio.create_task(self._save_tracking(result["tracking_data"]))
        
        return result

    def _process_frames_streaming(self, frames_path: str, event_loop=None) -> dict[str, Any]:
        """Process frames with immediate Redis publishing for real-time streaming.
        
        BUG-1 FIX: event_loop is captured in the async run() method above and
        passed here so we can safely schedule coroutines from this sync thread
        using asyncio.run_coroutine_threadsafe() instead of asyncio.create_task().
        Publishes to 'live_players' channel (not 'live_tracking') so the SSE
        merge correctly identifies these as player-only messages.
        """
        import cv2
        from app.cv.models.model_manager import model_manager
        from app.core.redis_client import redis_manager

        model = model_manager.get_model("person_detector")
        frame_files = sorted(Path(frames_path).glob("*.jpg"))
        fps = float(self.ingestion_data.get("fps", 30))
        tracking_data: list[dict] = []
        players: dict[int, dict] = {}

        # Try to use ByteTracker for stable tracking
        try:
            import supervision as sv
            byte_tracker = sv.ByteTracker(
                track_activation_threshold=0.25,
                lost_track_buffer=30,
                minimum_matching_threshold=0.8,
                frame_rate=int(fps),
            )
            use_bytetrack = True
        except (ImportError, AttributeError):
            logger.warning("supervision.ByteTracker unavailable — using nearest-neighbour fallback")
            use_bytetrack = False
            track_id_counter = 0
            active_tracks: dict[int, list[float]] = {}

        # FIX-D equivalent: Rate limiting gates only the PUBLISH step.
        # Buffer/tracking runs every frame so ByteTracker gets full temporal context.
        frame_interval = 1.0 / self.target_fps
        last_publish_time = 0.0

        # For computing per-frame speed in sequential path
        prev_positions: dict[int, tuple[float, float]] = {}   # tid → (px, py)
        prev_time: dict[int, float] = {}                       # tid → monotonic time

        for idx, frame_path in enumerate(frame_files):
            img = cv2.imread(str(frame_path))
            if img is None:
                continue

            timestamp_ms = (idx / fps) * 1000
            frame_people: list[dict] = []

            if model is not None:
                results = model.predict(img, classes=[0], verbose=False)

                if use_bytetrack:
                    import supervision as sv
                    detections = sv.Detections.from_ultralytics(results[0])
                    detections = detections[detections.class_id == 0]
                    if len(detections) > 4:
                        top4_idx = np.argsort(detections.confidence)[::-1][:4]
                        detections = detections[top4_idx]
                    tracked = byte_tracker.update_with_detections(detections)

                    for xyxy, track_id, conf in zip(
                        tracked.xyxy, tracked.tracker_id, tracked.confidence
                    ):
                        x1, y1, x2, y2 = xyxy
                        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                        tid = int(track_id)
                        team = 1 if cy < (img.shape[0] / 2) else 2
                        if tid not in players:
                            players[tid] = {"first_seen": idx, "frames": 0}
                        players[tid]["frames"] = players[tid].get("frames", 0) + 1

                        # FIX-008: Normalize to percentage (0-100)
                        px_pct = float(cx / img.shape[1] * 100)
                        py_pct = float(cy / img.shape[0] * 100)

                        # FIX-D1: Use frame timestamp (from ingestion) instead of
                        # time.monotonic(). Wall-clock dt jitter from OS scheduling
                        # and inference latency spiked speed to 50+ km/h on frames
                        # that were only 0.2s of actual motion apart.
                        frame_t = timestamp_ms / 1000.0
                        speed_kmh = 0.0
                        distance_m = players[tid].get("total_distance_m", 0.0)
                        if tid in prev_positions and tid in prev_time:
                            dt = max(1e-3, frame_t - prev_time[tid])
                            # NOTE: image-% to metres is an approximation that
                            # assumes the court fills the frame; batch stage4
                            # (non-streaming) applies homography for accurate
                            # metres post-match.
                            dx_m = (px_pct - prev_positions[tid][0]) / 100.0 * 10.0
                            dy_m = (py_pct - prev_positions[tid][1]) / 100.0 * 20.0
                            dm = (dx_m**2 + dy_m**2) ** 0.5
                            if dm / dt < 15.0:  # sanity: padel max ~12 m/s
                                speed_kmh = round((dm / dt) * 3.6, 1)
                                distance_m += dm
                        prev_positions[tid] = (px_pct, py_pct)
                        prev_time[tid] = frame_t
                        players[tid]["total_distance_m"] = distance_m

                        frame_people.append({
                            "tracking_id": tid,
                            "x": px_pct,
                            "y": py_pct,
                            # FIX-B: pos_3d required by frontend updateAnalytics
                            "pos_3d": [px_pct, py_pct],
                            "bbox": [
                                float(x1 / img.shape[1] * 100),
                                float(y1 / img.shape[0] * 100),
                                float(x2 / img.shape[1] * 100),
                                float(y2 / img.shape[0] * 100),
                            ],
                            "team": team,
                            "confidence": float(conf),
                            "speed_kmh": speed_kmh,
                            "distance_m": round(distance_m, 2),
                        })
                else:
                    # Fallback: nearest-neighbour
                    valid_boxes = []
                    img_cy, img_cx = img.shape[0] / 2, img.shape[1] / 2
                    for box in (results[0].boxes if results else []):
                        x1, y1, x2, y2 = box.xyxy[0].tolist()
                        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                        dist = ((cx - img_cx)**2 + (cy - img_cy)**2)**0.5
                        valid_boxes.append((dist, box))
                    valid_boxes.sort(key=lambda x: x[0])
                    for _, box in valid_boxes[:4]:
                        x1, y1, x2, y2 = box.xyxy[0].tolist()
                        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                        matched_id = self._match_track(cx, cy, active_tracks)
                        if matched_id is None:
                            track_id_counter += 1
                            matched_id = track_id_counter
                            players[matched_id] = {"first_seen": idx, "frames": 0}
                        active_tracks[matched_id] = [cx, cy]
                        players[matched_id]["frames"] = players[matched_id].get("frames", 0) + 1
                        team = 1 if cy < (img.shape[0] / 2) else 2

                        # FIX-D1 (nearest-neighbour branch): same frame-time fix.
                        px_pct = float(cx / img.shape[1] * 100)
                        py_pct = float(cy / img.shape[0] * 100)
                        frame_t = timestamp_ms / 1000.0
                        speed_kmh = 0.0
                        distance_m = players[matched_id].get("total_distance_m", 0.0)
                        if matched_id in prev_positions and matched_id in prev_time:
                            dt = max(1e-3, frame_t - prev_time[matched_id])
                            dx_m = (px_pct - prev_positions[matched_id][0]) / 100.0 * 10.0
                            dy_m = (py_pct - prev_positions[matched_id][1]) / 100.0 * 20.0
                            dm = (dx_m**2 + dy_m**2) ** 0.5
                            if dm / dt < 15.0:
                                speed_kmh = round((dm / dt) * 3.6, 1)
                                distance_m += dm
                        prev_positions[matched_id] = (px_pct, py_pct)
                        prev_time[matched_id] = frame_t
                        players[matched_id]["total_distance_m"] = distance_m

                        frame_people.append({
                            "tracking_id": matched_id,
                            "x": px_pct,
                            "y": py_pct,
                            "pos_3d": [px_pct, py_pct],
                            "bbox": [
                                float(x1 / img.shape[1] * 100),
                                float(y1 / img.shape[0] * 100),
                                float(x2 / img.shape[1] * 100),
                                float(y2 / img.shape[0] * 100),
                            ],
                            "team": team,
                            "confidence": float(box.conf[0]),
                            "speed_kmh": speed_kmh,
                            "distance_m": round(distance_m, 2),
                        })

            tracking_data.append({
                "frame_number": idx,
                "timestamp_ms": timestamp_ms,
                "players": frame_people,
            })

            # FIX-D: Rate-limit gate — only throttle Redis publish, not tracking above.
            now_pub = time.monotonic()
            if now_pub - last_publish_time < frame_interval:
                continue
            last_publish_time = now_pub

            # Publish to live_players channel for SSE merge
            frame_payload = {
                "type": "frame",
                "match_id": self.match_id,
                "frame_number": idx,
                "timestamp": int(timestamp_ms),
                "ball": {},  # ball data comes from stage 3 live_tracking channel
                "players": frame_people,
                "events": [],
            }

            if event_loop is not None:
                asyncio.run_coroutine_threadsafe(
                    redis_manager.publish(
                        f"live_players:{self.match_id}",   # ← correct channel
                        frame_payload,
                    ),
                    event_loop,
                )

        return {"players": players, "tracking_data": tracking_data, "total_frames": len(frame_files)}

    def _match_track(
        self, cx: float, cy: float, active_tracks: dict[int, list[float]], max_dist: float = 80.0
    ) -> int | None:
        """Nearest-neighbour matching for simple track association."""
        best_id, best_dist = None, max_dist
        for tid, (tx, ty) in active_tracks.items():
            d = ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5
            if d < best_dist:
                best_dist = d
                best_id = tid
        return best_id

    async def _save_tracking(self, tracking_data: list[dict]) -> None:
        from app.core.database import db_client
        from datetime import datetime, timezone
        UTC = timezone.utc
        db = db_client.client

        rows = []
        for frame in tracking_data:
            for p in frame["players"]:
                rows.append({
                    "matchId": self.match_id,
                    "trackingId": p["tracking_id"],
                    "frameNumber": frame["frame_number"],
                    "timestamp": datetime.fromtimestamp(frame["timestamp_ms"] / 1000, UTC),
                    "x": p["x"],
                    "y": p["y"],
                    "boundingBox": {"x1": p["bbox"][0], "y1": p["bbox"][1], "x2": p["bbox"][2], "y2": p["bbox"][3]},
                    "teamNumber": p["team"],
                })

        for i in range(0, len(rows), 500):
            await db.playertracking.create_many(data=rows[i:i+500], skip_duplicates=True)
