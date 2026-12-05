"""Analytics endpoints — match statistics, heatmaps, trajectories, events."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from app.core.dependencies import CurrentUser, DB, Redis
from app.core.logging import get_logger

log = get_logger(__name__)
router = APIRouter()


# ─── Schemas for saving stats ──────────────────────────────────────────────────

class PlayerStatEntry(BaseModel):
    playerId: str
    shotCount: int = 0
    maxSpeed: float = 0.0
    distance: int = 0
    groundstrokes: int = 0
    lobs: int = 0
    smashes: int = 0
    volleys: int = 0
    winners: int = 0
    unforcedErrors: int = 0


class SaveMatchStatsRequest(BaseModel):
    playerStats: dict[str, PlayerStatEntry]
    duration: int = 0  # minutes


# ─── Save player statistics ────────────────────────────────────────────────────

@router.post("/matches/{match_id}/analytics/save-stats")
async def save_match_statistics(
    match_id: str,
    payload: SaveMatchStatsRequest,
    current_user: CurrentUser,
    db: DB,
    redis: Redis,
) -> dict:
    """
    Persist per-player statistics for a completed match.

    Called by the frontend handleSave() after the live tracking session ends.
    Upserts PlayerStatistics rows so career-stats endpoints return real data.
    """
    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    saved_count = 0
    for member_id, stats in payload.playerStats.items():
        try:
            await db.playerstatistics.upsert(
                where={
                    "memberId_matchId": {
                        "memberId": member_id,
                        "matchId": match_id,
                    }
                },
                data={
                    "update": {
                        "shotsHit": stats.shotCount,
                        "maxSpeed": stats.maxSpeed,
                        "totalDistance": float(stats.distance),
                        "winners": stats.winners,
                        "unforcedErrors": stats.unforcedErrors,
                    },
                    "create": {
                        "memberId": member_id,
                        "matchId": match_id,
                        "shotsHit": stats.shotCount,
                        "maxSpeed": stats.maxSpeed,
                        "totalDistance": float(stats.distance),
                        "winners": stats.winners,
                        "unforcedErrors": stats.unforcedErrors,
                    },
                },
            )
            saved_count += 1
        except Exception as exc:
            log.warning(f"Failed to save stats for {member_id}: {exc}")

    # Invalidate career stats cache for updated players
    for member_id in payload.playerStats:
        try:
            await redis.delete(f"career_stats:{member_id}")
        except Exception:
            pass

    # Update match duration if provided
    if payload.duration > 0:
        try:
            await db.match.update(
                where={"id": match_id},
                data={"duration": payload.duration},
            )
        except Exception:
            pass

    log.info(f"Saved stats for {saved_count}/{len(payload.playerStats)} players in match {match_id}")
    return {"saved": saved_count, "total": len(payload.playerStats)}


@router.get("/matches/{match_id}/analytics/summary")
async def get_analytics_summary(match_id: str, current_user: CurrentUser, db: DB, redis: Redis) -> dict:
    cache_key = f"analytics:summary:{match_id}"
    cached = await redis.get(cache_key)
    if cached:
        return cached

    match = await db.match.find_unique(
        where={"id": match_id},
        include={
            "players": {"include": {"member": True}},
            "statistics": True,
            "rallies": True,
            "events": True,
        },
    )
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    events = match.events or []
    rallies = match.rallies or []
    stats = match.statistics or []

    summary = {
        "match_id": match_id,
        "status": match.status,
        "duration_seconds": match.duration,
        "total_events": len(events),
        "total_rallies": len(rallies),
        "avg_rally_duration_ms": (
            sum(r.durationMs for r in rallies) / len(rallies) if rallies else 0
        ),
        "longest_rally_shots": max((r.shotCount for r in rallies), default=0),
        "event_breakdown": _count_events(events),
        "players_summary": [
            {
                "member_id": s.memberId,
                "performance_score": s.performanceScore,
                "total_distance": s.totalDistance,
                "winners": s.winners,
                "unforced_errors": s.unforcedErrors,
            }
            for s in stats
        ],
    }
    await redis.set(cache_key, summary, ttl=300)
    return summary


def _count_events(events: list) -> dict:
    counts: dict = {}
    for e in events:
        counts[e.eventType] = counts.get(e.eventType, 0) + 1
    return counts


@router.get("/matches/{match_id}/analytics/ball-trajectory")
async def get_ball_trajectory(
    match_id: str,
    current_user: CurrentUser,
    db: DB,
    start_frame: int = Query(0, ge=0),
    end_frame: int = Query(10000, ge=0),
    sample_rate: int = Query(1, ge=1, le=30, description="Return every Nth frame"),
) -> dict:
    trajectories = await db.balltrajectory.find_many(
        where={
            "matchId": match_id,
            "frameNumber": {"gte": start_frame, "lte": end_frame},
        },
        order={"frameNumber": "asc"},
    )
    sampled = trajectories[::sample_rate]
    return {
        "match_id": match_id,
        "total_points": len(trajectories),
        "returned_points": len(sampled),
        "trajectory": [
            {
                "frame": t.frameNumber,
                "ts": t.timestamp,
                "x": t.x, "y": t.y, "z": t.z,
                "speed": t.speed,
                "visible": t.isVisible,
                "confidence": t.confidence,
            }
            for t in sampled
        ],
    }


@router.get("/matches/{match_id}/analytics/player-tracking/{player_id}")
async def get_player_tracking(
    match_id: str,
    player_id: str,
    current_user: CurrentUser,
    db: DB,
    sample_rate: int = Query(5, ge=1, le=30),
) -> dict:
    tracking = await db.playertracking.find_many(
        where={"matchId": match_id, "memberId": player_id},
        order={"frameNumber": "asc"},
    )
    sampled = tracking[::sample_rate]
    return {
        "match_id": match_id,
        "player_id": player_id,
        "total_frames": len(tracking),
        "tracking": [
            {
                "frame": t.frameNumber,
                "ts": t.timestamp,
                "x": t.x, "y": t.y,
                "speed": t.speed,
                "distance_covered": t.distanceCovered,
            }
            for t in sampled
        ],
    }


@router.get("/matches/{match_id}/analytics/heatmap/{player_id}")
async def get_player_heatmap(
    match_id: str, player_id: str, current_user: CurrentUser, db: DB
) -> dict:
    stats = await db.playerstatistics.find_first(
        where={"matchId": match_id, "memberId": player_id}
    )
    if not stats:
        raise HTTPException(status_code=404, detail="No statistics found for this player in this match")
    return {
        "match_id": match_id,
        "player_id": player_id,
        "heatmap": stats.positionHeatmap,
        "shot_placement": stats.shotPlacement,
    }


@router.get("/matches/{match_id}/analytics/rallies")
async def get_rallies(
    match_id: str,
    current_user: CurrentUser,
    db: DB,
    min_shots: int = Query(0, ge=0),
    page: int = Query(1, ge=1),
    per_page: int = Query(50, ge=1, le=200),
) -> dict:
    where = {"matchId": match_id, "shotCount": {"gte": min_shots}}
    skip = (page - 1) * per_page
    rallies = await db.rally.find_many(
        where=where, skip=skip, take=per_page, order={"durationMs": "desc"}
    )
    total = await db.rally.count(where=where)
    return {"data": rallies, "total": total, "page": page}


@router.get("/matches/{match_id}/analytics/events")
async def get_match_events(
    match_id: str,
    current_user: CurrentUser,
    db: DB,
    event_type: str | None = Query(None),
    player_id: str | None = Query(None),
    page: int = Query(1, ge=1),
    per_page: int = Query(100, ge=1, le=500),
) -> dict:
    where: dict = {"matchId": match_id}
    if event_type:
        where["eventType"] = event_type
    if player_id:
        where["memberId"] = player_id
    skip = (page - 1) * per_page
    events = await db.matchevent.find_many(
        where=where, skip=skip, take=per_page, order={"timestamp": "asc"}
    )
    total = await db.matchevent.count(where=where)
    return {"data": events, "total": total, "page": page}


@router.get("/matches/{match_id}/analytics/statistics/comparison")
async def get_team_comparison(match_id: str, current_user: CurrentUser, db: DB) -> dict:
    players = await db.matchplayer.find_many(
        where={"matchId": match_id},
        include={"member": True},
    )
    team1 = [p for p in players if p.teamNumber == 1]
    team2 = [p for p in players if p.teamNumber == 2]

    async def _team_stats(team_players: list) -> dict:
        if not team_players:
            return {}
        member_ids = [p.memberId for p in team_players]
        stats = await db.playerstatistics.find_many(
            where={"matchId": match_id, "memberId": {"in": member_ids}}
        )
        return {
            "winners": sum(s.winners or 0 for s in stats),
            "unforced_errors": sum(s.unforcedErrors or 0 for s in stats),
            "total_distance": sum(s.totalDistance or 0.0 for s in stats),
            "shots_hit": sum(s.shotsHit or 0 for s in stats),
            "avg_performance_score": (
                sum(s.performanceScore or 0.0 for s in stats) / len(stats) if stats else 0
            ),
        }

    return {
        "match_id": match_id,
        "team_1": await _team_stats(team1),
        "team_2": await _team_stats(team2),
    }


@router.get("/matches/{match_id}/analytics/performance-score")
async def get_performance_scores(match_id: str, current_user: CurrentUser, db: DB) -> list:
    stats = await db.playerstatistics.find_many(
        where={"matchId": match_id},
        include={"member": True},
    )
    return [
        {
            "member_id": s.memberId,
            "member_name": s.member.name if s.member else None,
            "performance_score": s.performanceScore,
            "consistency_index": s.consistencyIndex,
            "aggression_index": s.aggressionIndex,
        }
        for s in stats
    ]


class AIInsightsRequest(BaseModel):
    question: str | None = None
    context: dict[str, Any] | None = None


@router.post("/matches/{match_id}/ai-insights")
async def get_match_ai_insights(
    match_id: str,
    current_user: CurrentUser,
    db: DB,
    payload: AIInsightsRequest | None = None,
) -> dict:
    """Generate AI match coaching & CV telemetry insights using Ollama (Llama)."""
    from app.services.llm_service import generate_match_insights

    return await generate_match_insights(
        db=db,
        match_id=match_id,
        question=payload.question if payload else None,
        extra_context=payload.context if payload else None,
    )
