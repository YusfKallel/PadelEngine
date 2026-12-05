import uuid
"""Pytest configuration and fixtures for integration tests."""
import asyncio
import os
import pytest
from typing import AsyncGenerator, Generator
from httpx import AsyncClient, ASGITransport

from app.main import app
from app.core.config import get_settings
from app.core.database import db_client
from app.core.redis_client import redis_manager


settings = get_settings()


@pytest.fixture(scope="session")
def event_loop() -> Generator[asyncio.AbstractEventLoop, None, None]:
    """Create event loop for async tests."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="function")
async def test_client() -> AsyncGenerator[AsyncClient, None]:
    """Create async test client with DB connected."""
    await db_client.connect()
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as ac:
        yield ac
    await db_client.disconnect()


@pytest.fixture(scope="function")
async def db() -> None:
    """Set up and tear down database connection."""
    await db_client.connect()
    yield
    await db_client.disconnect()


@pytest.fixture(scope="function")
async def redis() -> None:
    """Set up and tear down Redis connection."""
    await redis_manager.connect()
    yield
    await redis_manager.disconnect()


@pytest.fixture
def test_user_data() -> dict:
    """Test user data fixture — unique email per test run."""
    uid = uuid.uuid4().hex[:8]
    return {
        "email": f"test_{uid}@example.com",
        "password": "TestPassword123!",
        "name": "Test User",
    }


@pytest.fixture
def test_club_data() -> dict:
    """Test club data fixture — unique slug per test run."""
    uid = uuid.uuid4().hex[:8]
    return {
        "name": "Test Padel Club",
        "slug": f"test-padel-{uid}",
        "description": "A test club",
        "location": "Madrid, Spain",
        "country": "ES",
        "timezone": "Europe/Madrid",
    }


@pytest.fixture
def test_match_data() -> dict:
    """Test match data fixture."""
    return {
        "courtId": "test-court-id",
        "title": "Test Match",
        "scheduledAt": "2026-03-17T10:00:00Z",
        "videoSourceType": "UPLOAD",
    }
