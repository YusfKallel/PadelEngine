"""LLM service — sends match, player, ball, and court telemetry to Ollama."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import HTTPException
from prisma_client import Prisma

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)
UTC = timezone.utc

SYSTEM_PROMPT = (
    "You are an expert Padel & Tennis AI Match Analyst and Coach inside PadelEngine. "
    "You are given structured telemetry from computer-vision tracking (ball detection, "
    "player tracking, court calibration/surface, shot events, rallies, and per-player statistics). "
    "Analyze the data accurately, cite only numbers present in the telemetry, and provide:\n"
    "1. Match & Court Overview (score, duration, court surface, tracking coverage)\n"
    "2. Ball & Shot Dynamics (ball visibility, max/avg speed, shot mix, rally patterns)\n"
    "3. Player Performance Breakdown (distance covered, speed, shot distribution, strengths & areas to improve)\n"
    "4. Tactical Recommendations for both teams.\n"
    "If a user asks a specific question, answer it directly using the telemetry first, then give concise supporting metrics."
)


def _safe_json(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except Exception:
            return default
    return default


async def build_match_telemetry(
    db: Prisma,
    match_id: str,
    extra_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Collect match, court, player stats, ball tracking, and event telemetry from DB."""
    match = await db.match.find_unique(
        where={"id": match_id},
        include={
            "court": True,
            "players": {"include": {"member": True}},
            "statistics": {"include": {"member": True}},
            "rallies": True,
        },
    )
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    ball_points = await db.balltrajectory.find_many(
        where={"matchId": match_id},
        order={"frameNumber": "asc"},
        take=2000,
    )
    player_frames = await db.playertracking.find_many(
        where={"matchId": match_id},
        order={"frameNumber": "asc"},
        take=2000,
    )
    events = await db.matchevent.find_many(
        where={"matchId": match_id},
        order={"timestamp": "asc"},
        take=200,
    )

    visible_balls = [b for b in ball_points if b.isVisible]
    ball_speeds = [b.speed for b in visible_balls if b.speed is not None and b.speed > 0]
    ball_confs = [b.confidence for b in visible_balls if b.confidence is not None]

    track_ids = sorted({p.trackingId for p in player_frames})
    player_speeds = [p.speed for p in player_frames if p.speed is not None and p.speed > 0]
    has_pose = any(bool(p.poseKeypoints) for p in player_frames)

    event_breakdown: dict[str, int] = {}
    for ev in events:
        event_breakdown[ev.eventType] = event_breakdown.get(ev.eventType, 0) + 1

    match_meta = _safe_json(match.metadata, {})
    court = match.court

    telemetry: dict[str, Any] = {
        "match": {
            "id": match.id,
            "title": match.title,
            "status": match.status,
            "duration_minutes": match.duration,
            "fps": match.fps,
            "resolution": match.resolution,
            "video_source_type": match.videoSourceType,
            "sets": match_meta.get("sets", []),
        },
        "court": {
            "name": court.name if court else None,
            "surface_type": court.surfaceType if court else None,
            "dimensions": _safe_json(court.dimensions if court else None, {}),
            "camera_calibrated": bool(_safe_json(court.cameraConfig if court else None, {})),
        },
        "ball_detection": {
            "total_frames_recorded": len(ball_points),
            "visible_frames": len(visible_balls),
            "visibility_pct": round((len(visible_balls) / len(ball_points)) * 100, 1) if ball_points else 0.0,
            "avg_speed": round(sum(ball_speeds) / len(ball_speeds), 2) if ball_speeds else 0.0,
            "max_speed": round(max(ball_speeds), 2) if ball_speeds else 0.0,
            "avg_confidence": round(sum(ball_confs) / len(ball_confs), 3) if ball_confs else 0.0,
        },
        "player_detection": {
            "total_tracking_records": len(player_frames),
            "distinct_track_ids": track_ids,
            "avg_player_speed": round(sum(player_speeds) / len(player_speeds), 2) if player_speeds else 0.0,
            "pose_keypoints_detected": has_pose,
        },
        "players": [
            {
                "member_id": mp.memberId,
                "name": mp.member.name if mp.member else mp.memberId,
                "team": mp.teamNumber,
                "position": mp.position,
                "handedness": mp.member.handedness if mp.member else None,
                "skill_level": mp.member.skillLevel if mp.member else None,
            }
            for mp in (match.players or [])
        ],
        "player_statistics": [
            {
                "member_id": s.memberId,
                "name": s.member.name if s.member else s.memberId,
                "shots_hit": s.shotsHit,
                "max_speed": s.maxSpeed,
                "avg_speed": s.avgSpeed,
                "total_distance_m": s.totalDistance,
                "winners": s.winners,
                "unforced_errors": s.unforcedErrors,
                "calories_burned": s.caloriesBurned,
                "performance_score": s.performanceScore,
            }
            for s in (match.statistics or [])
        ],
        "rallies": {
            "total_rallies": len(match.rallies or []),
            "longest_rally_shots": max((r.shotCount for r in (match.rallies or [])), default=0),
            "avg_rally_duration_ms": (
                round(sum(r.durationMs for r in match.rallies) / len(match.rallies), 1)
                if match.rallies
                else 0.0
            ),
        },
        "events": {
            "total_events": len(events),
            "breakdown": event_breakdown,
        },
    }

    if extra_context:
        telemetry["client_snapshot"] = extra_context

    return telemetry


async def generate_match_insights(
    db: Prisma,
    match_id: str,
    question: str | None = None,
    extra_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Send collected match telemetry to Ollama and return AI analysis."""
    settings = get_settings()
    telemetry = await build_match_telemetry(db, match_id, extra_context=extra_context)

    user_prompt = (
        f"Question: {question.strip()}\n\n"
        if question and question.strip()
        else "Provide a comprehensive match, ball/player tracking, and tactical analysis.\n\n"
    )
    user_prompt += f"Match Telemetry JSON:\n{json.dumps(telemetry, default=str, indent=2)}"

    url = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/chat"
    payload = {
        "model": settings.OLLAMA_MODEL,
        "stream": False,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }

    try:
        async with httpx.AsyncClient(timeout=settings.OLLAMA_TIMEOUT_SECONDS) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
    except httpx.ConnectError as exc:
        log.error(f"Ollama connection failed at {url}: {exc}")
        raise HTTPException(
            status_code=503,
            detail=f"Cannot reach Ollama at {settings.OLLAMA_BASE_URL}. Make sure Ollama is running.",
        ) from exc
    except httpx.TimeoutException as exc:
        log.error(f"Ollama request timed out after {settings.OLLAMA_TIMEOUT_SECONDS}s")
        raise HTTPException(
            status_code=504,
            detail="Ollama took too long to respond. Try again or use a shorter prompt.",
        ) from exc
    except httpx.HTTPStatusError as exc:
        log.error(f"Ollama HTTP error {exc.response.status_code}: {exc.response.text}")
        raise HTTPException(
            status_code=502,
            detail=f"Ollama returned error {exc.response.status_code}: {exc.response.text}",
        ) from exc

    content = (data.get("message") or {}).get("content") or data.get("response") or ""
    if not content:
        raise HTTPException(status_code=502, detail="Ollama returned an empty response")

    return {
        "match_id": match_id,
        "model": data.get("model", settings.OLLAMA_MODEL),
        "insights": content,
        "telemetry_summary": {
            "ball_frames": telemetry["ball_detection"]["total_frames_recorded"],
            "player_records": telemetry["player_detection"]["total_tracking_records"],
            "events": telemetry["events"]["total_events"],
            "rallies": telemetry["rallies"]["total_rallies"],
            "players_with_stats": len(telemetry["player_statistics"]),
        },
        "generated_at": datetime.now(UTC).isoformat(),
    }
