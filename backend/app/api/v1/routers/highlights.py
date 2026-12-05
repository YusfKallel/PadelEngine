"""Highlights generation and delivery endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, BackgroundTasks
from pydantic import BaseModel

from app.core.dependencies import CurrentUser, DB

router = APIRouter()


class GenerateHighlightsRequest(BaseModel):
    highlight_types: list[str] | None = None  # None = all types
    min_rally_shots: int = 5


@router.get("/matches/{match_id}/highlights")
async def get_match_highlights(
    match_id: str,
    current_user: CurrentUser,
    db: DB,
    highlight_type: str | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
) -> dict:
    where: dict = {"matchId": match_id}
    if highlight_type:
        where["highlightType"] = highlight_type
    skip = (page - 1) * per_page
    highlights = await db.highlight.find_many(
        where=where,
        include={"players": {"include": {"member": True}}},
        skip=skip,
        take=per_page,
        order={"durationMs": "desc"},
    )
    total = await db.highlight.count(where=where)
    return {"data": highlights, "total": total, "page": page}


@router.post("/matches/{match_id}/highlights/generate")
async def generate_highlights(
    match_id: str,
    payload: GenerateHighlightsRequest,
    background_tasks: BackgroundTasks,
    current_user: CurrentUser,
    db: DB,
) -> dict:
    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    if match.status not in ("COMPLETED", "PROCESSING"):
        raise HTTPException(
            status_code=400,
            detail="Match must be completed or processing before generating highlights",
        )
    
    from app.services.background_tasks import BackgroundTasksService
    background_tasks.add_task(
        BackgroundTasksService.generate_highlights,
        match_id, payload.highlight_types, payload.min_rally_shots
    )
    return {"status": "queued_locally", "match_id": match_id}


@router.get("/highlights/{highlight_id}/video")
async def get_highlight_video(highlight_id: str, current_user: CurrentUser, db: DB) -> dict:
    highlight = await db.highlight.find_unique(where={"id": highlight_id})
    if not highlight:
        raise HTTPException(status_code=404, detail="Highlight not found")
    if not highlight.videoClipUrl:
        raise HTTPException(status_code=404, detail="Video clip not yet available")

    # Increment view count
    await db.highlight.update(
        where={"id": highlight_id},
        data={"viewCount": {"increment": 1}},
    )
    return {
        "highlight_id": highlight_id,
        "video_url": highlight.videoClipUrl,
        "thumbnail_url": highlight.thumbnailUrl,
        "duration_ms": highlight.durationMs,
        "highlight_type": highlight.highlightType,
    }


@router.post("/highlights/{highlight_id}/share")
async def share_highlight(highlight_id: str, current_user: CurrentUser, db: DB) -> dict:
    highlight = await db.highlight.find_unique(where={"id": highlight_id})
    if not highlight:
        raise HTTPException(status_code=404, detail="Highlight not found")
    await db.highlight.update(where={"id": highlight_id}, data={"isPublic": True})
    share_url = f"https://padelengine.app/highlights/{highlight.shareToken}"
    return {"share_url": share_url, "share_token": highlight.shareToken}


@router.get("/members/{member_id}/highlights")
async def get_member_highlights(
    member_id: str,
    current_user: CurrentUser,
    db: DB,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
) -> dict:
    skip = (page - 1) * per_page
    hl_players = await db.highlightplayer.find_many(
        where={"memberId": member_id},
        include={"highlight": True},
        skip=skip,
        take=per_page,
    )
    total = await db.highlightplayer.count(where={"memberId": member_id})
    return {
        "data": [hp.highlight for hp in hl_players if hp.highlight],
        "total": total,
        "page": page,
    }
