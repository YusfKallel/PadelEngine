"""WebSocket connection manager — room-based subscriptions with throttling."""
from __future__ import annotations

import asyncio
import time
from collections import defaultdict
from typing import Any

import msgpack
from fastapi import WebSocket
from loguru import logger


class ConnectionManager:
    """Manages WebSocket connections grouped by match rooms."""

    def __init__(self) -> None:
        # {match_id: {connection_type: [WebSocket]}}
        self._rooms: dict[str, dict[str, list[WebSocket]]] = defaultdict(
            lambda: defaultdict(list)
        )
        # Rate limiting: track last send time per connection
        self._last_send: dict[int, float] = {}

    async def connect(
        self, websocket: WebSocket, match_id: str, channel: str
    ) -> None:
        await websocket.accept()
        self._rooms[match_id][channel].append(websocket)
        logger.info(f"WS connected: match={match_id} channel={channel}")

    async def disconnect(
        self, websocket: WebSocket, match_id: str, channel: str
    ) -> None:
        room = self._rooms.get(match_id, {}).get(channel, [])
        if websocket in room:
            room.remove(websocket)
        self._last_send.pop(id(websocket), None)
        logger.info(f"WS disconnected: match={match_id} channel={channel}")

    async def broadcast(
        self,
        match_id: str,
        channel: str,
        data: Any,
        binary: bool = True,
        min_interval_ms: float = 33.0,  # ~30fps max rate
    ) -> None:
        """Broadcast to all connections in a room with throttling."""
        connections = list(self._rooms.get(match_id, {}).get(channel, []))
        if not connections:
            return

        now = time.monotonic()
        payload = msgpack.packb(data, use_bin_type=True) if binary else None

        dead: list[WebSocket] = []
        for ws in connections:
            ws_id = id(ws)
            last = self._last_send.get(ws_id, 0.0)
            if now - last < min_interval_ms / 1000.0:
                continue  # throttle — skip this tick
            try:
                if binary and payload:
                    await ws.send_bytes(payload)
                else:
                    await ws.send_json(data)
                self._last_send[ws_id] = now
            except Exception:
                dead.append(ws)

        for ws in dead:
            await self.disconnect(ws, match_id, channel)

    async def send_personal(self, websocket: WebSocket, data: Any, binary: bool = True) -> None:
        try:
            if binary:
                await websocket.send_bytes(msgpack.packb(data, use_bin_type=True))
            else:
                await websocket.send_json(data)
        except Exception:
            pass

    def get_connection_count(self, match_id: str) -> int:
        return sum(len(v) for v in self._rooms.get(match_id, {}).values())


ws_manager = ConnectionManager()
