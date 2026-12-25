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
from app.core.logging import get_logger

settings = get_settings()
log = get_logger(__name__)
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

    chosen = [member_id for member_id in payload.values() if member_id]
    if len(set(chosen)) != len(chosen):
        raise HTTPException(
            status_code=422,
            detail="The same player is chosen more than once. Choose a different player for each position.",
        )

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


class ScoreCorrection(BaseModel):
    sets: list[dict[str, int]] = Field(default=[], max_length=3)
    currentSet: dict[str, int] = {"t1": 0, "t2": 0}
    p1: str = "0"
    p2: str = "0"


@router.post("/matches/{match_id}/live-score")
async def correct_live_score(match_id: str, payload: ScoreCorrection, current_user: CurrentUser) -> dict:
    """Replace the automatic score of a running match; counting goes on from it."""
    from app.cv.live_pipeline import get_live_pipeline
    pipeline = get_live_pipeline(match_id)
    if pipeline is None or pipeline._analyzer is None:  # noqa: SLF001
        raise HTTPException(status_code=409, detail="This match is not being analysed right now")
    try:
        return await pipeline.correct_score(payload.sets, payload.currentSet, payload.p1, payload.p2)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="That is not a padel score") from exc


@router.post("/matches/{match_id}/stop-live")
async def stop_live_match(
    match_id: str, current_user: CurrentUser, db: DB, redis: Redis
) -> dict:
    """Stop an in-progress live CV pipeline and persist final stats.

    Called by the frontend's Stop button. Safe to call whether or not a live
    pipeline is running — it will also finalize the match status and clean
    any stale job record.
    """
    from datetime import datetime as _dt, timezone as _tz

    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    # Stop in-process LiveCVPipeline if one exists (best-effort)
    summary: dict = {}
    try:
        from app.cv.live_pipeline import get_live_pipeline
        pipeline = get_live_pipeline(match_id)
        if pipeline is not None:
            summary = await pipeline.stop()
            # The runner that owns the pipeline saves the results; give it a
            # moment so that the page opened next shows them.
            import asyncio
            for _ in range(100):
                if get_live_pipeline(match_id) is None:
                    break
                await asyncio.sleep(0.1)
        else:
            from app.cv.live_pipeline import stop_key
            await redis.set(stop_key(match_id), 1, ttl=60)      # maybe in a worker process
    except Exception as exc:  # noqa: BLE001
        # Don't block the stop flow on pipeline-shutdown failures
        summary = {"error": str(exc)}

    await db.match.update(
        where={"id": match_id},
        data={"status": "COMPLETED", "endedAt": _dt.now(_tz.utc)},
    )
    stats_written = sum(1 for p in (summary.get("players") or {}).values() if p.get("member_id"))
    for p in (summary.get("players") or {}).values():
        p.pop("positions", None)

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


def _member_name(match: Any, member_id: str | None) -> str | None:
    for mp in getattr(match, "players", None) or []:
        if member_id and mp.memberId == member_id and mp.member:
            return mp.member.name
    return None


def _report_events(live_summary: dict, names: dict[str, str]) -> list[dict]:
    """Shots in the shape the report template prints: time, type, player."""
    rows = []
    for e in live_summary.get("events") or []:
        if e.get("type") == "shot":
            t = int(e.get("video_time", 0))
            slot = e.get("player_id")
            rows.append({"t": f"{t // 60}:{t % 60:02d}", "type": e.get("shot_type", "shot"),
                         "player": names.get(f"p{slot}", f"Player {slot + 1}" if slot is not None else "—")})
    return rows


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
            "name"         : getattr(member, "name", None) or getattr(member, "email", "—"),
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

    names = {f"p{slot}": pv for slot, pv in ((s, _member_name(match, p.get("member_id")))
                                            for s, p in (live_summary.get("players") or {}).items()) if pv}

    # ── Render + send ────────────────────────────────────────────────────────
    match_view = {
        "title"       : match.title,
        "date"        : match.scheduledAt.strftime("%Y-%m-%d") if match.scheduledAt else None,
        "location"    : (match.court.name if getattr(match, "court", None) else None) or meta.get("location"),
        "duration_sec": live_summary.get("elapsed_sec") or (match.duration or 0) * 60,
    }
    html  = render_match_report_html(
        match=match_view,
        players=players_view,
        events=_report_events(live_summary, names),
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
    match = await db.match.find_unique(
        where={"id": match_id}, include={"players": {"include": {"member": True}}})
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
    names: dict[str, str] = {}
    for slot_key, p in (live_summary.get("players") or {}).items():
        players_view.append({
            "name"         : names.setdefault(f"p{slot_key}", _member_name(match, p.get("member_id"))
                                              or f"Player {int(slot_key) + 1}"),
            "team"         : 1 if int(slot_key) < 2 else 2 if str(slot_key).isdigit() else 1,
            "distance_m"   : p.get("distance_m", 0),
            "max_speed_kmh": p.get("max_speed_kmh", 0),
            "shots"        : p.get("shots", 0),
        })
    html = render_match_report_html(
        match={"title": match.title, "date": match.scheduledAt.strftime("%Y-%m-%d") if match.scheduledAt else None,
               "duration_sec": live_summary.get("elapsed_sec") or (match.duration or 0) * 60},
        players=players_view,
        events=_report_events(live_summary, names),
    )
    return HTMLResponse(content=html)
