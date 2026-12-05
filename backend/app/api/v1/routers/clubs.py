"""Club management endpoints."""
from __future__ import annotations

from datetime import timezone, datetime, timedelta
UTC = timezone.utc

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.core.dependencies import CurrentUser, DB, Redis

router = APIRouter()


# ─── Schemas ───────────────────────────────────────────────────────────────────

class ClubCreate(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    slug: str = Field(min_length=2, max_length=80, pattern=r"^[a-z0-9-]+$")
    description: str | None = None
    location: str
    country: str = "ES"
    timezone: str = "Europe/Madrid"


class ClubUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    location: str | None = None
    timezone: str | None = None
    settings: dict | None = None


class InviteMemberRequest(BaseModel):
    email: str
    role: str = "PLAYER"


# ─── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("")
async def list_clubs(current_user: CurrentUser, db: DB) -> list:
    # Get clubs through memberships
    memberships = await db.clubmember.find_many(
        where={"userId": current_user["id"]},
        include={"club": True},
    )
    club_ids = set()
    clubs = []
    for m in memberships:
        if m.club and m.club.id not in club_ids:
            clubs.append(m.club)
            club_ids.add(m.club.id)
    # Also include owned clubs not yet in memberships
    owned = await db.club.find_many(where={"ownerId": current_user["id"]})
    for c in owned:
        if c.id not in club_ids:
            clubs.append(c)
            club_ids.add(c.id)
    return clubs


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_club(payload: ClubCreate, current_user: CurrentUser, db: DB) -> dict:
    existing = await db.club.find_unique(where={"slug": payload.slug})
    if existing:
        raise HTTPException(status_code=409, detail="Club slug already taken")
    club = await db.club.create(
        data={
            **payload.model_dump(),
            "ownerId": current_user["id"],
        }
    )
    # Auto-add owner as ADMIN
    await db.clubmember.create(
        data={"clubId": club.id, "userId": current_user["id"], "role": "ADMIN"}
    )
    return dict(club)


@router.get("/{club_id}")
async def get_club(club_id: str, current_user: CurrentUser, db: DB) -> dict:
    club = await db.club.find_unique(where={"id": club_id})
    if not club:
        raise HTTPException(status_code=404, detail="Club not found")
    return dict(club)


@router.put("")
async def update_club_no_id(payload: ClubUpdate, current_user: CurrentUser, db: DB) -> dict:
    """Update first owned club (frontend calls PUT /clubs without ID)."""
    club = await db.club.find_first(where={"ownerId": current_user["id"]})
    if not club:
        raise HTTPException(status_code=404, detail="No club found for this user")
    updated = await db.club.update(
        where={"id": club.id},
        data={k: v for k, v in payload.model_dump().items() if v is not None},
    )
    return dict(updated)


@router.put("/{club_id}")
async def update_club(
    club_id: str, payload: ClubUpdate, current_user: CurrentUser, db: DB
) -> dict:
    club = await db.club.update(
        where={"id": club_id},
        data={k: v for k, v in payload.model_dump().items() if v is not None},
    )
    return dict(club)


@router.delete("/{club_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_club(club_id: str, current_user: CurrentUser, db: DB) -> None:
    club = await db.club.find_unique(where={"id": club_id})
    if not club or club.ownerId != current_user["id"]:
        raise HTTPException(status_code=403, detail="Only the club owner can delete this club")
    await db.club.delete(where={"id": club_id})


@router.post("/{club_id}/invite-member", status_code=status.HTTP_201_CREATED)
async def invite_member(
    club_id: str, payload: InviteMemberRequest, current_user: CurrentUser, db: DB
) -> dict:
    token = __import__("secrets").token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(days=7)
    invitation = await db.invitation.create(
        data={
            "clubId": club_id,
            "email": payload.email,
            "role": payload.role,
            "token": token,
            "expiresAt": expires,
        }
    )
    # TODO: send invitation email
    return {"message": "Invitation sent", "token": token, "expiresAt": expires}


@router.get("/{club_id}/members")
async def get_club_members(
    club_id: str,
    current_user: CurrentUser,
    db: DB,
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
) -> dict:
    skip = (page - 1) * per_page
    memberships = await db.clubmember.find_many(
        where={"clubId": club_id},
        include={"user": True},
        skip=skip,
        take=per_page,
    )
    total = await db.clubmember.count(where={"clubId": club_id})
    return {"data": memberships, "total": total, "page": page, "per_page": per_page}


@router.get("/{club_id}/stats/overview")
async def get_club_stats(club_id: str, current_user: CurrentUser, db: DB, redis: Redis) -> dict:
    cache_key = f"club_stats:{club_id}"
    try:
        cached = await redis.get(cache_key)
        if cached:
            return cached
    except Exception:
        pass

    courts_count = await db.court.count(where={"clubId": club_id})
    members_count = await db.clubmember.count(where={"clubId": club_id})
    matches_total = await db.match.count(where={"clubId": club_id})
    matches_this_month = await db.match.count(
        where={
            "clubId": club_id,
            "scheduledAt": {"gte": datetime.now(UTC).replace(day=1)},
        }
    )

    stats = {
        "courts": courts_count,
        "members": members_count,
        "matches_total": matches_total,
        "matches_this_month": matches_this_month,
    }
    try:
        await redis.set(cache_key, stats, ttl=300)
    except Exception:
        pass
    return stats
