"""Rate limiting middleware using Redis sliding window algorithm."""
from __future__ import annotations

import os
import time
from typing import Callable

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.core.logging import get_logger
from app.core.config import get_settings

log = get_logger(__name__)
settings = get_settings()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """
    Rate limiting middleware using sliding window algorithm.

    Limits requests per IP address or API key.
    Uses Redis for distributed rate limiting.
    In production, fails hard if Redis is unavailable.
    """

    def __init__(
        self,
        app: FastAPI,
        requests_per_second: float = 10.0,
        burst_size: int = 20,
        exclude_paths: list[str] | None = None,
    ) -> None:
        super().__init__(app)
        self.requests_per_second = requests_per_second
        self.burst_size = burst_size
        self.exclude_paths = exclude_paths or ["/health", "/docs", "/redoc", "/openapi.json"]

        # In-memory fallback for development only
        self._memory_store: dict[str, dict] = {}
        self._redis_available = True
        self._is_production = settings.APP_ENV == "production"
        
        # In production, verify Redis is available
        if self._is_production:
            log.info("Production mode: Rate limiting requires Redis")
    
    def _get_client_identifier(self, request: Request) -> str:
        """Get unique identifier for client (IP or API key)."""
        # Check for API key first
        api_key = request.headers.get("X-API-Key")
        if api_key:
            return f"api_key:{api_key}"
        
        # Fall back to IP address
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            ip = forwarded.split(",")[0].strip()
        else:
            ip = request.client.host if request.client else "unknown"
        
        return f"ip:{ip}"
    
    async def _check_rate_limit(self, key: str) -> tuple[bool, int, int]:
        """
        Check if request is allowed under rate limit.

        Returns:
            (is_allowed, remaining_requests, retry_after_seconds)
        """
        now = time.time()

        # Try Redis first
        if self._redis_available:
            try:
                from app.core.redis_client import redis_manager

                redis_key = f"rate_limit:{key}"

                # Get current state
                data = await redis_manager.get(redis_key)

                if data is None:
                    # Initialize with full bucket
                    tokens = self.burst_size
                    updated = now
                else:
                    tokens = data["tokens"]
                    updated = data["updated"]

                # Calculate tokens to add based on time elapsed
                elapsed = now - updated
                tokens_to_add = elapsed * self.requests_per_second
                tokens = min(self.burst_size, tokens + tokens_to_add)

                # Check if we have tokens available
                if tokens >= 1:
                    tokens -= 1
                    # Update Redis
                    await redis_manager.set(
                        redis_key,
                        {"tokens": tokens, "updated": now},
                        ttl=60,  # Key expires after 1 minute of inactivity
                    )
                    return True, int(tokens), 0
                else:
                    # Rate limited - calculate retry after
                    retry_after = int((1 - tokens) / self.requests_per_second) + 1
                    return False, 0, retry_after

            except Exception as e:
                log.warning(f"Redis rate limit failed: {e}")
                self._redis_available = False
                
                # In production, fail hard if Redis becomes unavailable
                if self._is_production:
                    log.error("PRODUCTION: Redis unavailable for rate limiting - rejecting request")
                    return False, 0, 60  # Block for 60 seconds

        # In-memory fallback for development only
        if self._is_production:
            # Should not reach here in production, but block if it does
            log.error("PRODUCTION: Using in-memory rate limiting - this should not happen")
            return False, 0, 60
            
        if key not in self._memory_store:
            self._memory_store[key] = {"tokens": self.burst_size, "updated": now}

        state = self._memory_store[key]
        elapsed = now - state["updated"]
        tokens_to_add = elapsed * self.requests_per_second
        state["tokens"] = min(self.burst_size, state["tokens"] + tokens_to_add)
        state["updated"] = now

        if state["tokens"] >= 1:
            state["tokens"] -= 1
            return True, int(state["tokens"]), 0
        else:
            retry_after = int((1 - state["tokens"]) / self.requests_per_second) + 1
            return False, 0, retry_after
    
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Response],
    ) -> Response:
        # Skip rate limiting for excluded paths AND OPTIONS requests (CORS preflight)
        if request.method == "OPTIONS":
            return await call_next(request)
        
        if any(request.url.path.startswith(path) for path in self.exclude_paths):
            return await call_next(request)
        
        # Get client identifier
        client_id = self._get_client_identifier(request)
        
        # Check rate limit
        allowed, remaining, retry_after = await self._check_rate_limit(client_id)
        
        if not allowed:
            log.warning(f"Rate limit exceeded: client={client_id}, path={request.url.path}")
            return JSONResponse(
                status_code=429,
                content={
                    "error": "Rate limit exceeded",
                    "message": "Too many requests. Please try again later.",
                    "retry_after": retry_after,
                },
                headers={
                    "Retry-After": str(retry_after),
                    "X-RateLimit-Limit": str(self.burst_size),
                    "X-RateLimit-Remaining": "0",
                },
            )
        
        # Process request
        response = await call_next(request)
        
        # Add rate limit headers to response
        response.headers["X-RateLimit-Limit"] = str(self.burst_size)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        
        return response


def setup_rate_limiting(
    app: FastAPI,
    requests_per_second: float = 10.0,
    burst_size: int = 20,
) -> None:
    """
    Add rate limiting middleware to FastAPI app.
    
    Args:
        app: FastAPI application
        requests_per_second: Sustained request rate
        burst_size: Maximum burst size
    """
    app.add_middleware(
        RateLimitMiddleware,
        requests_per_second=requests_per_second,
        burst_size=burst_size,
        exclude_paths=["/health", "/media", "/docs", "/redoc", "/openapi.json", "/metrics",
                       "/api/v1/stream-json", "/api/v1/stream-events",
                       "/api/v1/stream-stats", "/api/v1/ws"],
    )
    log.info(f"Rate limiting enabled: {requests_per_second} req/s, burst={burst_size}")
