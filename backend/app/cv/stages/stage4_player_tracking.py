"""Stage 4: Player tracking — YOLOv8 + ByteTracker.

Fixes applied:
  - YOLO_IMGSZ=640 (was 416 — too small for padel courts, players were missed)
  - ByteTracker lost_track_buffer=60 at 8fps = 7.5s tolerance (was 30 = 3.75s)
  - track_activation_threshold=0.25 (was 0.3 — more sensitive to new tracks)
  - Publishes to BOTH live_players AND live_tracking so SSE merge never deadlocks
  - Streams results immediately frame-by-frame
  - Polls for new frames (works for both uploads and live streams)
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger

YOLO_BATCH    = 4
YOLO_IMGSZ    = 640    # FIX: was 416 — too small, players were missed
POLL_INTERVAL = 0.3
IDLE_TIMEOUT  = 20.0


class PlayerTrackingStage:
    def __init__(
        self,
        match_id: str,
        ingestion_data: dict[str, Any],
        config: dict[str, Any],
        court_data: dict[str, Any] | None = None,
    ) -> None:
        self.match_id       = match_id
        self.ingestion_data = ingestion_data
        self.config         = config
        self.court_data     = court_data or {}

    async def run(self) -> dict[str, Any]:
        from app.core.redis_client import redis_manager
        await redis_manager.connect()

        frames_path = self.ingestion_data.get("frames_path")
        if not frames_path:
            return {"players": {}, "total_frames": 0}

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, self._run, frames_path, loop)
        logger.info(
            f"Player tracking complete: match={self.match_id}, "
            f"unique_tracks={len(result['players'])}"
        )
        asyncio.create_task(self._save_tracking(result["tracking_data"]))
        return result

    def _run(self, frames_path: str, loop=None) -> dict[str, Any]:
        import asyncio as _asyncio
        import cv2
        from app.cv.models.model_manager import model_manager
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

        model      = model_manager.get_model("person_detector")
        frames_dir = Path(frames_path)
        fps        = float(self.ingestion_data.get("fps", 8.0))
        expected   = int(self.ingestion_data.get("total_frames", 0))
        H_mat      = np.array(self.court_data["homography_matrix"], dtype=np.float32) \
                     if self.court_data.get("homography_matrix") else None

        tracking_data: list[dict] = []
        players: dict[int, dict]  = {}
        processed_indices: set[int] = set()
        last_new_at = time.monotonic()

        # ByteTracker — tuned for padel at 8fps
        try:
            import supervision as sv
            byte_tracker = sv.ByteTrack(
                track_activation_threshold=0.25,   # FIX: was 0.3
                lost_track_buffer=60,               # FIX: was 30 — 7.5s at 8fps
                minimum_matching_threshold=0.8,
                frame_rate=int(fps),
            )
            use_bytetrack = True
            logger.info("stage4: ByteTracker enabled")
        except (ImportError, AttributeError) as e:
            logger.warning(f"supervision.ByteTrack unavailable ({e}) — nearest-neighbour fallback")
            use_bytetrack    = False
            track_id_counter = 0
            active_tracks: dict[int, list[float]] = {}

        logger.info(f"stage4: starting, frames_dir={frames_dir}, expected={expected}")

        while True:
            # Discover unprocessed frames
            new_files: list[tuple[int, Path]] = []
            for fp in sorted(frames_dir.glob("*.jpg")):
                try:
                    idx = int(fp.stem.split("_")[-1])
                    if idx not in processed_indices:
                        new_files.append((idx, fp))
                except ValueError:
                    continue
            new_files.sort(key=lambda x: x[0])

            if new_files:
                last_new_at = time.monotonic()

            # Process in YOLO_BATCH batches
            for batch_start in range(0, len(new_files), YOLO_BATCH):
                batch = new_files[batch_start: batch_start + YOLO_BATCH]
                batch_imgs: list[np.ndarray | None] = []
                batch_meta: list[tuple[int, int, int]] = []

                for idx, fp in batch:
                    img = cv2.imread(str(fp))
                    if img is None:
                        batch_imgs.append(None)
                        batch_meta.append((idx, 720, 1280))
                    else:
                        batch_imgs.append(img)
                        batch_meta.append((idx, img.shape[0], img.shape[1]))

                valid_imgs = [img for img in batch_imgs if img is not None]
                results    = []
                if model is not None and valid_imgs:
                    try:
                        results = model.predict(
                            valid_imgs, classes=[0], conf=0.25, iou=0.45,
                            imgsz=YOLO_IMGSZ, verbose=False,
                        )
                    except Exception as exc:
                        logger.warning(f"YOLO batch failed: {exc}")

                valid_idx = 0
                for img, (frame_idx, frame_h, frame_w) in zip(batch_imgs, batch_meta):
                    timestamp_ms  = (frame_idx / fps) * 1000
                    frame_people: list[dict] = []

                    if img is not None and valid_idx < len(results):
                        result = results[valid_idx]
                        valid_idx += 1

                        if use_bytetrack:
                            try:
                                import supervision as sv
                                detections = sv.Detections.from_ultralytics(result)
                                detections = detections[detections.class_id == 0]
                                # Keep top-4 by confidence (padel has exactly 4 players)
                                if len(detections) > 4:
                                    top4 = np.argsort(detections.confidence)[::-1][:4]
                                    detections = detections[top4]
                                tracked = byte_tracker.update_with_detections(detections)

                                for xyxy, track_id, conf in zip(
                                    tracked.xyxy, tracked.tracker_id, tracked.confidence
                                ):
                                    x1, y1, x2, y2 = xyxy
                                    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                                    tid  = int(track_id)
                                    team = 1 if cy < (frame_h / 2) else 2

                                    if H_mat is not None:
                                        wpt = cv2.perspectiveTransform(
                                            np.array([[[cx, cy]]], dtype=np.float32), H_mat
                                        )[0][0]
                                        pos_3d = [float(wpt[0]), float(wpt[1])]
                                    else:
                                        pos_3d = [float(cx / frame_w * 10), float(cy / frame_h * 20)]

                                    if tid not in players:
                                        players[tid] = {"first_seen": frame_idx, "frames": 0}
                                    players[tid]["frames"] = players[tid].get("frames", 0) + 1

                                    frame_people.append({
                                        "tracking_id": tid, "id": len(frame_people),
                                        "x": float(cx / frame_w * 100),
                                        "y": float(cy / frame_h * 100),
                                        "bbox": [
                                            float(x1 / frame_w * 100), float(y1 / frame_h * 100),
                                            float(x2 / frame_w * 100), float(y2 / frame_h * 100),
                                        ],
                                        "pos_3d": pos_3d, "team": team, "confidence": float(conf),
                                    })
                            except Exception as exc:
                                logger.warning(f"ByteTrack frame {frame_idx}: {exc}")
                        else:
                            for box in (result.boxes if result else []):
                                x1, y1, x2, y2 = box.xyxy[0].tolist()
                                cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                                matched_id = self._match_track(cx, cy, active_tracks)
                                if matched_id is None:
                                    track_id_counter += 1
                                    matched_id = track_id_counter
                                    players[matched_id] = {"first_seen": frame_idx, "frames": 0}
                                active_tracks[matched_id] = [cx, cy]
                                players[matched_id]["frames"] = players[matched_id].get("frames", 0) + 1
                                team = 1 if cy < (frame_h / 2) else 2
                                pos_3d = [float(cx / frame_w * 10), float(cy / frame_h * 20)]
                                if H_mat is not None:
                                    wpt = cv2.perspectiveTransform(
                                        np.array([[[cx, cy]]], dtype=np.float32), H_mat
                                    )[0][0]
                                    pos_3d = [float(wpt[0]), float(wpt[1])]
                                frame_people.append({
                                    "tracking_id": matched_id, "id": len(frame_people),
                                    "x": float(cx / frame_w * 100), "y": float(cy / frame_h * 100),
                                    "bbox": [
                                        float(x1 / frame_w * 100), float(y1 / frame_h * 100),
                                        float(x2 / frame_w * 100), float(y2 / frame_h * 100),
                                    ],
                                    "pos_3d": pos_3d, "team": team, "confidence": float(box.conf[0]),
                                })
                    elif img is not None:
                        valid_idx += 1

                    tracking_data.append({
                        "frame_number": frame_idx,
                        "timestamp_ms": timestamp_ms,
                        "players"     : frame_people,
                    })
                    processed_indices.add(frame_idx)

                    # FIX: Publish to BOTH channels so SSE merge never deadlocks
                    _publish(f"live_players:{self.match_id}", {
                        "type": "players", "match_id": self.match_id,
                        "frame_number": frame_idx, "timestamp": int(timestamp_ms),
                        "players": frame_people,
                    })
                    # Also update live_tracking with player data for this frame
                    _publish(f"live_tracking:{self.match_id}", {
                        "type": "frame", "match_id": self.match_id,
                        "frame_number": frame_idx, "timestamp": int(timestamp_ms),
                        "ball": None,  # stage3 already published ball for this frame
                        "players": frame_people, "events": [],
                    })

            # Check completion
            idle_s = time.monotonic() - last_new_at
            total  = len(processed_indices)

            if expected > 0 and total >= expected:
                logger.info(f"stage4: all {expected} frames processed")
                break
            if idle_s > IDLE_TIMEOUT and total > 0:
                logger.info(f"stage4: no new frames for {idle_s:.1f}s — done ({total} frames)")
                break
            if not new_files:
                time.sleep(POLL_INTERVAL)

        logger.info(f"stage4: {len(processed_indices)} frames, {len(players)} unique tracks")
        return {"players": players, "tracking_data": tracking_data, "total_frames": len(processed_indices)}

    def _match_track(
        self, cx: float, cy: float, active_tracks: dict[int, list[float]], max_dist: float = 80.0
    ) -> int | None:
        best_id, best_dist = None, max_dist
        for tid, (tx, ty) in active_tracks.items():
            d = ((cx - tx) ** 2 + (cy - ty) ** 2) ** 0.5
            if d < best_dist:
                best_dist = d
                best_id   = tid
        return best_id

    async def _save_tracking(self, tracking_data: list[dict]) -> None:
        from app.core.database import db_client
        from datetime import datetime, timezone
        import json as _json
        UTC = timezone.utc
        db  = db_client.client
        rows = []
        for frame in tracking_data:
            for p in frame["players"]:
                rows.append({
                    "matchId"    : self.match_id,
                    "trackingId" : p["tracking_id"],
                    "frameNumber": frame["frame_number"],
                    "timestamp"  : datetime.fromtimestamp(frame["timestamp_ms"] / 1000, UTC),
                    "x": p["x"], "y": p["y"],
                    "boundingBox": _json.dumps({
                        "x1": p["bbox"][0], "y1": p["bbox"][1],
                        "x2": p["bbox"][2], "y2": p["bbox"][3],
                    }),
                    "teamNumber" : p["team"],
                })
        for i in range(0, len(rows), 100):
            await db.playertracking.create_many(data=rows[i:i + 100], skip_duplicates=True)

    def _process_frames(self, frames_path: str) -> dict[str, Any]:
        """Legacy compat shim."""
        return self._run(frames_path)
