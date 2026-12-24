"""Writes the result of an analysis to the database, for the match page, the
career statistics, the reports and the AI coach."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)      # video time 0, as in the old stages


def _ts(t: float) -> datetime:
    return EPOCH + timedelta(seconds=max(0.0, t))


async def save_results(db: Any, match_id: str, pipeline: Any) -> dict[str, Any]:
    """Replace everything stored for this match by this run. Returns the summary."""
    summary = pipeline.summary()
    members = {int(s): p["member_id"] for s, p in summary["players"].items() if p.get("member_id")}

    async def step(name: str, coro: Any) -> None:
        try:
            await coro
        except Exception as exc:  # noqa: BLE001 - one bad table must not lose the others
            logger.error(f"CV {match_id}: saving {name} failed: {exc}")

    where = {"matchId": match_id}
    for table in (db.matchevent, db.rally, db.balltrajectory, db.playertracking):
        await step("cleanup", table.delete_many(where=where))
    await step("ball", _many(db.balltrajectory, [
        {"matchId": match_id, "frameNumber": n, "timestamp": _ts(t), "x": x, "y": y,
         "speed": v or None, "isVisible": True, "confidence": c}
        for n, t, x, y, v, c in pipeline.ball_log]))
    await step("players", _many(db.playertracking, [
        {"matchId": match_id, "memberId": members.get(slot), "trackingId": slot, "frameNumber": n,
         "timestamp": _ts(t), "x": x, "y": y, "speed": v, "distanceCovered": d,
         "boundingBox": json.dumps(dict(zip(("x1", "y1", "x2", "y2"), box))),
         "teamNumber": 1 if slot < 2 else 2}
        for n, t, slot, x, y, v, d, box in pipeline.player_log]))
    await step("events", _many(db.matchevent, [
        {"matchId": match_id, "memberId": members.get(e["player_id"]), "timestamp": _ts(e["video_time"]),
         "eventType": e["shot_type"].upper(), "confidence": e["confidence"],
         "metadata": json.dumps({k: e[k] for k in ("player_id", "team", "speed", "x_m", "y_m")})}
        for e in summary["events"] if e["type"] == "shot"]))
    await step("rallies", _many(db.rally, [
        {"matchId": match_id, "startTimestamp": _ts(r["start"]), "endTimestamp": _ts(r["end"]),
         "durationMs": int(1000 * (r["end"] - r["start"])), "shotCount": r["shots"],
         "rallyType": r["reason"],
         "metadata": json.dumps({"winner_team": r["winner_team"], "suggested_by": "ai"})}
        for r in summary["rallies"]]))
    for slot, p in summary["players"].items():
        if p.get("member_id"):
            await step("statistics", _upsert_stats(db, match_id, p))
    await step("match", _update_match(db, match_id, summary))
    logger.info(f"CV {match_id}: saved {len(pipeline.ball_log)} ball points, "
                f"{len(summary['events'])} events, {len(summary['rallies'])} rallies, "
                f"{len(members)} player statistics")
    return summary


async def _many(table: Any, rows: list[dict], size: int = 500) -> None:
    for i in range(0, len(rows), size):
        await table.create_many(data=[{k: v for k, v in r.items() if v is not None}
                                      for r in rows[i:i + size]])


def stats_row(p: dict[str, Any]) -> dict[str, Any]:
    """PlayerStatistics columns that were really measured. Winners and errors
    are only estimated from the video, so they are kept out of the career
    numbers; scores nobody measured stay empty instead of 0."""
    minutes = p["tracked_sec"] / 60
    return {
        "totalDistance": float(p["distance_m"]),
        "avgSpeed": float(p["avg_speed_kmh"]),
        "maxSpeed": float(p["max_speed_kmh"]),
        "caloriesBurned": round(8.0 * minutes, 1),      # doubles padel, ~6-7 MET, 70-75 kg
        "shotsHit": int(p["shots"]),
        "positionHeatmap": json.dumps(p["positions"][:: max(1, len(p["positions"]) // 1500)]),
    }


async def _upsert_stats(db: Any, match_id: str, p: dict[str, Any]) -> None:
    row = stats_row(p)
    key = {"memberId": p["member_id"], "matchId": match_id}
    await db.playerstatistics.upsert(where={"memberId_matchId": key},
                                     data={"create": {**key, **row}, "update": row})


async def _update_match(db: Any, match_id: str, summary: dict[str, Any]) -> None:
    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        return
    try:
        meta = json.loads(match.metadata) if isinstance(match.metadata, str) else dict(match.metadata or {})
    except ValueError:
        meta = {}
    meta["liveSummary"] = {
        **{k: summary[k] for k in ("frames_seen", "elapsed_sec", "rallies", "ball_visible_pct", "court_source")},
        "events": [e for e in summary["events"] if e["type"] in ("shot", "rally_end")][-400:],
        "players": {s: {k: v for k, v in p.items() if k != "positions"} for s, p in summary["players"].items()},
    }
    score = summary.get("score") or {}
    if score:
        meta["autoScore"] = score
        done = score.get("sets") or []
        now = score.get("currentSet") or {}
        if not meta.get("sets"):               # a score saved by hand wins
            meta["sets"] = [*done, now] if now.get("t1") or now.get("t2") else done
    await db.match.update(where={"id": match_id}, data={
        "metadata": json.dumps(meta), "duration": max(1, round(summary["elapsed_sec"] / 60))})
