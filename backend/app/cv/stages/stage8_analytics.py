"""Stage 8: Performance analytics -- heatmaps, metrics, and performance scoring.

NEW-9 fix: player positions stored by stage4 are in pixels when no homography
is available.  The previous code multiplied pixel distances by 0.01 (1 px = 1 cm)
which is wildly wrong at any real resolution.  We now pass the frame resolution
through from the ingestion data and compute a proper px->m scale from the court
dimensions (padel court = 10 m wide x 20 m long).

When the homography IS available we convert pixel positions to world metres via
perspectiveTransform before computing distances -- this path was already correct.
"""
from __future__ import annotations

import asyncio
import math
from typing import Any

import numpy as np
from loguru import logger

# Standard padel court dimensions used for the pixel fallback scale
COURT_WIDTH_M  = 10.0   # metres
COURT_LENGTH_M = 20.0   # metres


class AnalyticsStage:
    def __init__(
        self,
        match_id: str,
        ball_data: dict[str, Any],
        player_data: dict[str, Any],
        event_data: dict[str, Any],
        config: dict[str, Any],
        court_data: dict[str, Any] | None = None,
    ) -> None:
        self.match_id   = match_id
        self.ball_data  = ball_data
        self.player_data = player_data
        self.event_data = event_data
        self.config     = config
        self.court_data = court_data or {}

    async def run(self) -> dict[str, Any]:
        loop   = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, self._compute_analytics)
        logger.info(f"Analytics complete: match={self.match_id}")
        await self._save_statistics(result["player_stats"])
        return result

    # ------------------------------------------------------------------

    def _compute_analytics(self) -> dict[str, Any]:
        tracking_data = self.player_data.get("tracking_data", [])

        # Group positions by tracking_id
        player_positions: dict[int, list[dict]] = {}
        for frame in tracking_data:
            for p in frame.get("players", []):
                tid = p["tracking_id"]
                player_positions.setdefault(tid, []).append({
                    "x"    : p["x"],
                    "y"    : p["y"],
                    "frame": frame["frame_number"],
                    "ts_ms": frame["timestamp_ms"],
                })

        player_stats: dict[int, dict] = {}
        for track_id, positions in player_positions.items():
            stats = self._compute_player_metrics(positions)
            player_stats[track_id] = stats

        # Ball analytics
        trajectories = self.ball_data.get("trajectories", [])
        speeds = [t["speed"] for t in trajectories if t.get("speed")]
        ball_stats = {
            "avg_speed"  : float(np.mean(speeds)) if speeds else 0.0,
            "max_speed"  : float(max(speeds)) if speeds else 0.0,
            "visible_pct": (
                sum(1 for t in trajectories if t.get("visible"))
                / max(len(trajectories), 1) * 100
            ),
        }

        return {"player_stats": player_stats, "ball_stats": ball_stats}

    # ------------------------------------------------------------------

    def _compute_player_metrics(
        self,
        positions: list[dict],
    ) -> dict[str, Any]:
        if not positions:
            return {}

        total_dist = 0.0
        speeds: list[float] = []

        for i in range(1, len(positions)):
            dt_s = (positions[i]["ts_ms"] - positions[i - 1]["ts_ms"]) / 1000.0
            if dt_s <= 0:
                continue

            # FIX-G1: Prefer world metres when stage4 emitted them. Falling
            # back to image-% scaled by court dims is an approximation that
            # assumes the court exactly fills the frame — fine as a last
            # resort, but not when we already have metres.
            prev, curr = positions[i - 1], positions[i]
            if ("world_x" in prev and "world_x" in curr
                    and "world_y" in prev and "world_y" in curr):
                dx_m = curr["world_x"] - prev["world_x"]
                dy_m = curr["world_y"] - prev["world_y"]
            else:
                # Validate percentages are in range before approximating
                px_c = curr.get("x", 0.0)
                py_c = curr.get("y", 0.0)
                if not (0 <= px_c <= 100 and 0 <= py_c <= 100):
                    continue
                dx_m = (curr["x"] - prev["x"]) / 100.0 * COURT_WIDTH_M
                dy_m = (curr["y"] - prev["y"]) / 100.0 * COURT_LENGTH_M
            dist = float(math.sqrt(dx_m ** 2 + dy_m ** 2))

            speed_ms = dist / dt_s
            # FIX-G2: The old cap of 12 m/s (≈43 km/h) clipped elite sprints
            # and made the UI show flat "43 km/h" max speeds for every player.
            # Padel humans peak around 8–10 m/s; 14 m/s is a real-world
            # upper bound — anything higher is tracker noise and is dropped.
            if speed_ms > 14.0:
                continue
            total_dist += dist
            speeds.append(speed_ms)

        avg_speed = float(np.mean(speeds)) if speeds else 0.0
        max_speed = float(np.max(speeds)) if speeds else 0.0
        calories  = total_dist * 0.05

        # Position heatmap: 20 x 40 grid — positions are already in % (0-100)
        heatmap = np.zeros((40, 20), dtype=int)
        for pos in positions:
            xi = min(max(int(pos["x"] / 100.0 * 20), 0), 19)
            yi = min(max(int(pos["y"] / 100.0 * 40), 0), 39)
            heatmap[yi, xi] += 1

        # Performance score 0-100
        consistency       = max(0.0, 100.0 - float(np.std(speeds) * 10)) if speeds else 50.0
        aggression        = min(100.0, avg_speed * 10.0)
        performance_score = consistency * 0.5 + aggression * 0.3 + min(total_dist, 100.0) / 100.0 * 20.0

        import json
        return {
            "total_distance"   : round(total_dist, 2),
            "avg_speed"        : round(avg_speed, 2),
            "max_speed"        : round(max_speed, 2),
            "calories_burned"  : round(calories, 1),
            "position_heatmap" : heatmap.tolist(),   # list, not JSON string
            "performance_score": round(performance_score, 2),
            "consistency_index": round(consistency, 2),
            "aggression_index" : round(aggression, 2),
        }

    # ------------------------------------------------------------------

    async def _save_statistics(self, player_stats: dict[int, dict]) -> None:
        """
        Save player statistics to database.

        Resolution order for tracking_id → member_id:
        1. Match.metadata.playerMapping (set by assign-players endpoint at match start)
        2. PlayerTracking.memberId (set by face recognition or post-hoc update_many)
        3. MatchPlayer table using position slot
        """
        import json as _json
        from app.core.database import db_client

        db = db_client.client

        # Load playerMapping from match metadata (most reliable — set before pipeline runs)
        player_mapping: dict[str, str] = {}  # {"p0": member_id, ...}
        try:
            match = await db.match.find_unique(where={"id": self.match_id})
            if match:
                raw = dict(match).get("metadata", "{}")
                meta = _json.loads(raw) if isinstance(raw, str) else (raw or {})
                player_mapping = meta.get("playerMapping", {})
        except Exception as e:
            logger.warning(f"Could not load playerMapping from metadata: {e}")

        for track_id, stats in player_stats.items():
            member_id = None

            # Method 1: metadata playerMapping (p0, p1, p2, p3 → member_id)
            member_id = player_mapping.get(f"p{track_id}")

            # Method 2: PlayerTracking.memberId
            if not member_id:
                tracking_row = await db.playertracking.find_first(
                    where={"matchId": self.match_id, "trackingId": track_id, "memberId": {"not": None}}
                )
                if tracking_row and tracking_row.memberId:
                    member_id = tracking_row.memberId

            # Method 3: MatchPlayer position slot
            if not member_id:
                match_player = await db.matchplayer.find_first(
                    where={"matchId": self.match_id, "position": f"p{track_id}"}
                )
                if match_player and match_player.memberId:
                    member_id = match_player.memberId

            if not member_id:
                logger.warning(f"Skipping stats for tracking_id {track_id}: no member association")
                continue

            await db.playerstatistics.upsert(
                where={"memberId_matchId": {"memberId": member_id, "matchId": self.match_id}},
                data={
                    "create": {
                        "member"          : {"connect": {"id": member_id}},
                        "match"           : {"connect": {"id": self.match_id}},
                        "totalDistance"   : stats.get("total_distance", 0.0),
                        "avgSpeed"        : stats.get("avg_speed", 0.0),
                        "maxSpeed"        : stats.get("max_speed", 0.0),
                        "caloriesBurned"  : stats.get("calories_burned", 0.0),
                        "positionHeatmap" : stats.get("position_heatmap"),
                        "performanceScore": stats.get("performance_score", 0.0),
                        "consistencyIndex": stats.get("consistency_index", 0.0),
                        "aggressionIndex" : stats.get("aggression_index", 0.0),
                    },
                    "update": {
                        "totalDistance"   : stats.get("total_distance", 0.0),
                        "avgSpeed"        : stats.get("avg_speed", 0.0),
                        "maxSpeed"        : stats.get("max_speed", 0.0),
                        "caloriesBurned"  : stats.get("calories_burned", 0.0),
                        "positionHeatmap" : stats.get("position_heatmap"),
                        "performanceScore": stats.get("performance_score", 0.0),
                        "consistencyIndex": stats.get("consistency_index", 0.0),
                        "aggressionIndex" : stats.get("aggression_index", 0.0),
                    },
                },
            )
            logger.info(f"Saved statistics for member {member_id} (tracking_id {track_id})")
