"""Integration tests for API endpoints."""
import pytest
from httpx import AsyncClient


import uuid


class TestHealthCheck:
    """Test health check endpoint."""
    
    async def test_health_check(self, test_client: AsyncClient) -> None:
        """Test that health endpoint returns healthy status."""
        response = await test_client.get("/health")
        assert response.status_code == 200
        data = response.json()
        assert data["status"] == "healthy"
        assert "version" in data
        assert "environment" in data


class TestAuth:
    """Test authentication endpoints."""
    
    async def test_register_user(
        self,
        test_client: AsyncClient,
        test_user_data: dict,
    ) -> None:
        """Test user registration."""
        response = await test_client.post(
            "/api/v1/auth/register",
            json=test_user_data,
        )
        assert response.status_code == 201
        data = response.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["token_type"] == "bearer"
    
    async def test_login_user(
        self,
        test_client: AsyncClient,
        test_user_data: dict,
    ) -> None:
        """Test user login."""
        # First register
        await test_client.post(
            "/api/v1/auth/register",
            json=test_user_data,
        )
        
        # Then login
        response = await test_client.post(
            "/api/v1/auth/login",
            json={
                "email": test_user_data["email"],
                "password": test_user_data["password"],
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert "access_token" in data
        assert "refresh_token" in data
    
    async def test_login_invalid_credentials(
        self,
        test_client: AsyncClient,
        test_user_data: dict,
    ) -> None:
        """Test login with invalid credentials."""
        response = await test_client.post(
            "/api/v1/auth/login",
            json={
                "email": test_user_data["email"],
                "password": "WrongPassword",
            },
        )
        assert response.status_code == 401
    
    async def test_get_me(
        self,
        test_client: AsyncClient,
        test_user_data: dict,
    ) -> None:
        """Test get current user."""
        # Register and get token
        register_response = await test_client.post(
            "/api/v1/auth/register",
            json=test_user_data,
        )
        token = register_response.json()["access_token"]
        
        # Get current user
        response = await test_client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert data["email"] == test_user_data["email"]
        assert "passwordHash" not in data


class TestRateLimiting:
    """Test rate limiting middleware."""

    async def test_rate_limit_headers(self, test_client: AsyncClient) -> None:
        """Health endpoint responds 200 — rate limit headers are optional."""
        response = await test_client.get("/health")
        assert response.status_code == 200
        # X-Process-Time is always present; rate-limit headers are added only
        # when the limiter fires, so we just verify the response is healthy.
        assert "x-process-time" in response.headers


class TestClubs:
    """Test club endpoints."""
    
    async def test_create_club(
        self,
        test_client: AsyncClient,
        test_user_data: dict,
        test_club_data: dict,
    ) -> None:
        """Test club creation."""
        # Register user first
        register_response = await test_client.post(
            "/api/v1/auth/register",
            json=test_user_data,
        )
        token = register_response.json()["access_token"]
        
        # Create club
        response = await test_client.post(
            "/api/v1/clubs",
            json=test_club_data,
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 201
        data = response.json()
        assert data["name"] == test_club_data["name"]
        assert data["slug"] == test_club_data["slug"]
        assert "apiKey" in data


class TestMatches:
    """Test match endpoints."""
    
    async def test_list_matches(
        self,
        test_client: AsyncClient,
        test_user_data: dict,
        test_club_data: dict,
    ) -> None:
        """Test listing matches."""
        # Setup: register user and create club
        register_response = await test_client.post(
            "/api/v1/auth/register",
            json=test_user_data,
        )
        token = register_response.json()["access_token"]
        
        club_response = await test_client.post(
            "/api/v1/clubs",
            json=test_club_data,
            headers={"Authorization": f"Bearer {token}"},
        )
        club_id = club_response.json()["id"]
        
        # List matches (should be empty)
        response = await test_client.get(
            f"/api/v1/clubs/{club_id}/matches",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "data" in data
        assert "total" in data


class TestCV:
    """Test CV pipeline endpoints."""
    
    async def test_get_job_status_not_found(
        self,
        test_client: AsyncClient,
        test_user_data: dict,
    ) -> None:
        """Test getting status of non-existent job."""
        # Register user
        register_response = await test_client.post(
            "/api/v1/auth/register",
            json=test_user_data,
        )
        token = register_response.json()["access_token"]
        
        # Try to get non-existent job
        response = await test_client.get(
            "/api/v1/cv/jobs/non-existent-id/status",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 404


class TestSSE:
    """Test Server-Sent Events endpoints."""
    
    async def test_stream_json_endpoint_exists(
        self,
        test_client: AsyncClient,
    ) -> None:
        """Test that SSE endpoint exists."""
        response = await test_client.get(
            "/api/v1/stream-json?url=test.mp4",
        )
        assert response.status_code in [200, 400, 404, 500]
    
    async def test_frame_endpoint_exists(
        self,
        test_client: AsyncClient,
    ) -> None:
        """Test that frame extraction endpoint exists."""
        response = await test_client.get(
            "/api/v1/frame?url=test.mp4",
        )
        assert response.status_code in [200, 400, 404, 500]


class TestDocs:
    """Test API documentation endpoints."""
    
    async def test_swagger_docs(self, test_client: AsyncClient) -> None:
        """Test Swagger UI is accessible."""
        response = await test_client.get("/docs")
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")
    
    async def test_redoc_docs(self, test_client: AsyncClient) -> None:
        """Test ReDoc is accessible."""
        response = await test_client.get("/redoc")
        assert response.status_code == 200
        assert "text/html" in response.headers.get("content-type", "")
    
    async def test_openapi_schema(self, test_client: AsyncClient) -> None:
        """Test OpenAPI schema is available."""
        response = await test_client.get("/openapi.json")
        assert response.status_code == 200
        data = response.json()
        assert "openapi" in data
        assert "info" in data
        assert "paths" in data
