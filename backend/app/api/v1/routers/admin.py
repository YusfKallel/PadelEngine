"""Admin endpoints — system health, GPU status, queue, cache, audit logs."""
from __future__ import annotations

from fastapi import APIRouter, Query

from app.core.dependencies import DB, Redis, SuperAdmin

router = APIRouter()


@router.get("/system-health")
async def get_system_health(admin: SuperAdmin, db: DB, redis: Redis) -> dict:
    # DB
    try:
        await db.user.count()
        db_status = "healthy"
    except Exception as exc:
        db_status = f"unhealthy: {exc}"

    # Redis
    try:
        await redis.client.ping()
        redis_status = "healthy"
    except Exception as exc:
        redis_status = f"unhealthy: {exc}"

    return {
        "api": "healthy",
        "database": db_status,
        "redis": redis_status,
        "version": "1.0.0",
    }


@router.get("/gpu-status")
async def get_gpu_status(admin: SuperAdmin) -> dict:
    try:
        import torch
        if torch.cuda.is_available():
            devices = []
            for i in range(torch.cuda.device_count()):
                props = torch.cuda.get_device_properties(i)
                mem = torch.cuda.memory_stats(i)
                devices.append({
                    "id": i,
                    "name": props.name,
                    "total_memory_gb": round(props.total_memory / 1e9, 2),
                    "allocated_memory_gb": round(torch.cuda.memory_allocated(i) / 1e9, 2),
                    "free_memory_gb": round(
                        (props.total_memory - torch.cuda.memory_allocated(i)) / 1e9, 2
                    ),
                })
            return {"gpu_available": True, "device_count": len(devices), "devices": devices}
        return {"gpu_available": False, "device_count": 0}
    except ImportError:
        return {"gpu_available": False, "error": "PyTorch not installed"}


@router.get("/processing-queue")
async def get_processing_queue(admin: SuperAdmin, db: DB) -> dict:
    queued = await db.cvprocessingjob.count(where={"status": "QUEUED"})
    running = await db.cvprocessingjob.count(where={"status": "RUNNING"})
    failed = await db.cvprocessingjob.count(where={"status": "FAILED"})
    completed_today = await db.cvprocessingjob.count(
        where={
            "status": "COMPLETED",
            "completedAt": {
                "gte": __import__("datetime").datetime.now(__import__("datetime").UTC).replace(
                    hour=0, minute=0, second=0
                )
            },
        }
    )
    recent_jobs = await db.cvprocessingjob.find_many(
        order={"createdAt": "desc"},
        take=10,
        include={"match": True},
    )
    return {
        "queued": queued,
        "running": running,
        "failed": failed,
        "completed_today": completed_today,
        "recent_jobs": recent_jobs,
    }


@router.post("/clear-cache")
async def clear_cache(admin: SuperAdmin, redis: Redis, pattern: str = "*") -> dict:
    keys = await redis.client.keys(pattern)
    if keys:
        await redis.client.delete(*keys)
    return {"cleared_keys": len(keys)}


@router.get("/audit-logs")
async def get_audit_logs(
    admin: SuperAdmin,
    db: DB,
    user_id: str | None = Query(None),
    club_id: str | None = Query(None),
    action: str | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=200),
) -> dict:
    where: dict = {}
    if user_id:
        where["userId"] = user_id
    if club_id:
        where["clubId"] = club_id
    if action:
        where["action"] = {"contains": action, "mode": "insensitive"}
    skip = (page - 1) * per_page
    logs = await db.auditlog.find_many(
        where=where, skip=skip, take=per_page, order={"createdAt": "desc"}
    )
    total = await db.auditlog.count(where=where)
    return {"data": logs, "total": total, "page": page}
