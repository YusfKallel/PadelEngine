"""FastAPI dependency injection functions (auth, DB, Redis, RBAC)."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer, APIKeyHeader

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import (
    AccountInactiveError,
    InvalidCredentialsError,
    PermissionDeniedError,
    TokenExpiredError,
)
from app.core.redis_client import RedisManager, get_redis
from app.core.security import decode_token
from prisma_client import Prisma


settings = get_settings()

_bearer = HTTPBearer(auto_error=False)
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


# ─── Token extraction ──────────────────────────────────────────────────────────

async def _get_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Security(_bearer),
    api_key: str | None = Security(_api_key_header),
    db: Prisma = Depends(get_db),
    redis: RedisManager = Depends(get_redis),
) -> str:
    """Resolve user_id from JWT Bearer token or API key."""
    if credentials:
        try:
            payload = decode_token(credentials.credentials, expected_type="access")
            return payload["sub"]
        except (InvalidCredentialsError, TokenExpiredError) as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=str(exc),
                headers={"WWW-Authenticate": "Bearer"},
            ) from exc

    if api_key:
        club = await db.club.find_first(where={"apiKey": api_key, "isActive": True})
        if club:
            return f"api_key:{club.id}"
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid API key",
        )

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    user_id: str = Depends(_get_current_user_id),
    db: Prisma = Depends(get_db),
) -> dict:
    """Return the full current user record."""
    if user_id.startswith("api_key:"):
        return {"id": user_id, "role": "api_key", "isActive": True}
    user = await db.user.find_unique(where={"id": user_id})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
        )
    if not user.isActive:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(AccountInactiveError()),
        )
    return dict(user)


async def get_current_superadmin(
    current_user: dict = Depends(get_current_user),
) -> dict:
    if not current_user.get("isSuperAdmin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmin privileges required",
        )
    return current_user


def require_club_role(*roles: str):
    """Dependency factory: check user has one of the given roles in a club."""
    async def _check(
        club_id: str,
        current_user: dict = Depends(get_current_user),
        db: Prisma = Depends(get_db),
    ) -> dict:
        if current_user.get("isSuperAdmin"):
            return current_user
        membership = await db.clubmember.find_first(
            where={"clubId": club_id, "userId": current_user["id"]}
        )
        if not membership or membership.role not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"One of these roles required: {', '.join(roles)}",
            )
        return current_user
    return _check


# ─── Typed annotation aliases ──────────────────────────────────────────────────
CurrentUser = Annotated[dict, Depends(get_current_user)]
SuperAdmin = Annotated[dict, Depends(get_current_superadmin)]
DB = Annotated[Prisma, Depends(get_db)]
Redis = Annotated[RedisManager, Depends(get_redis)]
