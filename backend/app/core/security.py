"""JWT, password hashing, and API key utilities."""
from __future__ import annotations

import secrets
import string
from datetime import timezone, datetime, timedelta
UTC = timezone.utc
from typing import Any

from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import get_settings
from app.core.exceptions import InvalidCredentialsError, TokenExpiredError

settings = get_settings()

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


# ─── Password ──────────────────────────────────────────────────────────────────

def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


# ─── JWT ───────────────────────────────────────────────────────────────────────

def create_access_token(subject: str, extra_claims: dict[str, Any] | None = None) -> str:
    expire = datetime.now(UTC) + timedelta(
        minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
    )
    payload: dict[str, Any] = {
        "sub": subject,
        "exp": expire,
        "iat": datetime.now(UTC),
        "type": "access",
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(subject: str) -> str:
    expire = datetime.now(UTC) + timedelta(days=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS)
    payload: dict[str, Any] = {
        "sub": subject,
        "exp": expire,
        "iat": datetime.now(UTC),
        "type": "refresh",
        "jti": secrets.token_urlsafe(16),  # JWT ID to support revocation
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str, expected_type: str = "access") -> dict[str, Any]:
    try:
        payload = jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
        if payload.get("type") != expected_type:
            raise InvalidCredentialsError("Invalid token type")
        return payload
    except JWTError as exc:
        msg = str(exc)
        if "expired" in msg.lower():
            raise TokenExpiredError("Token has expired") from exc
        raise InvalidCredentialsError("Invalid or malformed token") from exc


# ─── API Key ───────────────────────────────────────────────────────────────────

_API_KEY_CHARS = string.ascii_letters + string.digits


def generate_api_key(prefix: str = "pe") -> str:
    """Generate a secure API key in the format pe_<48 random chars>."""
    body = "".join(secrets.choice(_API_KEY_CHARS) for _ in range(48))
    return f"{prefix}_{body}"


# ─── Password Reset Token ──────────────────────────────────────────────────────

def generate_reset_token() -> str:
    return secrets.token_urlsafe(32)
