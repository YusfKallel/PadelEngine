"""Celery application configuration for distributed CV pipeline processing."""
from __future__ import annotations

import os
from typing import Any

from celery import Celery
from celery.schedules import crontab

from app.core.config import get_settings

settings = get_settings()

# Celery configuration
CELERY_BROKER_URL = os.getenv("CELERY_BROKER_URL", "amqp://guest:guest@localhost:5672//")
CELERY_RESULT_BACKEND = os.getenv("CELERY_RESULT_BACKEND", "redis://localhost:6379/1")

celery_app = Celery(
    "padelengine",
    broker=CELERY_BROKER_URL,
    backend=CELERY_RESULT_BACKEND,
    include=[
        "app.workers.tasks",
    ],
)

# Optimize Celery for CV workloads
celery_app.conf.update(
    # Task serialization
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    
    # Worker optimization
    worker_prefetch_multiplier=1,  # Process one task at a time per worker
    worker_max_tasks_per_child=50,  # Restart worker after 50 tasks to prevent memory leaks
    worker_send_task_events=True,
    task_send_sent_event=True,
    
    # Task routing
    task_routes={
        "app.workers.tasks.process_cv_pipeline": {"queue": "cv_pipeline"},
        "app.workers.tasks.process_io_task": {"queue": "io_tasks"},
    },
    
    # Rate limiting
    task_default_rate_limit="10/m",  # Max 10 tasks per minute per worker
    
    # Retries
    task_acks_late=True,
    task_reject_on_worker_or_lost=True,
    task_default_retry_delay=60,
    task_max_retries=3,
    
    # Result expiration
    result_expires=3600,  # Results expire after 1 hour
    
    # Scheduled tasks
    beat_schedule={
        "cleanup-old-jobs": {
            "task": "app.workers.tasks.cleanup_old_jobs",
            "schedule": crontab(hour=3, minute=0),  # Daily at 3 AM
        },
        "health-check": {
            "task": "app.workers.tasks.health_check",
            "schedule": 60.0,  # Every minute
        },
    },
)


# Graceful fallback if RabbitMQ/Redis unavailable
class FallbackWorker:
    """In-memory task execution fallback when Celery broker is unavailable."""
    
    def __init__(self):
        self._tasks: dict[str, Any] = {}
        self._results: dict[str, Any] = {}
    
    def register_task(self, name: str, func: Any) -> None:
        self._tasks[name] = func
    
    async def execute(self, name: str, *args: Any, **kwargs: Any) -> Any:
        if name in self._tasks:
            result = await self._tasks[name](*args, **kwargs)
            self._results[name] = result
            return result
        raise ValueError(f"Task {name} not registered")


fallback_worker = FallbackWorker()


def is_celery_available(queue: str = "cv_pipeline") -> bool:
    """True when a worker is actually listening on ``queue``.

    A reachable broker is not enough: without a worker the job would sit in the
    queue forever. (The old check also could never succeed inside the API
    server, because it started an event loop within a running one.)
    Blocking for up to ~2 s; call it from a thread in async code.
    """
    try:
        with celery_app.connection_for_read(connect_timeout=1) as conn:
            conn.ensure_connection(max_retries=0, timeout=1)
        queues = celery_app.control.inspect(timeout=1.0).active_queues() or {}
        return any(q.get("name") == queue for qs in queues.values() for q in qs)
    except Exception:  # noqa: BLE001
        return False


# Kept for importers; the answer can change at run time, so prefer the function.
CELERY_AVAILABLE = False
