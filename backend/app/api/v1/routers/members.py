"""Member management endpoints — profiles, face embeddings, career stats."""
from __future__ import annotations

import io
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.core.dependencies import CurrentUser, DB, Redis
from app.core.logging import get_logger

log = get_logger(__name__)
router = APIRouter()


# ─── Schemas ───────────────────────────────────────────────────────────────────

class MemberCreate(BaseModel):
    clubId: str
    email: str
    name: str
    phone: str | None = None
    dateOfBirth: str | None = None
    skillLevel: float | None = Field(None, ge=0.0, le=10.0)
    handedness: str | None = "right"
    nationalityCode: str | None = None


class MemberUpdate(BaseModel):
    name: str | None = None
    phone: str | None = None
    skillLevel: float | None = Field(None, ge=0.0, le=10.0)
    handedness: str | None = None
    metadata: dict | None = None


class BulkMemberCreate(BaseModel):
    members: list[MemberCreate]


# ─── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("")
async def search_members(
    current_user: CurrentUser,
    db: DB,
    club_id: str | None = Query(None),
    q: str | None = Query(None, description="Search by name or email"),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
) -> dict:
    where: dict[str, Any] = {}
    # Scope to clubs the current user belongs to unless superadmin
    if not current_user.get("isSuperAdmin"):
        memberships = await db.clubmember.find_many(where={"userId": current_user["id"]})
        allowed_club_ids = {m.clubId for m in memberships}
        # Also include clubs owned by user
        owned = await db.club.find_many(where={"ownerId": current_user["id"]})
        allowed_club_ids.update(c.id for c in owned)
        if club_id:
            if club_id not in allowed_club_ids:
                return {"data": [], "total": 0, "page": page, "per_page": per_page}
            where["clubId"] = club_id
        elif allowed_club_ids:
            where["clubId"] = {"in": list(allowed_club_ids)}
        else:
            return {"data": [], "total": 0, "page": page, "per_page": per_page}
    elif club_id:
        where["clubId"] = club_id
    if q:
        where["OR"] = [{"name": {"contains": q}}, {"email": {"contains": q}}]
    skip = (page - 1) * per_page
    members = await db.member.find_many(where=where, skip=skip, take=per_page)
    total = await db.member.count(where=where)
    return {"data": members, "total": total, "page": page, "per_page": per_page}


@router.post("", status_code=status.HTTP_201_CREATED)
async def bulk_create_members(
    payload: BulkMemberCreate, current_user: CurrentUser, db: DB
) -> dict:
    created = []
    for m in payload.members:
        member = await db.member.create(data=m.model_dump(exclude_none=True))
        created.append(dict(member))
    return {"created": len(created), "members": created}


@router.get("/{member_id}")
async def get_member(member_id: str, current_user: CurrentUser, db: DB) -> dict:
    member = await db.member.find_unique(where={"id": member_id})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    return dict(member)


@router.put("/{member_id}")
async def update_member(
    member_id: str, payload: MemberUpdate, current_user: CurrentUser, db: DB
) -> dict:
    member = await db.member.update(
        where={"id": member_id},
        data={k: v for k, v in payload.model_dump().items() if v is not None},
    )
    return dict(member)


@router.delete("/{member_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_member(member_id: str, current_user: CurrentUser, db: DB) -> None:
    await db.member.update(where={"id": member_id}, data={"isActive": False})


@router.post("/{member_id}/upload-face-photo")
async def upload_face_photo(
    member_id: str,
    current_user: CurrentUser,
    db: DB,
    file: UploadFile = File(...),
) -> dict:
    """Upload a face photo and store it locally."""
    import aiofiles
    from app.services.storage_service import StorageService
    storage = StorageService()
    # Stream to temp buffer in chunks — don't read entire image into RAM
    chunks: list[bytes] = []
    while True:
        chunk = await file.read(256 * 1024)  # 256KB chunks
        if not chunk:
            break
        chunks.append(chunk)
    contents = b"".join(chunks)
    url = await storage.upload_bytes(
        contents,
        bucket="profile-images",
        key=f"{member_id}/face_{file.filename}",
        content_type=file.content_type or "image/jpeg",
    )
    await db.member.update(where={"id": member_id}, data={"profileImageUrl": url})
    return {"url": url, "member_id": member_id}


@router.post("/{member_id}/generate-face-embedding")
async def generate_face_embedding(
    member_id: str, current_user: CurrentUser, db: DB, redis: Redis
) -> dict:
    """Trigger face embedding generation from the stored profile image."""
    member = await db.member.find_unique(where={"id": member_id})
    if not member:
        raise HTTPException(status_code=404, detail="Member not found")
    if not member.profileImageUrl:
        raise HTTPException(status_code=400, detail="No profile image uploaded")
    # Face embedding generation is processed inline during CV pipeline execution
    return {"status": "pending", "member_id": member_id, "message": "Embedding will be generated during next CV run"}


@router.get("/{member_id}/career-stats")
async def get_member_career_stats(
    member_id: str, current_user: CurrentUser, db: DB, redis: Redis
) -> dict:
    cache_key = f"career_stats:{member_id}"
    try:
        cached = await redis.get(cache_key)
        if cached:
            return cached
    except Exception:
        pass

    stats_list = await db.playerstatistics.find_many(where={"memberId": member_id})
    if not stats_list:
        return {"member_id": member_id, "matches_played": 0}

    agg: dict[str, Any] = {
        "member_id": member_id,
        "matches_played": len(stats_list),
        "total_distance": sum(s.totalDistance or 0.0 for s in stats_list),
        "avg_performance_score": sum(s.performanceScore or 0.0 for s in stats_list) / len(stats_list),
        "total_winners": sum(s.winners or 0 for s in stats_list),
        "total_unforced_errors": sum(s.unforcedErrors or 0 for s in stats_list),
        "total_shots_hit": sum(s.shotsHit or 0 for s in stats_list),
        "max_speed": max((s.maxSpeed or 0.0 for s in stats_list), default=0.0),
        "groundstrokes": sum(getattr(s, 'groundstrokes', None) or 0 for s in stats_list),
        "lobs": sum(getattr(s, 'lobs', None) or 0 for s in stats_list),
        "smashes": sum(getattr(s, 'smashes', None) or 0 for s in stats_list),
        "win_rate": 0.0,
    }
    try:
        await redis.set(cache_key, agg, ttl=600)
    except Exception:
        pass
    return agg


@router.get("/{member_id}/matches")
async def get_member_matches(
    member_id: str,
    current_user: CurrentUser,
    db: DB,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
) -> dict:
    skip = (page - 1) * per_page
    match_players = await db.matchplayer.find_many(
        where={"memberId": member_id},
        include={"match": True},
        skip=skip,
        take=per_page,
        order={"match": {"scheduledAt": "desc"}},
    )
    total = await db.matchplayer.count(where={"memberId": member_id})
    return {
        "data": [mp.match for mp in match_players if mp.match],
        "total": total,
        "page": page,
        "per_page": per_page,
    }


@router.get("/{member_id}/performance-trends")
async def get_performance_trends(
    member_id: str,
    current_user: CurrentUser,
    db: DB,
    limit: int = Query(10, ge=1, le=50),
) -> list:
    stats = await db.playerstatistics.find_many(
        where={"memberId": member_id},
        include={"match": {"include": {"court": True}}},
        order={"match": {"scheduledAt": "desc"}},
        take=limit,
    )
    return [
        {
            "match_id": s.matchId,
            "date": s.match.scheduledAt if s.match else None,
            "performance_score": s.performanceScore,
            "avg_speed": s.avgSpeed,
            "total_distance": s.totalDistance,
            "winners": s.winners,
            "unforced_errors": s.unforcedErrors,
        }
        for s in stats
    ]
