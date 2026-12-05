"""Stage 5: Pose estimation using MediaPipe Pose — 33 keypoints per player."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger


# COCO keypoint format for YOLOv8 Pose
# Right-handed: 6=right_shoulder, 10=right_wrist
# Left-handed: 5=left_shoulder, 9=left_wrist
STROKE_KEYPOINT_MAP_RIGHT = {
    # Right wrist higher than right shoulder → SMASH/OVERHEAD
    "smash": lambda kp: kp[10][1] < kp[6][1] - 50,
    # Right wrist near center, elbow extended → FOREHAND
    "forehand": lambda kp: kp[10][0] > kp[6][0] and not (kp[10][1] < kp[6][1] - 50),
    # Right wrist crossing body → BACKHAND
    "backhand": lambda kp: kp[10][0] < kp[6][0],
}

STROKE_KEYPOINT_MAP_LEFT = {
    # Left wrist higher than left shoulder → SMASH/OVERHEAD
    "smash": lambda kp: kp[9][1] < kp[5][1] - 50,
    # Left wrist near center, elbow extended → FOREHAND
    "forehand": lambda kp: kp[9][0] < kp[5][0] and not (kp[9][1] < kp[5][1] - 50),
    # Left wrist crossing body → BACKHAND
    "backhand": lambda kp: kp[9][0] > kp[5][0],
}


class PoseEstimationStage:
    def __init__(
        self,
        match_id: str,
        player_data: dict[str, Any],
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.player_data = player_data
        self.config = config
        # CV-CRIT-6: Load handedness config from member data
        # Format: {tracking_id: 'left' | 'right'}
        self.player_handedness: dict[int, str] = config.get("player_handedness", {})

    async def run(self) -> dict[str, Any]:
        if not self.player_data.get("tracking_data"):
            return {"poses": {}, "strokes": []}

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, self._estimate_poses)
        logger.info(f"Pose estimation complete: match={self.match_id}, poses={result['total_poses']}")
        return result

    def _estimate_poses(self) -> dict[str, Any]:
        from app.core.config import get_settings
        from app.cv.models.model_manager import model_manager
        import cv2

        settings = get_settings()
        pose_model = model_manager.get_model("players_keypoints_detector")
        if not pose_model:
             logger.warning("Player keypoints model not loaded, skipping pose estimation")
             return {"poses": {}, "strokes": [], "total_poses": 0}

        poses_by_track: dict[int, list] = {}
        strokes: list[dict] = []
        total_poses = 0

        # Use settings.LOCAL_STORAGE_DIR consistently
        frames_path = Path(settings.LOCAL_STORAGE_DIR) / "matches" / self.match_id / "frames"

        for frame_data in self.player_data.get("tracking_data", []):
            frame_num = frame_data["frame_number"]
            frame_path = frames_path / f"frame_{frame_num:08d}.jpg"
            if not frame_path.exists():
                continue

            img = cv2.imread(str(frame_path))
            if img is None:
                continue

            for player in frame_data.get("players", []):
                # Crop to player bounding box
                # bbox is stored as [x1%, y1%, x2%, y2%] percentages by stage4
                bb = player.get("bbox", player.get("bounding_box", {}))
                if isinstance(bb, (list, tuple)) and len(bb) == 4:
                    x1 = int(bb[0] / 100 * img.shape[1])
                    y1 = int(bb[1] / 100 * img.shape[0])
                    x2 = int(bb[2] / 100 * img.shape[1])
                    y2 = int(bb[3] / 100 * img.shape[0])
                elif isinstance(bb, dict):
                    x1 = int(bb.get("x1", 0) / 100 * img.shape[1])
                    y1 = int(bb.get("y1", 0) / 100 * img.shape[0])
                    x2 = int(bb.get("x2", img.shape[1]) / 100 * img.shape[1])
                    y2 = int(bb.get("y2", img.shape[0]) / 100 * img.shape[0])
                else:
                    x1, y1, x2, y2 = 0, 0, img.shape[1], img.shape[0]
                crop = img[max(0, y1):y2, max(0, x1):x2]
                if crop.size == 0 or crop.shape[0] < 10 or crop.shape[1] < 10:
                    continue

                results = pose_model.predict(crop, verbose=False)
                if not results or not results[0].keypoints or results[0].keypoints.shape[1] == 0:
                    continue

                # Get COCO keypoints (num_points=17) for the first detected person in the crop
                kps = results[0].keypoints.data[0].cpu().numpy()
                keypoints = []
                for kp in kps:
                    # Map coordinates back to full image relative
                    keypoints.append([float(kp[0] + x1), float(kp[1] + y1), float(kp[2]), 1.0])

                total_poses += 1
                track_id = player["tracking_id"]
                poses_by_track.setdefault(track_id, []).append({
                    "frame_number": frame_num,
                    "keypoints": keypoints,
                })

                # Classify stroke from pose (CV-CRIT-6: handedness-aware)
                kp_2d = [[kp[0], kp[1]] for kp in keypoints]
                is_left_handed = self.player_handedness.get(track_id, "right") == "left"
                stroke_type = self._classify_stroke(kp_2d, is_left_handed)
                if stroke_type:
                    strokes.append({
                        "frame_number": frame_num,
                        "tracking_id": track_id,
                        "stroke_type": stroke_type,
                    })

        return {"poses": poses_by_track, "strokes": strokes, "total_poses": total_poses}

    def _classify_stroke(self, keypoints: list[list[float]], is_left_handed: bool = False) -> str | None:
        if len(keypoints) < 17:
            return None
        # CV-CRIT-6: Use appropriate keypoint map based on handedness
        stroke_map = STROKE_KEYPOINT_MAP_LEFT if is_left_handed else STROKE_KEYPOINT_MAP_RIGHT
        for stroke_name, condition in stroke_map.items():
            try:
                if condition(keypoints):
                    return stroke_name
            except (IndexError, TypeError):
                continue
        return None
