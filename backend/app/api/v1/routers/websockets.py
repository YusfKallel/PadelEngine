"""WebSocket endpoints — live tracking, events, stats, video-sync."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from loguru import logger

from app.core.redis_client import redis_manager
from app.services.websocket_manager import ws_manager

router = APIRouter()


@router.websocket("/ws/matches/{match_id}/live-tracking")
async def ws_live_tracking(websocket: WebSocket, match_id: str) -> None:
    """
    Streams merged ball + player positions at up to 30fps.
    Subscribes to BOTH live_tracking (ball) and live_players (players) channels
    and merges by frame_number — mirroring the SSE merge logic.
    """
    import json as _json
    import time as _time

    await ws_manager.connect(websocket, match_id, "live-tracking")
    ball_pubsub   = await redis_manager.subscribe(f"live_tracking:{match_id}")
    player_pubsub = await redis_manager.subscribe(f"live_players:{match_id}")

    q: asyncio.Queue = asyncio.Queue(maxsize=512)
    frame_buf: dict = {}
    MERGE_TTL = 0.25

    async def _drain(pubsub, is_ball: bool) -> None:
        try:
            async for msg in pubsub.listen():
                if msg.get("type") == "message":
                    try: await q.put((is_ball, _json.loads(msg["data"])))
                    except Exception: pass
        except Exception: pass
        finally: await q.put(None)

    t1 = asyncio.create_task(_drain(ball_pubsub, True))
    t2 = asyncio.create_task(_drain(player_pubsub, False))
    done_count = 0

    try:
        while True:
            try:
                item = await asyncio.wait_for(q.get(), timeout=MERGE_TTL)
            except asyncio.TimeoutError:
                item = None

            # flush stale
            cutoff = _time.monotonic() - MERGE_TTL
            for fno in [f for f, b in frame_buf.items() if b.get("_at", 0) < cutoff]:
                buf = frame_buf.pop(fno)
                out = {k: v for k, v in buf.items() if not k.startswith("_")}
                await ws_manager.send_personal(websocket, out, binary=True)

            if item is None:
                done_count += 1
                if done_count >= 2: break
                continue

            is_ball, data = item
            fno = data.get("frame_number", -1)
            if fno not in frame_buf:
                frame_buf[fno] = {"match_id": match_id, "frame_number": fno,
                                  "timestamp": data.get("timestamp", 0),
                                  "ball": None, "players": [], "events": [],
                                  "_has_ball": False, "_has_players": False,
                                  "_at": _time.monotonic()}
            buf = frame_buf[fno]
            if is_ball:
                buf["ball"] = data.get("ball"); buf["events"] = data.get("events", []); buf["_has_ball"] = True
            else:
                buf["players"] = data.get("players", []); buf["_has_players"] = True
            if buf["_has_ball"] and buf["_has_players"]:
                out = {k: v for k, v in frame_buf.pop(fno).items() if not k.startswith("_")}
                await ws_manager.send_personal(websocket, out, binary=True)

    except WebSocketDisconnect:
        logger.info(f"WS live-tracking disconnected: match={match_id}")
    except Exception as exc:
        logger.error(f"WS live-tracking error: {exc}")
    finally:
        t1.cancel(); t2.cancel()
        await ws_manager.disconnect(websocket, match_id, "live-tracking")
        for ps in (ball_pubsub, player_pubsub):
            try: await ps.aclose()
            except Exception: pass


@router.websocket("/ws/matches/{match_id}/events")
async def ws_match_events(websocket: WebSocket, match_id: str) -> None:
    """
    Streams live match events (shots, points, errors) as JSON.
    """
    await ws_manager.connect(websocket, match_id, "events")
    pubsub = await redis_manager.subscribe(f"match:{match_id}:events")
    try:
        async for message in pubsub.listen():
            if message["type"] == "message":
                data = __import__("json").loads(message["data"])
                await websocket.send_json(data)
    except WebSocketDisconnect:
        logger.info(f"Client disconnected from events: match={match_id}")
    except Exception as exc:
        logger.error(f"WS events error: {exc}")
    finally:
        await ws_manager.disconnect(websocket, match_id, "events")
        await pubsub.unsubscribe(f"match:{match_id}:events")
        await pubsub.aclose()


@router.websocket("/ws/matches/{match_id}/stats")
async def ws_live_stats(websocket: WebSocket, match_id: str) -> None:
    """
    Streams real-time statistics updates (aggregated, updated every 5 seconds).
    """
    await ws_manager.connect(websocket, match_id, "stats")
    pubsub = await redis_manager.subscribe(f"match:{match_id}:stats")
    # Also send the latest cached stats immediately on connect
    cached = await redis_manager.get(f"analytics:summary:{match_id}")
    if cached:
        await websocket.send_json({"type": "stats_snapshot", "data": cached})
    try:
        async for message in pubsub.listen():
            if message["type"] == "message":
                data = __import__("json").loads(message["data"])
                await websocket.send_json(data)
    except WebSocketDisconnect:
        logger.info(f"Client disconnected from stats: match={match_id}")
    except Exception as exc:
        logger.error(f"WS stats error: {exc}")
    finally:
        await ws_manager.disconnect(websocket, match_id, "stats")
        await pubsub.unsubscribe(f"match:{match_id}:stats")
        await pubsub.aclose()


@router.websocket("/ws/matches/{match_id}/video-sync")
async def ws_video_sync(websocket: WebSocket, match_id: str) -> None:
    """
    Video frame synchronization channel — syncs playback position across clients.
    Client sends: {action: "seek"|"play"|"pause", position_ms: int}
    Server broadcasts: {action, position_ms, timestamp}
    """
    await ws_manager.connect(websocket, match_id, "video-sync")
    try:
        while True:
            data: dict[str, Any] = await websocket.receive_json()
            # Broadcast to all other viewers in the same match room
            await ws_manager.broadcast(match_id, "video-sync", data, binary=False)
    except WebSocketDisconnect:
        logger.info(f"Client disconnected from video-sync: match={match_id}")
    except Exception as exc:
        logger.error(f"WS video-sync error: {exc}")
    finally:
        await ws_manager.disconnect(websocket, match_id, "video-sync")
