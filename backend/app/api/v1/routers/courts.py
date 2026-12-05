"""Court management endpoints."""
from __future__ import annotations

from datetime import timezone, datetime, timedelta
from json import dumps as json_dumps
UTC = timezone.utc

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.core.dependencies import CurrentUser, DB

router = APIRouter()


class CourtCreate(BaseModel):
    name: str
    surfaceType: str = "ARTIFICIAL_GRASS"
    dimensions: dict = {"length": 20, "width": 10}
    lightingConfig: dict = {}
    cameraConfig: dict = {}


class CourtUpdate(BaseModel):
    name: str | None = None
    surfaceType: str | None = None
    dimensions: dict | None = None
    lightingConfig: dict | None = None
    cameraConfig: dict | None = None
    isActive: bool | None = None


@router.get("/clubs/{club_id}/courts")
async def list_courts(club_id: str, current_user: CurrentUser, db: DB) -> list:
    courts = await db.court.find_many(where={"clubId": club_id, "isActive": True})
    return courts


@router.post("/clubs/{club_id}/courts", status_code=status.HTTP_201_CREATED)
async def create_court(
    club_id: str, payload: CourtCreate, current_user: CurrentUser, db: DB
) -> dict:
    # Convert dict fields to JSON strings (Prisma schema expects String fields)
    data = payload.model_dump()
    data["dimensions"] = json_dumps(data.get("dimensions", {"length": 20, "width": 10}))
    data["lightingConfig"] = json_dumps(data.get("lightingConfig", {}))
    data["cameraConfig"] = json_dumps(data.get("cameraConfig", {}))
    data["clubId"] = club_id
    
    court = await db.court.create(data=data)
    return dict(court)


@router.put("/courts/{court_id}")
async def update_court(court_id: str, payload: CourtUpdate, current_user: CurrentUser, db: DB) -> dict:
    data = payload.model_dump(exclude_unset=True)
    
    # Convert dict fields to JSON strings if provided
    if "dimensions" in data and isinstance(data["dimensions"], dict):
        data["dimensions"] = json_dumps(data["dimensions"])
    if "lightingConfig" in data and isinstance(data["lightingConfig"], dict):
        data["lightingConfig"] = json_dumps(data["lightingConfig"])
    if "cameraConfig" in data and isinstance(data["cameraConfig"], dict):
        data["cameraConfig"] = json_dumps(data["cameraConfig"])
    
    court = await db.court.update(where={"id": court_id}, data=data)
    return dict(court)


@router.delete("/courts/{court_id}", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def delete_court(court_id: str, current_user: CurrentUser, db: DB) -> None:
    await db.court.update(where={"id": court_id}, data={"isActive": False})


@router.get("/courts/{court_id}/club")
async def get_club_for_court(court_id: str, current_user: CurrentUser, db: DB) -> dict:
    """Return the club that owns a given court. Used by LiveDashboard to resolve
    club_id from court_id without iterating every club."""
    court = await db.court.find_unique(
        where={"id": court_id},
        include={"club": True},
    )
    if not court:
        raise HTTPException(status_code=404, detail=f"Court '{court_id}' not found")
    return {"clubId": court.clubId, "club": dict(court.club) if court.club else None}


@router.get("/courts/{court_id}/availability")
async def get_court_availability(
    court_id: str, date: str, current_user: CurrentUser, db: DB
) -> dict:
    """Return booked slots for a court on a given date (YYYY-MM-DD)."""
    target = datetime.strptime(date, "%Y-%m-%d").replace(tzinfo=UTC)
    day_end = target + timedelta(days=1)
    matches = await db.match.find_many(
        where={
            "courtId": court_id,
            "scheduledAt": {"gte": target, "lt": day_end},
            "status": {"in": ["SCHEDULED", "LIVE"]},
        },
        order={"scheduledAt": "asc"},
    )
    booked_slots = [
        {
            "match_id": m.id,
            "start": m.scheduledAt,
            "end": datetime(
                m.scheduledAt.year, m.scheduledAt.month, m.scheduledAt.day,
                m.scheduledAt.hour + 1, m.scheduledAt.minute, tzinfo=UTC
            ),
            "status": m.status,
        }
        for m in matches
    ]
    return {"court_id": court_id, "date": date, "booked_slots": booked_slots}


@router.patch("/courts/{court_id}/calibration")
async def save_court_calibration(
    court_id: str,
    payload: dict,  # {"points": [{x, y}, ...], "width": int, "height": int}
    current_user: CurrentUser,
    db: DB,
) -> dict:
    """Save user-placed calibration keypoints to Court.cameraConfig.

    The 12 normalized (0-1) {x, y} points are stored under cameraConfig.calibrationPoints.
    Stage 2 court detection reads this field to build an accurate homography instead of
    running blind Hough line detection.

    Points are in CORNER_LABELS order:
      0: Far Left Corner (Opp)   1: Far Right Corner (Opp)
      2: Left Service T (Opp)    3: Center T (Opp)   4: Right Service T (Opp)
      5: Left Net Post           6: Right Net Post
      7: Left Service T (Player) 8: Center T (Player) 9: Right Service T (Player)
      10: Near Left Corner       11: Near Right Corner
    """
    import json as _json
    points = payload.get("points", [])
    if len(points) != 12:
        raise HTTPException(
            status_code=400,
            detail=f"Expected 12 calibration points, got {len(points)}"
        )

    court = await db.court.find_unique(where={"id": court_id})
    if not court:
        raise HTTPException(status_code=404, detail="Court not found")

    # Deep-merge into existing cameraConfig
    existing_config: dict = {}
    raw = dict(court).get("cameraConfig", "{}")
    if isinstance(raw, str):
        try:
            existing_config = _json.loads(raw)
        except Exception:
            existing_config = {}
    elif isinstance(raw, dict):
        existing_config = raw

    existing_config["calibrationPoints"] = points
    existing_config["calibratedAt"] = datetime.now(UTC).isoformat()
    existing_config["calibrationWidth"] = payload.get("width", 1920)
    existing_config["calibrationHeight"] = payload.get("height", 1080)

    updated = await db.court.update(
        where={"id": court_id},
        data={"cameraConfig": _json.dumps(existing_config)},
    )

    result = dict(updated)
    if isinstance(result.get("cameraConfig"), str):
        try:
            result["cameraConfig"] = _json.loads(result["cameraConfig"])
        except Exception:
            pass

    return {"court_id": court_id, "calibration_saved": True, "camera_config": result.get("cameraConfig", {})}

