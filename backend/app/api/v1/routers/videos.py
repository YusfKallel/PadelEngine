"""Video ingestion, RTMP/YouTube webhooks, and transcode status endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, BackgroundTasks
from pydantic import BaseModel

from app.core.dependencies import CurrentUser, DB

router = APIRouter()


class RTMPWebhookPayload(BaseModel):
    app: str
    name: str  # stream key
    addr: str
    tcUrl: str | None = None


class YouTubeWebhookPayload(BaseModel):
    hub_topic: str
    hub_challenge: str | None = None
    video_id: str | None = None


@router.post("/ingest-rtmp")
async def ingest_rtmp(payload: RTMPWebhookPayload, background_tasks: BackgroundTasks, db: DB) -> dict:
    """Called by RTMP server (e.g. nginx-rtmp) when a stream starts."""
    match = await db.match.find_first(where={"rtmpKey": payload.name, "status": "SCHEDULED"})
    if not match:
        raise HTTPException(status_code=404, detail="No scheduled match for this stream key")

    await db.match.update(where={"id": match.id}, data={"status": "LIVE"})
    stream_url = f"{payload.tcUrl}/{payload.name}" if payload.tcUrl else payload.name
    await db.videostream.upsert(
        where={"matchId": match.id},
        data={
            "create": {"matchId": match.id, "streamUrl": stream_url, "isLive": True},
            "update": {"isLive": True, "streamUrl": stream_url},
        },
    )
    # Trigger live CV pipeline locally
    from app.services.background_tasks import BackgroundTasksService
    background_tasks.add_task(BackgroundTasksService.run_live_cv_pipeline, match.id, stream_url)
    return {"status": "streaming", "match_id": match.id}


@router.post("/youtube-webhook")
async def youtube_webhook(payload: YouTubeWebhookPayload, background_tasks: BackgroundTasks, db: DB) -> dict:
    """YouTube Live PubSubHubbub callback."""
    if payload.hub_challenge:
        # Verification challenge
        return {"hub.challenge": payload.hub_challenge}
    if not payload.video_id:
        raise HTTPException(status_code=400, detail="No video_id in payload")
    video_url = f"https://www.youtube.com/watch?v={payload.video_id}"
    match = await db.match.find_first(where={"videoUrl": video_url})
    if match:
        from app.cv.local_runner import LocalCVRunner
        background_tasks.add_task(LocalCVRunner.process_match, match.id, "")
    return {"status": "processed"}


@router.get("/{video_id}/transcode-status")
async def get_transcode_status(video_id: str, current_user: CurrentUser, db: DB) -> dict:
    job = await db.cvprocessingjob.find_first(where={"matchId": video_id})
    if not job:
        raise HTTPException(status_code=404, detail="No processing job found")
    return {
        "job_id": job.id,
        "status": job.status,
        "progress": job.progressPercentage,
        "current_stage": job.currentStage,
    }


@router.post("/{video_id}/extract-frames")
async def extract_frames(
    video_id: str, background_tasks: BackgroundTasks, current_user: CurrentUser, db: DB, fps: int = 30
) -> dict:
    from app.services.background_tasks import BackgroundTasksService
    background_tasks.add_task(BackgroundTasksService.extract_frames, video_id, fps)
    return {"status": "queued_locally"}


@router.get("/{video_id}/download/{quality}")
async def get_download_url(
    video_id: str, quality: str, current_user: CurrentUser, db: DB
) -> dict:
    """Generate a presigned MinIO download URL."""
    from app.services.storage_service import StorageService
    storage = StorageService()
    key = f"matches/{video_id}/output_{quality}.mp4"
    url = await storage.get_presigned_url("videos", key, expires_seconds=3600)
    return {"download_url": url, "quality": quality, "expires_in": 3600}
