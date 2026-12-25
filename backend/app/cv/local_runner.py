"""Unified in-memory CV pipeline runner for local execution."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
UTC = timezone.utc
from typing import Any

from loguru import logger

from app.core.database import db_client
from app.cv.pipeline_orchestrator import PipelineOrchestrator


class LocalCVRunner:
    """Runs the analysis of a match, in the API process or in a Celery worker."""

    @staticmethod
    async def _run_pipeline(db: Any, match_row: Any, job_id: str, config: dict, source_type: str) -> str | None:
        """Returns a hint for the user when the result is incomplete."""
        import json

        from app.cv.live_pipeline import LiveCVPipeline, register, unregister
        from app.cv.persistence import save_results

        match_id = match_row.id

        def _obj(raw: Any) -> dict:
            try:
                return json.loads(raw) if isinstance(raw, str) else dict(raw or {})
            except (TypeError, ValueError):
                return {}

        court = await db.court.find_unique(where={"id": match_row.courtId})
        pipeline = LiveCVPipeline(
            match_id=match_id,
            video_url=match_row.videoUrl or "",
            # for YouTube the pipeline finds out by itself
            is_live=bool(config.get("is_live", source_type in ("RTMP", "RTSP", "CAMERA", "YOUTUBE"))),
            config={"deuce_rule": _obj(match_row.metadata).get("deuceRule"), **config},
            player_mapping=_obj(match_row.metadata).get("playerMapping") or {},
            # the 12 points the user clicked on the calibration screen
            # (False = "detect automatically": ignore points saved for this court)
            calibration=_obj(court.cameraConfig).get("calibrationPoints")
            if court and config.get("use_calibration", True) else None,
        )
        for i in range(4):
            member = pipeline.player_map.get(f"p{i}")
            try:
                row = await db.member.find_unique(where={"id": member}) if member else None
                pipeline._names.append((row.name or "").split(" ")[0].encode("ascii", "ignore").decode() if row else "")  # noqa: SLF001
            except Exception:  # noqa: BLE001 - names are decoration
                pipeline._names.append("")  # noqa: SLF001
        register(match_id, pipeline)
        try:
            await pipeline.start()
            waiter = asyncio.ensure_future(pipeline.wait())
            while not waiter.done():
                await asyncio.wait({waiter}, timeout=5.0)
                await db.cvprocessingjob.update(where={"id": job_id}, data={
                    "currentStage": "analysis", "progressPercentage": round(pipeline.progress, 1),
                    "processedFrames": pipeline._frames_seen})  # noqa: SLF001
            waiter.result()
            # Save before "complete" is announced, so that whoever reacts to it
            # finds the numbers. A failed run keeps what it had analysed.
            if pipeline.events or pipeline.player_log:
                await save_results(db, match_id, pipeline)
        finally:
            unregister(match_id)
        if pipeline.error:
            raise RuntimeError(pipeline.error)
        if pipeline.summary()["court_source"] == "none" and not pipeline.stopped:
            return ("No padel court was recognised in this video, so there are no distances, speeds or shots. "
                    "Film the whole court from behind one end, or mark the 12 court points by hand.")
        return None

    @staticmethod
    async def process_match(match_id: str, job_id: str, stages: list[str] | None = None, config: dict | None = None) -> None:
        """Background task entry point for CV processing."""
        config = config or {}
        await db_client.connect()  # idempotent — no-op if already connected
        db = db_client.client

        # Ensure job is set to RUNNING
        await db.cvprocessingjob.update(
            where={"id": job_id},
            data={"status": "RUNNING", "startedAt": datetime.now(UTC)},
        )

        # BUG-FIX: Publish a startup heartbeat IMMEDIATELY so the SSE stall timer
        # doesn't fire during Stage 1 (FFmpeg extraction can take 60-90s).
        from app.core.redis_client import redis_manager as _rm
        await _rm.connect()
        hb = {
            "type": "status",
            "message": "Starting",
            "match_id": match_id,
            "frame_number": -1,
            "ball": None,
            "players": [],
            "events": [],
        }
        # Both channels so SSE merge loop always has activity on each listener during long stage 1 (FFmpeg).
        await _rm.publish(f"live_tracking:{match_id}", hb)
        await _rm.publish(f"live_players:{match_id}", hb)

        async def progress_callback(stage: str, pct: float, _result: Any) -> None:
            await db.cvprocessingjob.update(
                where={"id": job_id},
                data={"currentStage": stage, "progressPercentage": pct},
            )
            # Broadcast progress to WebSocket subscribers
            from app.core.redis_client import redis_manager
            await redis_manager.publish(
                f"match:{match_id}:stats",
                {"type": "cv_progress", "stage": stage, "progress": pct},
            )
            # Heartbeat on SSE channels so stream doesn't stall-timeout
            hb = {
                "type": "status", "message": f"stage_{stage}",
                "frame_number": -1, "ball": None, "players": [], "events": [],
            }
            await redis_manager.publish(f"live_tracking:{match_id}", hb)
            await redis_manager.publish(f"live_players:{match_id}", hb)

        notice: str | None = None
        try:
            # ── LIVE PATH ────────────────────────────────────────────────────────
            # For YouTube LIVE or RTMP sources, the 9-stage orchestrator is the
            # wrong abstraction: stage1 ingestion never completes, so stages 3+
            # never run and the user sees no analytics. Use the pipelined
            # `LiveCVPipeline` instead — it produces per-frame messages on the
            # same Redis channels the SSE layer already consumes.
            match_row = await db.match.find_unique(where={"id": match_id})
            source_type = (match_row.videoSourceType or "").upper() if match_row else ""
            # Route everything through the live pipeline — it produces per-frame
            # messages on the same Redis channels the dashboard consumes, which
            # the sequential orchestrator does not. Applies to YouTube, RTMP,
            # AND uploaded/VOD files. Only fall back to the orchestrator if the
            # caller explicitly opts out OR the source type is unknown and the
            # match has no videoUrl at all.
            is_live_source = source_type in ("YOUTUBE", "RTMP", "UPLOAD", "FILE", "UPLOADED", "VOD", "LOCAL")
            # Accept any source that looks like a local file or remote URL too
            if not is_live_source and match_row and (match_row.videoUrl or ""):
                is_live_source = True
            # Respect explicit opt-out via config
            force_orchestrator = bool(config.get("force_orchestrator", False))

            # LOUD routing log: which path are we taking for this match?
            logger.info(
                f"CV routing: match={match_id} videoUrl={(match_row.videoUrl if match_row else '')[:80]!r} "
                f"source_type={source_type!r} is_live_source={is_live_source} "
                f"force_orchestrator={force_orchestrator} "
                f"→ {'LiveCVPipeline' if (is_live_source and not force_orchestrator) else 'PipelineOrchestrator'}"
            )

            if is_live_source and not force_orchestrator:
                notice = await LocalCVRunner._run_pipeline(db, match_row, job_id, config, source_type)
            else:
                # Explicit opt-in to the old sequential stages.
                orchestrator = PipelineOrchestrator(match_id, job_id, config)
                await orchestrator.run(stages=stages, progress_callback=progress_callback)

            await db.cvprocessingjob.update(
                where={"id": job_id},
                data={
                    "status": "COMPLETED", 
                    "progressPercentage": 100.0,
                    "completedAt": datetime.now(UTC),
                },
            )
            await db.match.update(where={"id": match_id}, data={"status": "COMPLETED"})

            # Publish completion event
            complete_msg = {
                "type": "complete",
                "notice": notice,
                "match_id": match_id,
                "frame_number": -1,
                "ball": None,
                "players": [],
                "events": [],
            }
            await _rm.publish(f"live_tracking:{match_id}", complete_msg)
            await _rm.publish(f"live_players:{match_id}", complete_msg)
            logger.info(f"Local CV pipeline completed: match={match_id}")

            # Clean up extracted frames from disk AFTER all stages that need them have run
            # (stage 5 pose estimation reads frames, so cleanup must happen after stage 5)
            import shutil
            from app.core.config import get_settings as _gs
            from pathlib import Path as _Path
            frames_dir = _Path(_gs().LOCAL_STORAGE_DIR) / "matches" / match_id / "frames"
            if frames_dir.exists():
                shutil.rmtree(frames_dir, ignore_errors=True)
                logger.info(f"Cleaned up frames dir: {frames_dir}")
            
        except Exception as exc:
            logger.error(f"Local CV pipeline failed: match={match_id}, error={exc}")
            await db.cvprocessingjob.update(
                where={"id": job_id},
                data={"status": "FAILED", "errorMessage": str(exc), "completedAt": datetime.now(UTC)},
            )
            # BUG-FIX: Also publish error event so frontend doesn't hang
            error_msg = {
                "type": "error",
                "message": f"The analysis failed: {exc}",
                "match_id": match_id,
                "frame_number": -1,
                "ball": None,
                "players": [],
                "events": [],
            }
            await _rm.publish(f"live_tracking:{match_id}", error_msg)
            await _rm.publish(f"live_players:{match_id}", error_msg)
