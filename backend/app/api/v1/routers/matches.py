"""Match lifecycle management endpoints."""
from __future__ import annotations

import secrets
from datetime import timezone, datetime
UTC = timezone.utc
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.core.dependencies import CurrentUser, DB, Redis

settings = get_settings()
router = APIRouter()


# ─── Schemas ───────────────────────────────────────────────────────────────────

class MatchCreate(BaseModel):
    courtId: str = Field(min_length=1, description="Court DB ID — must not be empty")
    title: str | None = None
    scheduledAt: datetime
    videoSourceType: str = "UPLOAD"
    videoUrl: str | None = None
    metadata: dict = {}


class MatchUpdate(BaseModel):
    title: str | None = None
    scheduledAt: datetime | None = None
    metadata: dict | None = None
    # Allow direct score/status updates
    scoreTeam1: int | None = None
    scoreTeam2: int | None = None
    status: str | None = None
    duration: int | None = None


class AddPlayerRequest(BaseModel):
    memberId: str
    teamNumber: int = Field(ge=1, le=2)
    position: str | None = None
    isSubstitute: bool = False


# ─── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("/clubs/{club_id}/matches")
async def list_matches(
    club_id: str,
    current_user: CurrentUser,
    db: DB,
    status_filter: str | None = Query(None, alias="status"),
    court_id: str | None = Query(None),
    date_from: str | None = Query(None),
    date_to: str | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(20, ge=1, le=100),
) -> dict:
    where: dict[str, Any] = {"clubId": club_id}
    if status_filter:
        where["status"] = status_filter
    if court_id:
        where["courtId"] = court_id
    if date_from:
        where.setdefault("scheduledAt", {})["gte"] = datetime.fromisoformat(date_from).replace(tzinfo=UTC)
    if date_to:
        where.setdefault("scheduledAt", {})["lte"] = datetime.fromisoformat(date_to).replace(tzinfo=UTC)

    skip = (page - 1) * per_page
    import json as _json
    matches = await db.match.find_many(
        where=where,
        include={"court": True, "players": {"include": {"member": True}}},
        skip=skip,
        take=per_page,
        order={"scheduledAt": "desc"},
    )
    total = await db.match.count(where=where)
    # Parse metadata JSON strings so frontend transformMatch() gets a dict not a string
    parsed = []
    for m in matches:
        d = dict(m)
        if isinstance(d.get("metadata"), str):
            try:
                d["metadata"] = _json.loads(d["metadata"])
            except Exception:
                d["metadata"] = {}
        parsed.append(d)
    return {"data": parsed, "total": total, "page": page}


@router.post("/clubs/{club_id}/matches", status_code=status.HTTP_201_CREATED)
async def create_match(
    club_id: str, payload: MatchCreate, current_user: CurrentUser, db: DB
) -> dict:
    import json as _json
    court = await db.court.find_unique(where={"id": payload.courtId})
    if not court or court.clubId != club_id:
        raise HTTPException(status_code=404, detail="Court not found in this club")
    data = payload.model_dump()
    # Prisma stores metadata as a JSON String — must serialize the dict
    if "metadata" in data and isinstance(data["metadata"], dict):
        data["metadata"] = _json.dumps(data["metadata"])
    match = await db.match.create(data={"clubId": club_id, **data})
    # Parse metadata back so frontend transformMatch() gets a dict not a string
    d = dict(match)
    if isinstance(d.get("metadata"), str):
        try:
            d["metadata"] = _json.loads(d["metadata"])
        except Exception:
            d["metadata"] = {}
    return d


@router.get("/matches/{match_id}")
async def get_match(match_id: str, current_user: CurrentUser, db: DB) -> dict:
    import json as _json
    match = await db.match.find_unique(
        where={"id": match_id},
        include={
            "court": True,
            "players": {"include": {"member": True}},
            "cvJob": True,
            "videoStream": True,
        },
    )
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    d = dict(match)
    if isinstance(d.get("metadata"), str):
        try:
            d["metadata"] = _json.loads(d["metadata"])
        except Exception:
            d["metadata"] = {}
    return d


@router.put("/matches/{match_id}")
async def update_match(
    match_id: str, payload: MatchUpdate, current_user: CurrentUser, db: DB
) -> dict:
    import json as _json
    
    # FIX-013: Deep merge helper function
    def deep_merge(base: dict, override: dict) -> dict:
        """
        Deep merge two dictionaries.
        - Nested dicts are merged recursively
        - None values in override don't overwrite base
        - Lists are replaced, not merged
        """
        result = base.copy()
        for key, value in override.items():
            if value is None:
                continue  # Skip None values
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = deep_merge(result[key], value)
            else:
                result[key] = value
        return result
    
    data = {k: v for k, v in payload.model_dump().items() if v is not None}

    # Metadata: DEEP MERGE with existing rather than wholesale replace
    # This prevents a PUT with playerStats from erasing team1/team2 set by create
    if "metadata" in data and isinstance(data["metadata"], dict):
        existing = await db.match.find_unique(where={"id": match_id})
        if existing:
            existing_meta: dict = {}
            raw = dict(existing).get("metadata", "{}")
            if isinstance(raw, str):
                try: existing_meta = _json.loads(raw)
                except: existing_meta = {}
            elif isinstance(raw, dict):
                existing_meta = raw
            # FIX-013: Use deep merge instead of shallow merge
            merged = deep_merge(existing_meta, data["metadata"])
            data["metadata"] = _json.dumps(merged)
        else:
            data["metadata"] = _json.dumps(data["metadata"])
    elif "metadata" in data:
        del data["metadata"]  # skip None metadata

    if not data:
        # Nothing to update — return current record
        match = await db.match.find_unique(where={"id": match_id})
    else:
        match = await db.match.update(where={"id": match_id}, data=data)
    d = dict(match)
    if isinstance(d.get("metadata"), str):
        try:
            d["metadata"] = _json.loads(d["metadata"])
        except Exception:
            d["metadata"] = {}
    return d


@router.delete("/matches/{match_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_match(match_id: str, current_user: CurrentUser, db: DB) -> None:
    await db.match.delete(where={"id": match_id})


@router.post("/matches/{match_id}/start")
async def start_match(match_id: str, current_user: CurrentUser, db: DB, redis: Redis) -> dict:
    """Mark match as LIVE and trigger CV pipeline if video source is RTMP."""
    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    if match.status not in ("SCHEDULED",):
        raise HTTPException(status_code=409, detail=f"Cannot start match in status {match.status}")

    updated = await db.match.update(
        where={"id": match_id},
        data={"status": "LIVE", "startedAt": datetime.now(UTC)},
    )
    # Publish start event to Redis pub/sub for WebSocket subscribers
    await redis.publish(f"match:{match_id}:events", {"type": "match_started", "match_id": match_id})
    return dict(updated)


@router.post("/matches/{match_id}/end")
async def end_match(match_id: str, current_user: CurrentUser, db: DB, redis: Redis) -> dict:
    updated = await db.match.update(
        where={"id": match_id},
        data={"status": "PROCESSING", "endedAt": datetime.now(UTC)},
    )
    await redis.publish(f"match:{match_id}:events", {"type": "match_ended", "match_id": match_id})
    # Note: CV pipeline is triggered separately via POST /cv/{match_id}/process
    return {"status": "processing", "match_id": match_id}


@router.post("/matches/{match_id}/cancel")
async def cancel_match(match_id: str, current_user: CurrentUser, db: DB) -> dict:
    match = await db.match.update(
        where={"id": match_id},
        data={"status": "CANCELLED"},
    )
    return dict(match)


@router.post("/matches/{match_id}/upload-video")
async def upload_match_video(
    match_id: str,
    current_user: CurrentUser,
    db: DB,
    file: UploadFile = File(...),
) -> dict:
    """Multipart video upload → MinIO → trigger CV pipeline."""
    from app.services.storage_service import StorageService
    storage = StorageService()
    contents = await file.read()
    key = f"matches/{match_id}/{file.filename}"
    url = await storage.upload_bytes(contents, "videos", key, file.content_type or "video/mp4")

    await db.match.update(
        where={"id": match_id},
        data={"videoUrl": url, "videoSourceType": "UPLOAD"},
    )
    await db.videostream.upsert(
        where={"matchId": match_id},
        data={
            "create": {"matchId": match_id, "streamUrl": url, "filePath": key},
            "update": {"streamUrl": url, "filePath": key},
        },
    )
    # Note: CV processing triggered separately via POST /cv/{match_id}/process
    return {"message": "Video uploaded", "url": url}


@router.post("/matches/{match_id}/generate-rtmp-url")
async def generate_rtmp_url(match_id: str, current_user: CurrentUser, db: DB) -> dict:
    rtmp_key = secrets.token_urlsafe(16)
    await db.match.update(
        where={"id": match_id},
        data={"rtmpKey": rtmp_key, "videoSourceType": "RTMP"},
    )
    rtmp_url = f"{settings.RTMP_SERVER_URL}/{rtmp_key}"
    return {"rtmp_url": rtmp_url, "stream_key": rtmp_key}


@router.get("/matches/{match_id}/status")
async def get_match_status(match_id: str, current_user: CurrentUser, db: DB) -> dict:
    match = await db.match.find_unique(
        where={"id": match_id}, include={"cvJob": True}
    )
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    return {
        "match_id": match_id,
        "status": match.status,
        "cv_job": dict(match.cvJob) if match.cvJob else None,
    }


@router.post("/matches/{match_id}/players", status_code=status.HTTP_201_CREATED)
async def add_player_to_match(
    match_id: str, payload: AddPlayerRequest, current_user: CurrentUser, db: DB
) -> dict:
    player = await db.matchplayer.create(
        data={"matchId": match_id, **payload.model_dump()}
    )
    return dict(player)


@router.delete("/matches/{match_id}/players/{player_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def remove_player_from_match(
    match_id: str, player_id: str, current_user: CurrentUser, db: DB
) -> None:
    await db.matchplayer.delete_many(
        where={"matchId": match_id, "memberId": player_id}
    )


@router.post("/matches/{match_id}/assign-players")
async def assign_players_to_match(
    match_id: str,
    payload: dict[str, str],  # {"p0": "member_id_1", "p1": "member_id_2", ...}
    current_user: CurrentUser,
    db: DB,
) -> dict:
    """
    Save player-to-tracking-id mapping.

    Stores the mapping in Match.metadata.playerMapping so it is available
    to stage 8 analytics even before PlayerTracking rows exist (stage 4
    hasn't run yet when this is called from the frontend).
    Also attempts update_many on any existing PlayerTracking rows.
    """
    import json as _json
    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    # Persist mapping in metadata so stage 8 can use it regardless of timing
    existing_meta: dict = {}
    raw = dict(match).get("metadata", "{}")
    if isinstance(raw, str):
        try:
            existing_meta = _json.loads(raw)
        except Exception:
            existing_meta = {}
    elif isinstance(raw, dict):
        existing_meta = raw

    existing_meta["playerMapping"] = payload
    await db.match.update(
        where={"id": match_id},
        data={"metadata": _json.dumps(existing_meta)},
    )

    assigned_count = 0
    for tracking_slot, member_id in payload.items():
        try:
            tracking_id = int(tracking_slot.replace('p', ''))
            team_number = 1 if tracking_id < 2 else 2

            # Update any existing PlayerTracking rows (may be 0 rows at this point — that's OK)
            await db.playertracking.update_many(
                where={"matchId": match_id, "trackingId": tracking_id},
                data={"memberId": member_id},
            )

            await db.matchplayer.upsert(
                where={"matchId_memberId": {"matchId": match_id, "memberId": member_id}},
                data={
                    "update": {"teamNumber": team_number, "position": f"p{tracking_id}"},
                    "create": {
                        "matchId": match_id, "memberId": member_id,
                        "teamNumber": team_number, "position": f"p{tracking_id}",
                    },
                },
            )
            assigned_count += 1
        except (ValueError, KeyError):
            continue

    return {"success": True, "assigned": assigned_count, "total_requested": len(payload)}


# ─── STOP live pipeline + SHARE report ─────────────────────────────────────────

class ShareMatchRequest(BaseModel):
    """Payload for /matches/{id}/share-report."""
    recipients: list[str] = Field(default_factory=list, description="Explicit email addresses")
    include_members: bool = Field(default=True,
                                  description="Also send to every MatchPlayer's Member.email")
    subject: str | None = None
    note: str | None = None


@router.post("/matches/{match_id}/stop-live")
async def stop_live_match(
    match_id: str, current_user: CurrentUser, db: DB, redis: Redis
) -> dict:
    """Stop an in-progress live CV pipeline and persist final stats.

    Called by the frontend's Stop button. Safe to call whether or not a live
    pipeline is running — it will also finalize the match status and clean
    any stale job record.
    """
    import json as _json
    from datetime import datetime as _dt, timezone as _tz

    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    # Stop in-process LiveCVPipeline if one exists (best-effort)
    summary: dict = {}
    try:
        from app.cv.live_pipeline import get_live_pipeline, unregister
        pipeline = get_live_pipeline(match_id)
        if pipeline is not None:
            summary = await pipeline.stop()
            unregister(match_id)
    except Exception as exc:  # noqa: BLE001
        # Don't block the stop flow on pipeline-shutdown failures
        summary = {"error": str(exc)}

    # Persist final status + merge summary into Match.metadata for later report
    existing_meta: dict = {}
    raw = dict(match).get("metadata", "{}")
    if isinstance(raw, str):
        try: existing_meta = _json.loads(raw)
        except Exception: existing_meta = {}
    elif isinstance(raw, dict):
        existing_meta = raw

    if summary:
        existing_meta["liveSummary"] = {
            "frames_seen" : summary.get("frames_seen", 0),
            "elapsed_sec" : summary.get("elapsed_sec", 0),
            "players"     : summary.get("players", {}),
            "events"      : summary.get("events", [])[-100:],
        }

    await db.match.update(
        where={"id": match_id},
        data={
            "status"  : "COMPLETED",
            "endedAt" : _dt.now(_tz.utc),
            "metadata": _json.dumps(existing_meta),
        },
    )

    # Write PlayerStatistics rows for each tracked player that we could resolve
    # to a member_id via the persisted playerMapping.
    # FIX-B10: Prisma compound key follows the field order in @@unique —
    # schema declares `@@unique([memberId, matchId])` so the generated key is
    # `memberId_matchId`, NOT `matchId_memberId`. The old key silently threw
    # at runtime and the broad `except Exception: continue` swallowed it, so
    # no stats rows were ever written. Same fix: the schema field is
    # `shotsHit` (not `shots`) — writing `shots` raised a PrismaValidationError
    # that also got eaten. Both combined made /stop-live a no-op for stats.
    stats_written = 0
    player_map: dict[str, str] = existing_meta.get("playerMapping", {}) or {}
    for slot_key, pdata in (summary.get("players") or {}).items():
        # Try both "p{tid}" (1-indexed YOLO) and "p{tid-1}" (0-indexed frontend)
        member_id = (
            pdata.get("member_id")
            or player_map.get(f"p{slot_key}")
            or player_map.get(f"p{max(0, int(slot_key) - 1)}" if str(slot_key).isdigit() else "")
        )
        if not member_id:
            continue
        try:
            await db.playerstatistics.upsert(
                where={"memberId_matchId": {"memberId": member_id, "matchId": match_id}},
                data={
                    "create": {
                        "matchId"       : match_id,
                        "memberId"      : member_id,
                        "totalDistance" : float(pdata.get("distance_m") or 0),
                        "maxSpeed"      : float(pdata.get("max_speed_kmh") or 0),
                        "shotsHit"      : int(pdata.get("shots") or 0),
                    },
                    "update": {
                        "totalDistance" : float(pdata.get("distance_m") or 0),
                        "maxSpeed"      : float(pdata.get("max_speed_kmh") or 0),
                        "shotsHit"      : int(pdata.get("shots") or 0),
                    },
                },
            )
            stats_written += 1
        except Exception as exc:
            # Log so silent failures can't recur
            log.warning(f"stop-live: stats upsert failed for member={member_id}: {exc}")
            continue

    await redis.publish(
        f"match:{match_id}:events",
        {"type": "match_ended", "match_id": match_id, "stats_written": stats_written},
    )
    return {
        "match_id": match_id,
        "status": "COMPLETED",
        "stats_written": stats_written,
        "summary": summary,
    }


@router.post("/matches/{match_id}/share-report")
async def share_match_report(
    match_id: str, payload: ShareMatchRequest, current_user: CurrentUser, db: DB
) -> dict:
    """Generate an HTML report for a finished match and email it.

    Recipients are the union of:
      * ``payload.recipients``           — explicit list from the UI
      * every Member.email attached via MatchPlayer (when ``include_members``)
    """
    import json as _json
    from app.services.email_service import send_html_email
    from app.services.match_report import render_match_report_html, render_plain_text_fallback

    match = await db.match.find_unique(
        where={"id": match_id},
        include={"players": {"include": {"member": True}}, "statistics": True, "court": True},
    )
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    # ── Build the player rows ────────────────────────────────────────────────
    meta: dict = {}
    raw = dict(match).get("metadata", "{}")
    if isinstance(raw, str):
        try: meta = _json.loads(raw)
        except Exception: meta = {}
    elif isinstance(raw, dict):
        meta = raw

    live_summary = meta.get("liveSummary", {})
    live_players_by_member: dict[str, dict] = {}
    for slot_key, pdata in (live_summary.get("players") or {}).items():
        mid = pdata.get("member_id")
        if mid:
            live_players_by_member[mid] = pdata

    team_map = {
        **{mid: 1 for mid in (meta.get("team1") or [])},
        **{mid: 2 for mid in (meta.get("team2") or [])},
    }

    players_view: list[dict] = []
    member_emails: list[str] = []
    # Prefer the joined MatchPlayer rows (authoritative); fall back to live summary.
    seen_ids: set[str] = set()
    for mp in (getattr(match, "players", []) or []):
        member = getattr(mp, "member", None)
        if not member: continue
        mid = member.id
        seen_ids.add(mid)
        live_pdata = live_players_by_member.get(mid, {})
        # Also check saved PlayerStatistics (post-CV)
        stats_row = next(
            (s for s in (getattr(match, "statistics", []) or []) if s.memberId == mid),
            None,
        )
        players_view.append({
            "name"         : getattr(member, "fullName", None) or
                             f"{getattr(member,'firstName','')} {getattr(member,'lastName','')}".strip() or
                             getattr(member, "email", "—"),
            "team"         : team_map.get(mid, mp.teamNumber),
            "distance_m"   : (stats_row.totalDistance if stats_row else 0) or
                             live_pdata.get("distance_m", 0),
            "max_speed_kmh": (stats_row.maxSpeed if stats_row else 0) or
                             live_pdata.get("max_speed_kmh", 0),
            # FIX-B11: PlayerStatistics schema field is `shotsHit`, not `shots`.
            # The old attribute access threw AttributeError and killed the
            # share-report endpoint for any match that had saved stats rows.
            "shots"        : (getattr(stats_row, "shotsHit", 0) if stats_row else 0) or
                             live_pdata.get("shots", 0),
        })
        if payload.include_members and getattr(member, "email", None):
            member_emails.append(member.email)

    # ── Recipients ──────────────────────────────────────────────────────────
    recipients = list({*(r for r in payload.recipients if r and "@" in r),
                       *member_emails})
    if not recipients:
        raise HTTPException(
            status_code=400,
            detail="No recipients. Provide at least one email, or include_members=true on a match "
                   "whose players have emails on file.",
        )

    # ── Render + send ────────────────────────────────────────────────────────
    match_view = {
        "title"       : match.title,
        "date"        : match.scheduledAt.strftime("%Y-%m-%d") if match.scheduledAt else None,
        "location"    : (match.court.name if getattr(match, "court", None) else None) or meta.get("location"),
        "duration"    : match.duration or live_summary.get("elapsed_sec"),
    }
    html  = render_match_report_html(
        match=match_view,
        players=players_view,
        events=live_summary.get("events"),
        score={"scoreTeam1": getattr(match, "scoreTeam1", 0),
               "scoreTeam2": getattr(match, "scoreTeam2", 0)},
    )
    text  = render_plain_text_fallback(match_view, players_view)
    note  = f"\n\n{payload.note}\n" if payload.note else ""
    subj  = payload.subject or f"Match report — {match.title or match_id}"

    result = await send_html_email(
        to=recipients, subject=subj, html=html, text_fallback=text + note
    )

    # Log the share for audit/idempotency
    try:
        meta.setdefault("shares", []).append({
            "at"        : datetime.now(UTC).isoformat(),
            "recipients": recipients,
            "delivered" : bool(result.get("delivered")),
        })
        await db.match.update(
            where={"id": match_id}, data={"metadata": _json.dumps(meta)},
        )
    except Exception:
        pass

    return {
        "match_id"  : match_id,
        "recipients": recipients,
        "delivered" : bool(result.get("delivered")),
        "dry_run"   : bool(result.get("dry_run")),
        "error"     : result.get("error"),
    }


@router.get("/matches/{match_id}/report.html")
async def get_match_report_html(match_id: str, current_user: CurrentUser, db: DB):
    """Render the match report as a plain HTML document (viewable in-app).

    Handy for previewing what the email looks like before hitting Send.
    """
    from fastapi.responses import HTMLResponse
    # Delegate to the same builder as share-report but without sending email.
    fake_req = ShareMatchRequest(recipients=[], include_members=False)
    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    # Temporarily patch send to bypass mail; easier to just reuse the view builder.
    import json as _json
    from app.services.match_report import render_match_report_html
    meta: dict = {}
    raw = dict(match).get("metadata", "{}")
    if isinstance(raw, str):
        try: meta = _json.loads(raw)
        except Exception: meta = {}
    live_summary = meta.get("liveSummary", {})
    players_view: list[dict] = []
    for slot_key, p in (live_summary.get("players") or {}).items():
        players_view.append({
            "name"         : p.get("member_id") or f"Player {slot_key}",
            "team"         : 1 if int(slot_key) < 2 else 2 if str(slot_key).isdigit() else 1,
            "distance_m"   : p.get("distance_m", 0),
            "max_speed_kmh": p.get("max_speed_kmh", 0),
            "shots"        : p.get("shots", 0),
        })
    html = render_match_report_html(
        match={"title": match.title, "date": match.scheduledAt.strftime("%Y-%m-%d") if match.scheduledAt else None,
               "duration": match.duration or live_summary.get("elapsed_sec")},
        players=players_view,
        events=live_summary.get("events"),
    )
    return HTMLResponse(content=html)
