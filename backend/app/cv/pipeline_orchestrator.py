"""CV Pipeline Orchestrator — coordinates all 9 processing stages."""
from __future__ import annotations

import asyncio
from typing import Any

from loguru import logger

from app.core.logging import get_logger

log = get_logger(__name__)

PIPELINE_STAGES = [
    "ingestion",
    "court_detection",
    "ball_tracking",
    "player_tracking",
    "pose_estimation",
    "face_recognition",
    "event_recognition",
    "analytics",
    "highlight_generation",
]


class PipelineOrchestrator:
    """Coordinates multi-stage CV pipeline with progress tracking."""

    def __init__(self, match_id: str, job_id: str, config: dict[str, Any] | None = None) -> None:
        self.match_id = match_id
        self.job_id = job_id
        self.config = config or {}
        self._cancelled = False
        self._current_stage: str | None = None

    async def run(
        self,
        stages: list[str] | None = None,
        progress_callback: Any | None = None,
    ) -> dict[str, Any]:
        """Execute the full or partial pipeline and return results."""
        active_stages = stages or PIPELINE_STAGES
        results: dict[str, Any] = {}

        log.info(f"Pipeline starting: match={self.match_id}, stages={active_stages}")
        total = len(active_stages)

        for idx, stage_name in enumerate(active_stages):
            if self._cancelled:
                log.warning(f"Pipeline cancelled at stage={stage_name}")
                break

            self._current_stage = stage_name
            log.info(f"Starting stage {idx+1}/{total}: {stage_name}")

            try:
                stage_result = await self._run_stage(stage_name, results)
                results[stage_name] = stage_result
                progress = ((idx + 1) / total) * 100
                if progress_callback:
                    await progress_callback(stage_name, progress, stage_result)
            except Exception as exc:
                log.error(f"Pipeline failed at stage={stage_name}: {exc}")
                raise

        log.info(f"Pipeline complete: match={self.match_id}")
        return results

    async def _run_stage(self, stage_name: str, previous_results: dict) -> Any:
        """Dispatch to the appropriate stage processor."""
        if stage_name == "ingestion":
            from app.cv.stages.stage1_ingestion import VideoIngestionStage
            stage = VideoIngestionStage(self.match_id, self.config)
            return await stage.run()

        elif stage_name == "court_detection":
            from app.cv.stages.stage2_court_detection import CourtDetectionStage
            frames = previous_results.get("ingestion", {}).get("frames_path")
            stage = CourtDetectionStage(self.match_id, frames, self.config)
            return await stage.run()

        elif stage_name == "ball_tracking":
            from app.cv.stages.stage3_ball_tracking import BallTrackingStage
            from app.cv.stages.stage4_player_tracking import PlayerTrackingStage
            ingestion = previous_results.get("ingestion", {})
            court     = previous_results.get("court_detection", {})

            # Publish metadata so frontend knows the analysis fps
            from app.core.redis_client import redis_manager
            await redis_manager.connect()
            meta_msg = {
                "type"        : "metadata",
                "fps"         : ingestion.get("fps", 8),
                "width"       : ingestion.get("width", 1280),
                "height"      : ingestion.get("height", 720),
                "total_frames": ingestion.get("total_frames", 0),
                "frame_number": -1,
            }
            await redis_manager.publish(f"live_tracking:{self.match_id}", meta_msg)
            await redis_manager.publish(f"live_players:{self.match_id}", meta_msg)

            # Run ball and player tracking CONCURRENTLY — both poll the same
            # frames_path and publish to Redis independently.
            ball_stage   = BallTrackingStage(self.match_id, ingestion, court, self.config)
            player_stage = PlayerTrackingStage(self.match_id, ingestion, self.config, court_data=court)
            ball_result, player_result = await asyncio.gather(
                ball_stage.run(),
                player_stage.run(),
            )
            previous_results["player_tracking"] = player_result
            return ball_result

        elif stage_name == "player_tracking":
            # Already completed concurrently inside ball_tracking above
            return previous_results.get("player_tracking", {"players": {}, "total_frames": 0})

        elif stage_name == "pose_estimation":
            from app.cv.stages.stage5_pose_estimation import PoseEstimationStage
            from app.core.database import db_client
            player_data = previous_results.get("player_tracking", {})
            
            # CV-CRIT-6: Fetch player handedness from DB
            player_handedness = {}
            try:
                db = db_client.client
                tracking_records = await db.playertracking.find_many(
                    where={"matchId": self.match_id, "memberId": {"not": None}}
                )
                for record in tracking_records:
                    if record.memberId:
                        member = await db.member.find_unique(where={"id": record.memberId})
                        if member and member.handedness:
                            player_handedness[record.trackingId] = member.handedness
            except Exception as e:
                logger.warning(f"Failed to fetch player handedness: {e}")
            
            # Merge handedness into config
            pose_config = {**self.config, "player_handedness": player_handedness}
            stage = PoseEstimationStage(self.match_id, player_data, pose_config)
            return await stage.run()

        elif stage_name == "face_recognition":
            from app.cv.stages.stage6_face_recognition import FaceRecognitionStage
            player_data = previous_results.get("player_tracking", {})
            stage = FaceRecognitionStage(self.match_id, player_data, self.config)
            return await stage.run()

        elif stage_name == "event_recognition":
            from app.cv.stages.stage7_event_recognition import EventRecognitionStage
            stage = EventRecognitionStage(
                self.match_id,
                ball_data=previous_results.get("ball_tracking", {}),
                player_data=previous_results.get("player_tracking", {}),
                pose_data=previous_results.get("pose_estimation", {}),
                court_data=previous_results.get("court_detection", {}),
                config=self.config,
            )
            return await stage.run()

        elif stage_name == "analytics":
            from app.cv.stages.stage8_analytics import AnalyticsStage
            # CV-CRIT-10: Pass court_data for world-coordinate speed/distance calculations
            stage = AnalyticsStage(
                self.match_id,
                ball_data=previous_results.get("ball_tracking", {}),
                player_data=previous_results.get("player_tracking", {}),
                event_data=previous_results.get("event_recognition", {}),
                court_data=previous_results.get("court_detection", {}),
                config=self.config,
            )
            return await stage.run()

        elif stage_name == "highlight_generation":
            from app.cv.stages.stage9_highlights import HighlightGenerationStage
            stage = HighlightGenerationStage(
                self.match_id,
                event_data=previous_results.get("event_recognition", {}),
                analytics_data=previous_results.get("analytics", {}),
                config=self.config,
            )
            return await stage.run()

        else:
            log.warning(f"Unknown stage: {stage_name}")
            return {}

    def cancel(self) -> None:
        self._cancelled = True
