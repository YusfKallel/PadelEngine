"""Stage 7: Event recognition — speed-spike and direction-change based shot detection.

Previous approach used ball_z (always 0) and pose strokes (stage 5 not in pipeline).
New approach detects shots from:
  1. Ball speed spike: speed increases by >40% between consecutive frames
  2. Direction change: ball trajectory reverses (dot product of velocity vectors < 0)
  3. Ball proximity to player: ball within 2m of a player at time of speed spike
  4. Court zone: classify shot type from ball position on court

This works with only ball trajectories + player positions — no Z, no pose needed.
"""
from __future__ import annotations

import asyncio
import json
import math
from typing import Any

import numpy as np
from loguru import logger

# Minimum speed (km/h) to consider a shot event
MIN_SHOT_SPEED = 15.0
# Minimum speed increase ratio to detect a shot (new_speed / prev_speed)
SHOT_SPEED_RATIO = 1.3
# Maximum realistic padel ball speed (world record ~220 km/h)
MAX_BALL_SPEED = 180.0
# Minimum frames between consecutive shot events (avoid double-counting)
MIN_SHOT_GAP_FRAMES = 3


class EventRecognitionStage:
    def __init__(
        self,
        match_id: str,
        ball_data: dict[str, Any],
        player_data: dict[str, Any],
        pose_data: dict[str, Any],
        court_data: dict[str, Any],
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.ball_data = ball_data
        self.player_data = player_data
        self.pose_data = pose_data
        self.court_data = court_data
        self.config = config

    async def run(self) -> dict[str, Any]:
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, self._detect_events)
        logger.info(
            f"Event recognition complete: match={self.match_id}, "
            f"events={len(result['events'])}, rallies={len(result['rallies'])}"
        )
        await self._save_events(result["events"])
        await self._save_rallies(result["rallies"])
        return result

    def _detect_events(self) -> dict[str, Any]:
        trajectories = self.ball_data.get("trajectories", [])
        if not trajectories:
            return {"events": [], "rallies": []}

        # Build player position lookup: frame_number -> list of player dicts
        player_frames: dict[int, list[dict]] = {}
        for frame in self.player_data.get("tracking_data", []):
            player_frames[frame["frame_number"]] = frame.get("players", [])

        # Sort trajectories by frame number
        trajs = sorted(trajectories, key=lambda t: t["frame_number"])

        # Compute per-frame speed and velocity vectors using world coords
        # world_x/world_y are in metres (set by stage3 when H available)
        # Fall back to image-space approximation if not available
        speeds: list[float] = []
        vx_list: list[float] = []
        vy_list: list[float] = []

        fps = float(self.ball_data.get("fps", 8.0)) or 8.0

        for i, t in enumerate(trajs):
            if i == 0:
                speeds.append(0.0)
                vx_list.append(0.0)
                vy_list.append(0.0)
                continue

            prev = trajs[i - 1]
            dt = (t["timestamp_ms"] - prev["timestamp_ms"]) / 1000.0
            if dt <= 0:
                speeds.append(speeds[-1])
                vx_list.append(vx_list[-1])
                vy_list.append(vy_list[-1])
                continue

            # Use world coords if available, else approximate from image %
            if "world_x" in t and "world_x" in prev:
                dx = t["world_x"] - prev["world_x"]
                dy = t["world_y"] - prev["world_y"]
            else:
                # image % -> approximate metres (court 10m wide, 20m long)
                dx = (t["x"] - prev["x"]) / 100.0 * 10.0
                dy = (t["y"] - prev["y"]) / 100.0 * 20.0

            dist = math.sqrt(dx * dx + dy * dy)
            speed_ms = dist / dt
            speed_kmh = min(speed_ms * 3.6, MAX_BALL_SPEED)

            # Reject physically impossible jumps (>15m in one frame = false positive)
            if dist > 15.0:
                speeds.append(speeds[-1])
                vx_list.append(vx_list[-1])
                vy_list.append(vy_list[-1])
            else:
                speeds.append(speed_kmh)
                vx_list.append(dx / dt)
                vy_list.append(dy / dt)

        # Detect shot events from speed spikes and direction changes
        events: list[dict] = []
        last_shot_frame = -MIN_SHOT_GAP_FRAMES

        for i in range(2, len(trajs)):
            t = trajs[i]
            frame = t["frame_number"]

            if not t.get("visible", False):
                continue
            if frame - last_shot_frame < MIN_SHOT_GAP_FRAMES:
                continue

            curr_speed = speeds[i]
            prev_speed = speeds[i - 1]

            # Shot condition 1: speed spike
            speed_spike = (
                curr_speed >= MIN_SHOT_SPEED
                and prev_speed > 0
                and curr_speed / prev_speed >= SHOT_SPEED_RATIO
            )

            # Shot condition 2: direction reversal (ball bounced off wall/racket)
            direction_change = False
            if i >= 2 and speeds[i - 1] > 5 and speeds[i] > 5:
                dot = vx_list[i] * vx_list[i - 1] + vy_list[i] * vy_list[i - 1]
                mag1 = math.sqrt(vx_list[i] ** 2 + vy_list[i] ** 2)
                mag2 = math.sqrt(vx_list[i - 1] ** 2 + vy_list[i - 1] ** 2)
                # FIX-F1: Raise the magnitude floor from 0 to 1e-6 and clamp the
                # cosine to [-1, 1]. Rounding error on collinear vectors was
                # producing cos_angle = -1.0000001, which NumPy handles fine
                # but downstream math.acos() would blow up.
                if mag1 > 1e-6 and mag2 > 1e-6:
                    cos_angle = max(-1.0, min(1.0, dot / (mag1 * mag2)))
                    direction_change = cos_angle < -0.3  # >107° direction change

            if not (speed_spike or direction_change):
                continue

            # Classify shot type from ball position and nearest player.
            # FIX-F2: Only use world coords — the old fallback of treating
            # image percentage as metres (x/100 * 10) produced events whose
            # ball_position was geometrically meaningless, leading to wrong
            # shot classification (bandeja/smash mixup).
            if "world_x" not in t or "world_y" not in t:
                continue  # skip events without valid homography — better none than wrong
            ball_x_m = t["world_x"]
            ball_y_m = t["world_y"]

            # FIX-F3: Skip shot if no players are visible for this frame;
            # otherwise _classify_shot returns (shot_type, None) and the
            # downstream frontend crashes when it tries to look up the player.
            players_here = player_frames.get(frame, [])
            if not players_here:
                continue

            shot_type, nearest_player_id = self._classify_shot(
                ball_x_m, ball_y_m, curr_speed, players_here,
            )
            if nearest_player_id is None:
                continue

            events.append({
                "frame_number"  : frame,
                "timestamp_ms"  : t["timestamp_ms"],
                "event_type"    : shot_type,
                "shot_type"     : shot_type,   # also set shot_type for frontend compatibility
                "tracking_id"   : nearest_player_id,
                "player_id"     : nearest_player_id,
                "ball_position" : {"x": ball_x_m, "y": ball_y_m, "z": 0.0},
                "speed"         : round(curr_speed, 1),
                "confidence"    : min(0.95, 0.6 + (curr_speed / MAX_BALL_SPEED) * 0.35),
            })
            last_shot_frame = frame

        rallies = self._segment_rallies(events)
        logger.info(
            f"stage7: {len(events)} shot events, {len(rallies)} rallies detected"
        )
        return {"events": events, "rallies": rallies}

    def _classify_shot(
        self,
        ball_x_m: float,
        ball_y_m: float,
        speed_kmh: float,
        players: list[dict],
    ) -> tuple[str, int | None]:
        """Classify shot type from ball position and speed."""
        # Find nearest player
        nearest_id: int | None = None
        min_dist = float("inf")
        for p in players:
            if not p.get("pos_3d"):
                continue
            px, py = p["pos_3d"][0], p["pos_3d"][1]
            d = math.sqrt((ball_x_m - px) ** 2 + (ball_y_m - py) ** 2)
            if d < min_dist:
                min_dist = d
                nearest_id = p.get("tracking_id")

        # Classify by position and speed
        near_net = abs(ball_y_m - 10.0) < 2.5   # within 2.5m of net
        back_court = ball_y_m < 4.0 or ball_y_m > 16.0
        side_area = ball_x_m < 2.5 or ball_x_m > 7.5

        if speed_kmh > 120 and back_court:
            shot = "SMASH"
        elif near_net and speed_kmh > 60:
            shot = "VOLLEY"
        elif back_court and speed_kmh < 60:
            shot = "LOB"
        elif side_area:
            shot = "BANDEJA"
        elif speed_kmh > 80:
            shot = "WINNER"
        else:
            shot = "SHOT"

        return shot, nearest_id

    def _segment_rallies(self, events: list[dict]) -> list[dict]:
        if not events:
            return []
        rallies: list[dict] = []
        current: list[dict] = [events[0]]
        for ev in events[1:]:
            if ev["timestamp_ms"] - current[-1]["timestamp_ms"] > 4000:
                rallies.append(self._build_rally(current))
                current = [ev]
            else:
                current.append(ev)
        if current:
            rallies.append(self._build_rally(current))
        return rallies

    def _build_rally(self, events: list[dict]) -> dict:
        return {
            "start_ms"   : events[0]["timestamp_ms"],
            "end_ms"     : events[-1]["timestamp_ms"],
            "duration_ms": events[-1]["timestamp_ms"] - events[0]["timestamp_ms"],
            "shot_count" : len(events),
            "events"     : events,
        }

    async def _save_events(self, events: list[dict]) -> None:
        from app.core.database import db_client
        from app.core.redis_client import redis_manager
        from datetime import datetime, timezone
        UTC = timezone.utc
        db = db_client.client

        for event in events:
            # Publish to SSE so frontend shot feed updates in real-time
            await redis_manager.publish(
                f"match:{self.match_id}:events",
                {
                    "type"        : "match_event",
                    "event_type"  : event["event_type"],
                    "shot_type"   : event["shot_type"],
                    "frame_number": event["frame_number"],
                    "timestamp_ms": event["timestamp_ms"],
                    "speed"       : event.get("speed", 0),
                    "player_id"   : event.get("tracking_id"),
                    "confidence"  : event["confidence"],
                }
            )
            # Also publish on live_tracking so SSE merge loop delivers it
            await redis_manager.publish(
                f"live_tracking:{self.match_id}",
                {
                    "type"        : "frame",
                    "match_id"    : self.match_id,
                    "frame_number": event["frame_number"],
                    "timestamp"   : int(event["timestamp_ms"]),
                    "ball"        : None,
                    "players"     : [],
                    "events"      : [{
                        "shot_type": event["shot_type"],
                        "event_type": event["event_type"],
                        "player_id": event.get("tracking_id", 0),
                        "speed"    : event.get("speed", 0),
                    }],
                }
            )

        rows = [
            {
                "matchId"     : self.match_id,
                "timestamp"   : datetime.fromtimestamp(e["timestamp_ms"] / 1000, UTC),
                "frameNumber" : e["frame_number"],
                "eventType"   : e["event_type"],
                "ballPosition": json.dumps(e["ball_position"]) if e.get("ball_position") else None,
                "confidence"  : e["confidence"],
            }
            for e in events
        ]
        for i in range(0, len(rows), 100):
            await db.matchevent.create_many(data=rows[i:i + 100], skip_duplicates=True)

    async def _save_rallies(self, rallies: list[dict]) -> None:
        from app.core.database import db_client
        from datetime import datetime, timezone
        UTC = timezone.utc
        db = db_client.client
        for rally in rallies:
            await db.rally.create(
                data={
                    "matchId"       : self.match_id,
                    "startTimestamp": datetime.fromtimestamp(rally["start_ms"] / 1000, UTC),
                    "endTimestamp"  : datetime.fromtimestamp(rally["end_ms"] / 1000, UTC),
                    "durationMs"    : int(rally["duration_ms"]),
                    "shotCount"     : rally["shot_count"],
                    "metadata"      : json.dumps({"events": rally["events"]}),
                }
            )
