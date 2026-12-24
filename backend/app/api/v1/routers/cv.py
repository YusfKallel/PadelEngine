"""Computer Vision pipeline control endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel

from app.core.dependencies import CurrentUser, DB, SuperAdmin
from app.core.config import get_settings
from app.core.logging import get_logger
from app.workers.celery_app import is_celery_available
router = APIRouter()
settings = get_settings()
log = get_logger(__name__)


class CVProcessRequest(BaseModel):
    match_id: str
    stages: list[str] | None = None  # None = all stages
    config: dict = {}


class ModelUpdateRequest(BaseModel):
    model_name: str
    weights_url: str


@router.post("/process-match")
async def trigger_cv_pipeline(
    payload: CVProcessRequest,
    background_tasks: BackgroundTasks,  # BUG-14 FIX: use FastAPI managed tasks
    current_user: CurrentUser,
    db: DB,
) -> dict:
    """
    Trigger CV pipeline processing for a match.

    Uses a Celery CV worker when one is running, otherwise analyses in this
    process.
    """
    # current_user may be a Pydantic model OR a plain dict — use getattr+dict fallback
    _user_email = (
        getattr(current_user, "email", None)
        or (current_user.get("email") if isinstance(current_user, dict) else None)
        or "?"
    )
    log.info(f"▶️ /cv/process-match hit for match={payload.match_id} user={_user_email}")
    match = await db.match.find_unique(where={"id": payload.match_id})
    if not match:
        log.warning(f"/cv/process-match: match {payload.match_id} not found")
        raise HTTPException(status_code=404, detail="Match not found")

    existing_job = await db.cvprocessingjob.find_first(
        where={"matchId": payload.match_id, "status": {"in": ["QUEUED", "RUNNING"]}}
    )
    if existing_job and await _is_abandoned(existing_job):
        log.warning(f"/cv/process-match: job {existing_job.id} was left behind by a restart; starting over")
        existing_job = None
    if existing_job:
        log.warning(f"/cv/process-match: match {payload.match_id} already has active job {existing_job.id} status={existing_job.status}")
        raise HTTPException(status_code=409, detail="A processing job is already active for this match")

    import json as _json
    # one job row per match (matchId is unique): analysing again replaces it
    await db.cvprocessingjob.delete_many(where={"matchId": payload.match_id})
    job = await db.cvprocessingjob.create(
        data={
            "matchId": payload.match_id,
            "status": "QUEUED",
            # Prisma stores config as a JSON String — serialize the dict
            "config": _json.dumps(payload.config),
        }
    )

    import asyncio
    if await asyncio.get_running_loop().run_in_executor(None, is_celery_available):
        # Use Celery for distributed processing
        from app.workers.tasks import process_cv_pipeline
        task = process_cv_pipeline.delay(
            match_id=payload.match_id,
            job_id=job.id,
            stages=payload.stages,
            config=payload.config,
        )

        # Update job with Celery task ID
        await db.cvprocessingjob.update(
            where={"id": job.id},
            data={"celeryTaskId": task.id},
        )

        return {
            "job_id": job.id,
            "status": "queued",
            "task_id": task.id,
            "mode": "celery",
        }
    else:
        from app.cv.local_runner import LocalCVRunner

        # FastAPI BackgroundTasks natively supports async callables — pass the
        # function (not the coroutine) so the framework awaits it correctly.
        # The previous code called _start_pipeline() immediately (creating an
        # unawaited coroutine) then tried to schedule it via asyncio.ensure_future
        # inside a background thread that has no running event loop — the task
        # was silently dropped every time.
        background_tasks.add_task(
            LocalCVRunner.process_match,
            match_id=payload.match_id,
            job_id=job.id,
            stages=payload.stages,
            config=payload.config,
        )

        return {
            "job_id": job.id,
            "status": "queued_locally",
            "mode": "local",
        }


async def _is_abandoned(job) -> bool:
    """An unfinished job nobody is working on: the app was closed meanwhile."""
    from datetime import datetime, timezone
    from app.cv.live_pipeline import get_live_pipeline
    if get_live_pipeline(job.matchId) is not None:
        return False
    # a running analysis touches its row every 5 seconds
    return (datetime.now(timezone.utc) - job.updatedAt).total_seconds() > 60


@router.get("/jobs/{job_id}/status")
async def get_job_status(job_id: str, current_user: CurrentUser, db: DB) -> dict:
    job = await db.cvprocessingjob.find_unique(where={"id": job_id})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return {
        "job_id": job.id,
        "match_id": job.matchId,
        "status": job.status,
        "progress": job.progressPercentage,
        "current_stage": job.currentStage,
        "total_frames": job.totalFrames,
        "processed_frames": job.processedFrames,
        "error": job.errorMessage,
        "started_at": job.startedAt,
        "completed_at": job.completedAt,
    }


@router.post("/jobs/{job_id}/cancel")
async def cancel_cv_job(job_id: str, current_user: CurrentUser, db: DB) -> dict:
    job = await db.cvprocessingjob.find_unique(where={"id": job_id})
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    from app.core.redis_client import redis_manager
    from app.cv.live_pipeline import get_live_pipeline, stop_key
    pipeline = get_live_pipeline(job.matchId)
    if pipeline is not None:
        await pipeline.stop()
    else:
        await redis_manager.set(stop_key(job.matchId), 1, ttl=60)    # running in a worker
    await db.cvprocessingjob.update(where={"id": job_id}, data={"status": "CANCELLED"})
    return {"job_id": job_id, "status": "cancelled"}


@router.get("/models/status")
async def get_all_models_status(current_user: CurrentUser) -> dict:
    """Return load status of all CV models."""
    from app.cv.models.model_manager import model_manager
    return model_manager.status()


@router.get("/models/ball-detection/status")
async def get_ball_model_status(current_user: CurrentUser) -> dict:
    from app.cv.models.model_manager import model_manager
    # FIX-9: was incorrectly querying "ball_detector" (generic YOLO name);
    # correct name is "tracknet_ball_detector" (padel-specific TrackNet)
    return model_manager.get_model_info("tracknet_ball_detector")


@router.post("/models/update")
async def hot_reload_model(payload: ModelUpdateRequest, admin: SuperAdmin) -> dict:
    """Download and hot-reload a CV model without restarting the worker."""
    from app.cv.models.model_manager import model_manager
    try:
        await model_manager.reload_model(payload.model_name, payload.weights_url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "reloaded", "model": payload.model_name}
