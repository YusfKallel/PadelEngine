"""Celery tasks for CV pipeline and IO operations."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
UTC = timezone.utc
from typing import Any

from loguru import logger

from app.workers.celery_app import celery_app, CELERY_AVAILABLE


@celery_app.task(
    bind=True,
    name="app.workers.tasks.process_cv_pipeline",
    queue="cv_pipeline",
    max_retries=3,
    default_retry_delay=60,
)
def process_cv_pipeline(
    self,
    match_id: str,
    job_id: str,
    stages: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Celery task for processing CV pipeline.
    
    This task runs the 9-stage CV pipeline asynchronously and reports progress.
    """
    try:
        # Run async pipeline in event loop
        from app.cv.pipeline_orchestrator import PipelineOrchestrator
        from app.core.database import db_client
        
        async def _run_pipeline():
            await db_client.connect()
            db = db_client.client
            
            # Update job status to RUNNING
            await db.cvprocessingjob.update(
                where={"id": job_id},
                data={"status": "RUNNING", "startedAt": datetime.now(UTC)},
            )
            
            orchestrator = PipelineOrchestrator(match_id, job_id, config or {})
            
            async def progress_callback(stage: str, pct: float, result: Any) -> None:
                await db.cvprocessingjob.update(
                    where={"id": job_id},
                    data={
                        "currentStage": stage,
                        "progressPercentage": pct,
                    },
                )
                # Publish progress to Redis for WebSocket subscribers
                from app.core.redis_client import redis_manager
                await redis_manager.connect()
                await redis_manager.publish(
                    f"match:{match_id}:stats",
                    {"type": "cv_progress", "stage": stage, "progress": pct},
                )
            
            try:
                pipeline_result = await orchestrator.run(
                    stages=stages,
                    progress_callback=progress_callback,
                )
                
                # Mark job as completed
                await db.cvprocessingjob.update(
                    where={"id": job_id},
                    data={
                        "status": "COMPLETED",
                        "progressPercentage": 100.0,
                        "completedAt": datetime.now(UTC),
                    },
                )
                await db.match.update(
                    where={"id": match_id},
                    data={"status": "COMPLETED"},
                )
                
                # Publish completion event
                from app.core.redis_client import redis_manager
                await redis_manager.publish(
                    f"match:{match_id}:stats",
                    {"type": "cv_completed", "match_id": match_id},
                )
                
                return {"status": "completed", "match_id": match_id, **pipeline_result}
                
            except Exception as e:
                logger.error(f"CV pipeline failed: match={match_id}, error={e}")
                await db.cvprocessingjob.update(
                    where={"id": job_id},
                    data={
                        "status": "FAILED",
                        "errorMessage": str(e),
                        "completedAt": datetime.now(UTC),
                    },
                )
                raise
            finally:
                await db_client.disconnect()
        
        return asyncio.run(_run_pipeline())
        
    except Exception as exc:
        logger.error(f"Celery task failed: match={match_id}, error={exc}")
        # Retry with exponential backoff
        raise self.retry(exc=exc, countdown=min(60 * (2 ** self.request.retries), 600))


@celery_app.task(
    bind=True,
    name="app.workers.tasks.process_io_task",
    queue="io_tasks",
    max_retries=3,
)
def process_io_task(
    self,
    task_type: str,
    **kwargs: Any,
) -> Any:
    """
    Celery task for IO-bound operations (uploads, downloads, transcoding).
    """
    try:
        from app.services.storage_service import StorageService
        storage = StorageService()
        
        if task_type == "upload_video":
            return asyncio.run(_upload_video(storage, kwargs))
        elif task_type == "download_video":
            return asyncio.run(_download_video(storage, kwargs))
        elif task_type == "generate_thumbnail":
            return asyncio.run(_generate_thumbnail(storage, kwargs))
        elif task_type == "transcode_video":
            return asyncio.run(_transcode_video(kwargs))
        else:
            raise ValueError(f"Unknown task type: {task_type}")
            
    except Exception as exc:
        logger.error(f"IO task failed: type={task_type}, error={exc}")
        raise self.retry(exc=exc, countdown=30)


async def _upload_video(storage: StorageService, kwargs: dict) -> str:
    """Upload video file to storage."""
    data = kwargs.get("data")
    bucket = kwargs.get("bucket", "videos")
    key = kwargs.get("key")
    content_type = kwargs.get("content_type", "video/mp4")
    
    url = await storage.upload_bytes(data, bucket, key, content_type)
    logger.info(f"Video uploaded: {url}")
    return url


async def _download_video(storage: StorageService, kwargs: dict) -> str:
    """Download video from storage."""
    bucket = kwargs.get("bucket", "videos")
    key = kwargs.get("key")
    dest_path = kwargs.get("dest_path")
    
    await storage.download_file(bucket, key, dest_path)
    logger.info(f"Video downloaded to: {dest_path}")
    return dest_path


async def _generate_thumbnail(storage: StorageService, kwargs: dict) -> str:
    """Generate thumbnail from video."""
    import ffmpeg
    
    video_path = kwargs.get("video_path")
    output_path = kwargs.get("output_path")
    timestamp = kwargs.get("timestamp", "00:00:01")
    
    await asyncio.create_subprocess_exec(
        "ffmpeg", "-y",
        "-ss", timestamp,
        "-i", video_path,
        "-frames:v", "1",
        "-q:v", "2",
        output_path,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    
    # Upload thumbnail
    bucket = kwargs.get("bucket", "thumbnails")
    key = kwargs.get("key")
    url = await storage.upload_file(bucket, key, output_path)
    return url


async def _transcode_video(kwargs: dict) -> str:
    """Transcode video to multiple quality levels."""
    import ffmpeg
    
    input_path = kwargs.get("input_path")
    output_path = kwargs.get("output_path")
    quality = kwargs.get("quality", "720p")
    
    quality_settings = {
        "1080p": {"crf": "18", "maxrate": "5000k", "bufsize": "10000k"},
        "720p": {"crf": "23", "maxrate": "2500k", "bufsize": "5000k"},
        "480p": {"crf": "28", "maxrate": "1000k", "bufsize": "2000k"},
    }
    
    settings = quality_settings.get(quality, quality_settings["720p"])
    
    process = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y",
        "-i", input_path,
        "-c:v", "libx264",
        "-crf", settings["crf"],
        "-maxrate", settings["maxrate"],
        "-bufsize", settings["bufsize"],
        "-c:a", "aac",
        "-b:a", "128k",
        output_path,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    
    await process.communicate()
    
    if process.returncode != 0:
        raise RuntimeError(f"Transcoding failed: {quality}")
    
    return output_path


@celery_app.task(
    name="app.workers.tasks.cleanup_old_jobs",
    queue="io_tasks",
)
def cleanup_old_jobs() -> dict[str, int]:
    """
    Scheduled task to clean up old CV processing jobs.
    
    Removes jobs older than 30 days that are in COMPLETED or FAILED state.
    """
    from app.core.database import db_client
    
    async def _cleanup():
        await db_client.connect()
        db = db_client.client
        
        cutoff = datetime.now(UTC) - timedelta(days=30)
        
        # Find old jobs
        old_jobs = await db.cvprocessingjob.find_many(
            where={
                "status": {"in": ["COMPLETED", "FAILED", "CANCELLED"]},
                "createdAt": {"lt": cutoff},
            },
            take=100,
        )
        
        # Delete old jobs
        deleted_count = 0
        for job in old_jobs:
            await db.cvprocessingjob.delete(where={"id": job.id})
            deleted_count += 1
        
        await db_client.disconnect()
        
        logger.info(f"Cleaned up {deleted_count} old CV jobs")
        return {"deleted_jobs": deleted_count}
    
    return asyncio.run(_cleanup())


@celery_app.task(
    name="app.workers.tasks.health_check",
    queue="io_tasks",
)
def health_check() -> dict[str, Any]:
    """
    Scheduled health check task.
    
    Verifies database, Redis, and storage connectivity.
    """
    from app.core.database import db_client
    from app.core.redis_client import redis_manager
    from app.services.storage_service import StorageService
    
    async def _check():
        health = {
            "timestamp": datetime.now(UTC).isoformat(),
            "database": False,
            "redis": False,
            "storage": False,
        }
        
        # Check database
        try:
            await db_client.connect()
            db = db_client.client
            await db.user.count()
            await db_client.disconnect()
            health["database"] = True
        except Exception as e:
            logger.error(f"Database health check failed: {e}")
        
        # Check Redis
        try:
            await redis_manager.connect()
            await redis_manager.get("health_check")
            health["redis"] = True
        except Exception as e:
            logger.error(f"Redis health check failed: {e}")
        
        # Check storage
        try:
            storage = StorageService()
            # Verify storage directory is writable
            test_file = storage.base_dir / ".health_check"
            test_file.touch()
            test_file.unlink()
            health["storage"] = True
        except Exception as e:
            logger.error(f"Storage health check failed: {e}")
        
        # Publish health status
        if health["redis"]:
            await redis_manager.publish(
                "system:health",
                health,
            )
        
        return health
    
    return asyncio.run(_check())
