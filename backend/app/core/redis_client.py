"""Async Redis client manager - falls back to fakeredis when real Redis is unavailable."""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator

from app.core.config import get_settings
from app.core.logging import get_logger

settings = get_settings()
log = get_logger(__name__)

# Cache TTL constants (seconds)
TTL_SHORT = 60          # 1 minute
TTL_MEDIUM = 300        # 5 minutes
TTL_LONG = 3600         # 1 hour
TTL_DAY = 86400         # 24 hours

# BUG-FIX: Instance-level fake pubsub registry (was module-level, leaked across requests).
# Moved inside RedisManager so each manager instance has its own registry.
# This prevents cross-match message delivery and unbounded memory growth.


class RedisManager:
    def __init__(self) -> None:
        self._client = None
        self._pubsub_client = None
        self._is_fake = False
        # Instance-level fake pubsub registry — prevents cross-request leaks
        self._fake_pubsub_queues: dict[str, list[asyncio.Queue]] = {}

    async def connect(self) -> None:
        # The desktop build runs offline without a separate Redis service.
        # fakeredis preserves the cache and pub/sub interfaces in-process.
        if __import__("os").getenv("DESKTOP_MODE") == "1":
            import fakeredis.aioredis as fakeredis_async
            self._client = fakeredis_async.FakeRedis(decode_responses=True)
            self._pubsub_client = fakeredis_async.FakeRedis(decode_responses=True)
            self._is_fake = True
            log.info("In-memory Redis started for desktop mode")
            return
        # First try real Redis
        try:
            import redis.asyncio as aioredis
            client = aioredis.from_url(
                settings.REDIS_URL,
                encoding="utf-8",
                decode_responses=True,
                max_connections=20,
                socket_connect_timeout=2,
                socket_timeout=2,
            )
            await client.ping()
            self._client = client
            self._pubsub_client = aioredis.from_url(
                settings.REDIS_URL,
                encoding="utf-8",
                decode_responses=True,
            )
            self._is_fake = False
            log.info("Redis connection established (real server)")
        except Exception as real_err:
            # Fall back to fakeredis for local development
            log.warning(f"Real Redis unavailable ({real_err}), falling back to in-memory fakeredis")
            try:
                import fakeredis.aioredis as fakeredis_async
                self._client = fakeredis_async.FakeRedis(decode_responses=True)
                self._pubsub_client = fakeredis_async.FakeRedis(decode_responses=True)
                self._is_fake = True
                log.info("In-memory fakeredis started (local dev mode)")
            except ImportError:
                log.warning("fakeredis not installed either — Redis features will be limited")
                self._client = None
                self._is_fake = True

    async def disconnect(self) -> None:
        try:
            if self._client and not self._is_fake:
                await self._client.aclose()
            if self._pubsub_client and not self._is_fake:
                await self._pubsub_client.aclose()
        except Exception:
            pass

    @property
    def client(self):
        if self._client is None:
            raise RuntimeError("Redis client not connected")
        return self._client

    # ── Cache helpers ────────────────────────────────────────────────────────

    async def get(self, key: str) -> Any | None:
        try:
            raw = await self.client.get(key)
            if raw is None:
                return None
            return json.loads(raw)
        except Exception:
            return None

    async def set(self, key: str, value: Any, ttl: int = TTL_MEDIUM) -> None:
        try:
            await self.client.setex(key, ttl, json.dumps(value, default=str))
        except Exception:
            pass

    async def delete(self, *keys: str) -> int:
        try:
            return await self.client.delete(*keys)
        except Exception:
            return 0

    async def exists(self, key: str) -> bool:
        try:
            return bool(await self.client.exists(key))
        except Exception:
            return False

    async def increment(self, key: str, amount: int = 1) -> int:
        try:
            return await self.client.incrby(key, amount)
        except Exception:
            return 0

    async def expire(self, key: str, ttl: int) -> None:
        try:
            await self.client.expire(key, ttl)
        except Exception:
            pass

    # ── Pub/Sub helpers ──────────────────────────────────────────────────────

    async def publish(self, channel: str, message: Any) -> int:
        try:
            if self._client is None:
                await self.connect()
            encoded = json.dumps(message, default=str)
            if self._is_fake:
                queues = self._fake_pubsub_queues.get(channel, [])
                for q in list(queues):
                    try:
                        q.put_nowait({"data": encoded, "channel": channel})
                    except asyncio.QueueFull:
                        pass
                return len(queues)
            return await self.client.publish(channel, encoded)
        except Exception:
            return 0

    async def subscribe(self, *channels: str):
        try:
            if self._is_fake:
                q: asyncio.Queue = asyncio.Queue(maxsize=512)
                for ch in channels:
                    self._fake_pubsub_queues.setdefault(ch, []).append(q)
                return _FakePubSub(q, channels, self._fake_pubsub_queues)
            pubsub = self._pubsub_client.pubsub()
            await pubsub.subscribe(*channels)
            return pubsub
        except Exception:
            return None

    # ── Rate limiting (sliding window) ───────────────────────────────────────

    async def check_rate_limit(
        self, key: str, limit: int, window_seconds: int
    ) -> tuple[bool, int]:
        """Returns (is_allowed, remaining_count)."""
        try:
            current = await self.client.incr(key)
            if current == 1:
                await self.client.expire(key, window_seconds)
            remaining = max(0, limit - current)
            return current <= limit, remaining
        except Exception:
            return True, limit  # Allow on error

    # ── Session management ───────────────────────────────────────────────────

    async def store_refresh_token(self, user_id: str, token: str, ttl: int) -> None:
        key = f"refresh_token:{token}"
        await self.set(key, {"user_id": user_id}, ttl=ttl)

    async def validate_refresh_token(self, token: str) -> str | None:
        data = await self.get(f"refresh_token:{token}")
        return data["user_id"] if data else None

    async def revoke_refresh_token(self, token: str) -> None:
        await self.delete(f"refresh_token:{token}")

    # ── Live match state caching ──────────────────────────────────────────────

    async def set_live_frame(self, match_id: str, frame_data: dict) -> None:
        key = f"live_frame:{match_id}"
        await self.set(key, frame_data, ttl=10)  # 10s rolling window

    async def get_live_frame(self, match_id: str) -> dict | None:
        return await self.get(f"live_frame:{match_id}")


class _FakePubSub:
    """BUG-FIX (Bug 4): asyncio.Queue-backed PubSub shim for fakeredis mode.

    Provides the same `listen()` async generator interface as redis.asyncio PubSub
    so the SSE coroutine can use it transparently.
    """

    def __init__(
        self,
        queue: asyncio.Queue,
        channels: tuple[str, ...],
        registry: dict[str, list[asyncio.Queue]],
    ) -> None:
        self._queue = queue
        self._channels = channels
        self._registry = registry
        self._closed = False

    async def listen(self):
        """Yield messages from the queue in the redis-py message format."""
        # Yield subscribe confirmation messages first
        for ch in self._channels:
            yield {
                "type": "subscribe",
                "pattern": None,
                "channel": ch,
                "data": 1,
            }
        # Then deliver real messages
        while not self._closed:
            try:
                msg = await asyncio.wait_for(self._queue.get(), timeout=0.5)
                if msg is None:
                    break
                yield {
                    "type": "message",
                    "pattern": None,
                    "channel": msg.get("channel", ""),
                    "data": msg.get("data", ""),
                }
            except asyncio.TimeoutError:
                # No data yet — yield nothing, let caller loop
                continue
            except Exception:
                break

    async def unsubscribe(self, *channels: str) -> None:
        self._closed = True
        # Remove our queue from the registry
        for ch in channels or self._channels:
            if ch in self._registry:
                try:
                    self._registry[ch].remove(self._queue)
                except ValueError:
                    pass

    async def aclose(self) -> None:
        await self.unsubscribe()


redis_manager = RedisManager()



def get_redis() -> RedisManager:
    """FastAPI dependency: returns the active Redis manager."""
    return redis_manager
