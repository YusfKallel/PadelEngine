"""Prisma database client lifecycle management."""
from __future__ import annotations

from prisma_client import Prisma


from app.core.logging import get_logger

log = get_logger(__name__)


class DatabaseClient:
    def __init__(self) -> None:
        self._client: Prisma | None = None

    async def connect(self) -> None:
        if self._client and self._client.is_connected():
            return  # idempotent — already connected, don't leak a second instance
        log.info("Connecting to PostgreSQL via Prisma...")
        self._client = Prisma()
        await self._client.connect()
        log.info("PostgreSQL connection established")

    async def disconnect(self) -> None:
        if self._client and self._client.is_connected():
            await self._client.disconnect()
            log.info("PostgreSQL connection closed")

    @property
    def client(self) -> Prisma:
        if self._client is None or not self._client.is_connected():
            raise RuntimeError("Database client not connected. Call connect() first.")
        return self._client


db_client = DatabaseClient()


def get_db() -> Prisma:
    """FastAPI dependency: returns the active Prisma client."""
    return db_client.client
