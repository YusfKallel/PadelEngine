"""Authentication & authorization endpoints."""
from __future__ import annotations

from datetime import timezone, datetime, timedelta
UTC = timezone.utc

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from pydantic import BaseModel, EmailStr, Field

from app.core.config import get_settings
from app.core.dependencies import CurrentUser, DB, Redis
from app.core.exceptions import (
    AccountInactiveError,
    EmailAlreadyExistsError,
    InvalidCredentialsError,
    TokenExpiredError,
)
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_reset_token,
    hash_password,
    verify_password,
)

settings = get_settings()
router = APIRouter()


# ─── Schemas ───────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=2, max_length=100)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES * 60


class RefreshRequest(BaseModel):
    refresh_token: str


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    new_password: str = Field(min_length=8)


# ─── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(payload: RegisterRequest, db: DB, redis: Redis) -> TokenResponse:
    existing = await db.user.find_unique(where={"email": payload.email})
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(EmailAlreadyExistsError()),
        )
    user = await db.user.create(
        data={
            "email": payload.email,
            "passwordHash": hash_password(payload.password),
            "name": payload.name,
        }
    )

    # Auto-create default Club + Court so the dashboard works immediately
    import re
    base_name = re.sub(r"[^a-z0-9]", "", payload.name.lower()) or "padel"
    slug = f"{base_name}-{user.id[:8]}"
    try:
        club = await db.club.create(
            data={
                "name": f"{payload.name}'s Club",
                "slug": slug,
                "location": "My City",
                "country": "ES",
                "ownerId": user.id,
            }
        )
        await db.clubmember.create(
            data={"clubId": club.id, "userId": user.id, "role": "ADMIN"}
        )
        await db.court.create(
            data={
                "clubId": club.id,
                "name": "Court 1",
                "surfaceType": "ARTIFICIAL_GRASS",
            }
        )
    except Exception:
        pass  # Club creation failure should not block registration

    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    try:
        await redis.store_refresh_token(
            user.id, refresh_token,
            ttl=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS * 86400
        )
    except Exception:
        pass  # Redis unavailable — token still returned (stateless JWT)
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, db: DB, redis: Redis) -> TokenResponse:
    user = await db.user.find_unique(where={"email": payload.email})
    if not user or not verify_password(payload.password, user.passwordHash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(InvalidCredentialsError()),
        )
    if not user.isActive:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(AccountInactiveError()),
        )
    await db.user.update(
        where={"id": user.id},
        data={"lastLoginAt": datetime.now(UTC)},
    )
    access_token = create_access_token(user.id)
    refresh_token = create_refresh_token(user.id)
    try:
        await redis.store_refresh_token(
            user.id, refresh_token,
            ttl=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS * 86400
        )
    except Exception:
        pass  # Redis issue — stateless JWT still valid
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)



@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(payload: RefreshRequest, db: DB, redis: Redis) -> TokenResponse:
    try:
        token_data = decode_token(payload.refresh_token, expected_type="refresh")
    except (InvalidCredentialsError, TokenExpiredError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc

    user_id = await redis.validate_refresh_token(payload.refresh_token)
    if not user_id or user_id != token_data["sub"]:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token has been revoked",
        )
    # Rotate refresh token
    await redis.revoke_refresh_token(payload.refresh_token)
    new_access = create_access_token(user_id)
    new_refresh = create_refresh_token(user_id)
    await redis.store_refresh_token(
        user_id, new_refresh,
        ttl=settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS * 86400
    )
    return TokenResponse(access_token=new_access, refresh_token=new_refresh)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT, response_model=None)
async def logout(payload: RefreshRequest, redis: Redis) -> None:
    await redis.revoke_refresh_token(payload.refresh_token)


@router.get("/me")
async def get_me(current_user: CurrentUser) -> dict:
    SENSITIVE = {"passwordHash", "resetToken", "resetTokenExp"}
    return {k: v for k, v in current_user.items() if k not in SENSITIVE}


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
async def forgot_password(
    payload: ForgotPasswordRequest,
    db: DB,
    background_tasks: BackgroundTasks,
) -> dict:
    user = await db.user.find_unique(where={"email": payload.email})
    if user:
        token = generate_reset_token()
        expires = datetime.now(UTC) + timedelta(hours=1)
        await db.user.update(
            where={"id": user.id},
            data={"resetToken": token, "resetTokenExp": expires},
        )
        # TODO: background_tasks.add_task(send_reset_email, user.email, token)
    return {"message": "If the email exists, a reset link has been sent"}


@router.post("/reset-password", status_code=status.HTTP_200_OK)
async def reset_password(payload: ResetPasswordRequest, db: DB) -> dict:
    user = await db.user.find_first(where={"resetToken": payload.token})
    if not user or not user.resetTokenExp:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid reset token")
    if datetime.now(UTC) > user.resetTokenExp.replace(tzinfo=UTC):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Reset token has expired")
    await db.user.update(
        where={"id": user.id},
        data={
            "passwordHash": hash_password(payload.new_password),
            "resetToken": None,
            "resetTokenExp": None,
        },
    )
    return {"message": "Password reset successfully"}
