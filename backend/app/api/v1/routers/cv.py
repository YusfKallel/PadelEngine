"""Computer Vision pipeline control endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel

from app.core.dependencies import CurrentUser, DB, SuperAdmin
from app.core.config import get_settings
from app.core.logging import get_logger
from app.workers.celery_app import CELERY_AVAILABLE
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

    In production, requires Celery/RabbitMQ for distributed processing.
    In development, falls back to local background task execution.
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
    if existing_job:
        log.warning(f"/cv/process-match: match {payload.match_id} already has active job {existing_job.id} status={existing_job.status}")
        raise HTTPException(status_code=409, detail="A processing job is already active for this match")

    import json as _json
    job = await db.cvprocessingjob.create(
        data={
            "matchId": payload.match_id,
            "status": "QUEUED",
            # Prisma stores config as a JSON String — serialize the dict
            "config": _json.dumps(payload.config),
        }
    )

    is_production = settings.APP_ENV == "production"
    
    if CELERY_AVAILABLE:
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
        # In production, fail hard if Celery is not available
        if is_production:
            log.error("PRODUCTION: Celery not available for CV processing")
            raise HTTPException(
                status_code=503,
                detail="CV processing unavailable - Celery/RabbitMQ not connected. Please contact administrator."
            )
        
        # Development: Fallback to local processing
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
            "warning": "Development mode: Celery not available - using local background processing",
        }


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
    
    # Canceling an executing BackgroundTask mid-flight is tricky in FastAPI
    # For now, we update the DB so the runner can abort if it checks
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
    await model_manager.reload_model(payload.model_name, payload.weights_url)
    return {"status": "reloaded", "model": payload.model_name}
