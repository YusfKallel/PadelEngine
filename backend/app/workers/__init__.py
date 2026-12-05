"""Workers package - Celery tasks for distributed processing."""
from app.workers.celery_app import celery_app, CELERY_AVAILABLE, fallback_worker
from app.workers.tasks import (
    process_cv_pipeline,
    process_io_task,
    cleanup_old_jobs,
    health_check,
)

__all__ = [
    "celery_app",
    "CELERY_AVAILABLE",
    "fallback_worker",
    "process_cv_pipeline",
    "process_io_task",
    "cleanup_old_jobs",
    "health_check",
]
