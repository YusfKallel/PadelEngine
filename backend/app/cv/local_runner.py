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
    """Runs the CV pipeline locally in the background without Celery."""

    @staticmethod
    async def process_match(match_id: str, job_id: str, stages: list[str] | None = None, config: dict = {}) -> None:
        """Background task entry point for CV processing."""
        await db_client.connect()  # idempotent — no-op if already connected
        db = db_client.client

        # Ensure job is set to RUNNING
        await db.cvprocessingjob.update(
            where={"id": job_id},
            data={"status": "RUNNING"},
        )

        # BUG-FIX: Publish a startup heartbeat IMMEDIATELY so the SSE stall timer
        # doesn't fire during Stage 1 (FFmpeg extraction can take 60-90s).
        from app.core.redis_client import redis_manager as _rm
        await _rm.connect()
        hb = {
            "type": "status",
            "message": "pipeline_starting",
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
                from app.cv.live_pipeline import LiveCVPipeline, register, unregister
                import json as _json

                # Pull player mapping persisted by /assign-players so the live
                # pipeline can attribute stats to member IDs on stop().
                player_map = {}
                meta_raw = getattr(match_row, "metadata", "{}") or "{}"
                try:
                    meta = _json.loads(meta_raw) if isinstance(meta_raw, str) else meta_raw
                    player_map = meta.get("playerMapping", {}) or {}
                except Exception:
                    player_map = {}

                # Live stream = YouTube URL (unless explicitly marked VOD) or RTMP.
                # Uploaded files, local videos, and YouTube VODs are finite.
                if "is_live" in config:
                    is_live = bool(config.get("is_live"))
                elif source_type == "RTMP":
                    is_live = True
                elif source_type == "YOUTUBE":
                    is_live = True  # conservative: assume live; pipeline detects EOF anyway
                else:
                    is_live = False  # UPLOAD / FILE / LOCAL / unknown

                pipeline = LiveCVPipeline(
                    match_id=match_id,
                    video_url=match_row.videoUrl or "",
                    is_live=bool(is_live),
                    config=config,
                    player_mapping=player_map,
                )
                register(match_id, pipeline)
                await pipeline.start()
                try:
                    # Wait for the pipeline task to finish naturally OR until
                    # stop() is called from the /stop endpoint. The pipeline
                    # bounds itself via max_live_seconds / max_frames.
                    await pipeline._task  # noqa: SLF001
                finally:
                    unregister(match_id)
                    # FIX-C: Persist live pipeline stats → PlayerStatistics so the
                    # metrics panel (distance, max_speed, shots) is populated.
                    # Previously summary() was never called → DB rows never written.
                    try:
                        summary = pipeline.summary()
                        for slot_str, pdata in summary.get("players", {}).items():
                            member_id = player_map.get(f"p{slot_str}")
                            if not member_id:
                                continue
                            stats_row = {
                                "totalDistance"   : round(float(pdata.get("distance_m", 0)), 2),
                                "maxSpeed"        : round(float(pdata.get("max_speed_kmh", 0)), 2),
                                "avgSpeed"        : 0.0,
                                "caloriesBurned"  : round(float(pdata.get("distance_m", 0)) * 0.05, 1),
                                "positionHeatmap" : "[]",
                                "performanceScore": 0.0,
                                "consistencyIndex": 0.0,
                                "aggressionIndex" : 0.0,
                            }
                            await db.playerstatistics.upsert(
                                where={"memberId_matchId": {
                                    "memberId": member_id,
                                    "matchId": match_id,
                                }},
                                data={
                                    "create": {
                                        "member": {"connect": {"id": member_id}},
                                        "match":  {"connect": {"id": match_id}},
                                        **stats_row,
                                    },
                                    "update": {**stats_row},
                                },
                            )
                            logger.info(
                                f"Persisted live stats: member={member_id} "
                                f"dist={stats_row['totalDistance']}m "
                                f"maxSpd={stats_row['maxSpeed']}km/h"
                            )
                    except Exception as persist_exc:
                        logger.warning(f"Failed to persist live pipeline stats: {persist_exc}")
            else:
                # VOD / UPLOAD: existing sequential orchestrator is fine.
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
                "message": f"CV pipeline failed: {exc}",
                "match_id": match_id,
                "frame_number": -1,
                "ball": None,
                "players": [],
                "events": [],
            }
            await _rm.publish(f"live_tracking:{match_id}", error_msg)
            await _rm.publish(f"live_players:{match_id}", error_msg)
