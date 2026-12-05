"""Background asyncio tasks to replace Celery workers for local execution."""
from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

from app.core.database import db_client


class BackgroundTasksService:
    @staticmethod
    async def run_live_cv_pipeline(match_id: str, stream_url: str) -> None:
        """Process live RTMP stream frame by frame, publishing to Redis."""
        import cv2
        from app.cv.models.model_manager import model_manager
        from app.cv.utils.kalman_filter import BallKalmanFilter
        from app.core.redis_client import redis_manager

        await redis_manager.connect()
        cap = cv2.VideoCapture(stream_url)
        ball_model = model_manager.get_model("ball_detector")
        kalman = BallKalmanFilter()
        frame_num = 0

        while cap.isOpened():
            ret, frame = cap.read()
            if not ret:
                break

            frame_data: dict[str, Any] = {
                "match_id": match_id,
                "frame_number": frame_num,
                "ball": {"x": 0, "y": 0, "z": 0, "speed": 0, "visible": False},
                "players": [],
                "events": [],
            }

            # Ball detection
            if ball_model:
                results = ball_model.predict(frame, conf=0.5, verbose=False)
                if results and len(results[0].boxes) > 0:
                    box = results[0].boxes[0]
                    x1, y1, x2, y2 = box.xyxy[0].tolist()
                    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                    import numpy as np
                    kalman.update(np.array([[cx], [cy]]))
                    frame_data["ball"] = {
                        "x": cx, "y": cy, "z": 0,
                        "speed": kalman.get_speed(30),
                        "visible": True,
                        "confidence": float(box.conf[0]),
                    }

            await redis_manager.publish(f"live_tracking:{match_id}", frame_data)
            frame_num += 1

        cap.release()

    @staticmethod
    async def generate_face_embedding(member_id: str, image_url: str) -> dict:
        await db_client.connect()
        db = db_client.client

        try:
            import httpx
            import numpy as np
            import cv2
            from insightface.app import FaceAnalysis

            async with httpx.AsyncClient() as client:
                resp = await client.get(image_url)
                img_array = np.frombuffer(resp.content, np.uint8)
                img = cv2.imdecode(img_array, cv2.IMREAD_COLOR)

            app = FaceAnalysis(name="buffalo_l", providers=["CPUExecutionProvider"])
            app.prepare(ctx_id=-1)
            faces = app.get(img)

            if not faces:
                return {"error": "No face detected", "member_id": member_id}

            embedding = faces[0].embedding.tolist()
            await db.member.update(
                where={"id": member_id},
                data={"faceEmbedding": embedding},
            )
            return {"success": True, "member_id": member_id, "embedding_dim": len(embedding)}
        except Exception as exc:
            logger.error(f"Face embedding failed: {exc}")
            return {"error": str(exc)}

    @staticmethod
    async def extract_frames(match_id: str, fps: int = 30) -> dict:
        from app.cv.stages.stage1_ingestion import VideoIngestionStage
        stage = VideoIngestionStage(match_id, {"max_fps": fps})
        result = await stage.run()
        return result

    @staticmethod
    async def generate_highlights(
        match_id: str, highlight_types: list[str] | None, min_rally_shots: int
    ) -> dict:
        await db_client.connect()
        db = db_client.client

        events = await db.matchevent.find_many(where={"matchId": match_id}, order={"timestamp": "asc"})
        rallies = await db.rally.find_many(where={"matchId": match_id})

        event_data = {
            "events": [
                {
                    "event_type": e.eventType,
                    "timestamp_ms": e.timestamp.timestamp() * 1000,
                    "frame_number": e.frameNumber or 0,
                    "ball_position": e.ballPosition,
                    "confidence": e.confidence,
                }
                for e in events
            ],
            "rallies": [
                {
                    "start_ms": r.startTimestamp.timestamp() * 1000,
                    "end_ms": r.endTimestamp.timestamp() * 1000,
                    "duration_ms": r.durationMs,
                    "shot_count": r.shotCount,
                    "events": [],
                }
                for r in rallies
            ],
        }

        from app.cv.stages.stage9_highlights import HighlightGenerationStage
        stage = HighlightGenerationStage(match_id, event_data, {}, {"min_highlight_shots": min_rally_shots})
        return await stage.run()

    @staticmethod
    async def generate_pdf_report(
        match_id: str, requested_by: str, include_sections: list[str]
    ) -> dict:
        await db_client.connect()
        db = db_client.client

        match = await db.match.find_unique(
            where={"id": match_id},
            include={
                "court": True,
                "players": {"include": {"member": True}},
                "statistics": True,
                "highlights": True,
            },
        )
        if not match:
            return {"error": "Match not found"}

        from jinja2 import Environment, BaseLoader
        from weasyprint import HTML

        html_template = """
        <html>
        <head><style>body{font-family:Arial;} h1{color:#1a3a5c;}</style></head>
        <body>
            <h1>Match Report: {{ match.id[:8] }}</h1>
            <p>Status: {{ match.status }}</p>
            <p>Court: {{ match.court.name if match.court else 'N/A' }}</p>
            <h2>Players</h2>
            {% for mp in match.players %}
            <p>{{ mp.member.name }} — Team {{ mp.teamNumber }}</p>
            {% endfor %}
            <h2>Statistics</h2>
            {% for s in match.statistics %}
            <p>Performance Score: {{ s.performanceScore | round(1) }}</p>
            {% endfor %}
        </body>
        </html>
        """
        env = Environment(loader=BaseLoader())
        template = env.from_string(html_template)
        html_content = template.render(match=match)

        import tempfile
        import os
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            HTML(string=html_content).write_pdf(f.name)
            pdf_path = f.name

        from app.services.storage_service import StorageService
        storage = StorageService()
        report_key = f"reports/{match_id}/report.pdf"
        url = await storage.upload_file("reports", report_key, pdf_path)
        os.unlink(pdf_path)

        report = await db.report.create(
            data={
                "clubId": match.clubId,
                "reportType": "match",
                "period": match_id,
                "fileUrl": url,
            }
        )
        return {"report_id": report.id, "url": url}
