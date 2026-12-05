"""Stage 6: Face recognition using InsightFace — match players to member DB."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import numpy as np
from loguru import logger


class FaceRecognitionStage:
    def __init__(self, match_id: str, player_data: dict[str, Any], config: dict[str, Any]) -> None:
        self.match_id = match_id
        self.player_data = player_data
        self.config = config
        self.confidence_threshold = float(config.get("face_recognition_confidence", 0.85))

    async def run(self) -> dict[str, Any]:
        from app.core.config import get_settings
        if not get_settings().ENABLE_FACE_RECOGNITION:
            return {"identified": {}, "skipped": True}

        member_embeddings = await self._load_member_embeddings()
        if not member_embeddings:
            return {"identified": {}, "reason": "No member embeddings in DB"}

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, self._recognize_faces, member_embeddings)
        logger.info(f"Face recognition complete: match={self.match_id}, identified={len(result['identified'])}")
        await self._save_logs(result["logs"])
        await self._update_player_member_ids(result["identified"])
        return result

    async def _load_member_embeddings(self) -> dict[str, np.ndarray]:
        from app.core.database import db_client
        db = db_client.client
        members = await db.member.find_many(where={"faceEmbedding": {"not": None}})
        embeddings = {}
        for m in members:
            if m.faceEmbedding:
                try:
                    embeddings[m.id] = np.array(m.faceEmbedding, dtype=np.float32)
                except Exception:
                    pass
        return embeddings

    def _recognize_faces(self, member_embeddings: dict[str, np.ndarray]) -> dict[str, Any]:
        try:
            from insightface.app import FaceAnalysis
        except ImportError:
            logger.warning("InsightFace not installed, skipping face recognition")
            return {"identified": {}, "logs": []}

        import cv2
        from app.core.config import get_settings
        # Use settings path — not hardcoded /app/media
        frames_path = Path(get_settings().LOCAL_STORAGE_DIR) / "matches" / self.match_id / "frames"

        fa = FaceAnalysis(name="buffalo_l", providers=["CUDAExecutionProvider", "CPUExecutionProvider"])
        fa.prepare(ctx_id=0, det_size=(640, 640))

        identified: dict[int, str] = {}
        logs: list[dict] = []

        for frame_path in sorted(frames_path.glob("*.jpg"))[::10]:
            img = cv2.imread(str(frame_path))
            if img is None:
                continue
            for face in fa.get(img):
                best_member, best_sim = self._find_best_match(face.embedding, member_embeddings)
                if best_sim >= self.confidence_threshold and best_member:
                    track_id = self._find_track_id_for_bbox(face.bbox)
                    if track_id is not None and track_id not in identified:
                        identified[track_id] = best_member
                    logs.append({"member_id": best_member, "confidence": best_sim,
                                 "bounding_box": face.bbox.tolist()})
        return {"identified": identified, "logs": logs}

    def _find_best_match(self, query_emb: np.ndarray, embeddings: dict[str, np.ndarray]) -> tuple[str | None, float]:
        best_member, best_sim = None, -1.0
        q_norm = query_emb / (np.linalg.norm(query_emb) + 1e-8)
        for member_id, emb in embeddings.items():
            sim = float(np.dot(q_norm, emb / (np.linalg.norm(emb) + 1e-8)))
            if sim > best_sim:
                best_sim, best_member = sim, member_id
        return best_member, best_sim

    def _find_track_id_for_bbox(self, bbox: np.ndarray) -> int | None:
        if not self.player_data.get("tracking_data"):
            return None
        cx = (bbox[0] + bbox[2]) / 2
        cy = (bbox[1] + bbox[3]) / 2
        for frame in self.player_data["tracking_data"][:50]:
            for p in frame.get("players", []):
                # bbox stored as [x1%, y1%, x2%, y2%] list from stage4
                bb = p.get("bbox", [])
                if len(bb) == 4:
                    pcx = (bb[0] + bb[2]) / 2
                    pcy = (bb[1] + bb[3]) / 2
                    if abs(pcx - cx) < 50 and abs(pcy - cy) < 80:
                        return p["tracking_id"]
        return None

    async def _save_logs(self, logs: list[dict]) -> None:
        from app.core.database import db_client
        from datetime import datetime, timezone
        db = db_client.client
        UTC = timezone.utc
        for log in logs:
            await db.facerecognitionlog.create(data={
                "matchId": self.match_id,
                "memberId": log.get("member_id"),
                "timestamp": datetime.now(UTC),
                "frameNumber": 0,
                "confidence": log["confidence"],
                "boundingBox": json.dumps(log["bounding_box"]) if log.get("bounding_box") else None,
            })

    async def _update_player_member_ids(self, identified: dict[int, str]) -> None:
        from app.core.database import db_client
        db = db_client.client
        for tracking_id, member_id in identified.items():
            await db.playertracking.update_many(
                where={"matchId": self.match_id, "trackingId": tracking_id},
                data={"memberId": member_id},
            )
