"""Typed exception hierarchy for PadelEngine."""
from __future__ import annotations

from fastapi import status


class PadelEngineError(Exception):
    """Base exception for all PadelEngine errors."""
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = "An internal error occurred"

    def __init__(self, detail: str | None = None) -> None:
        self.detail = detail or self.__class__.detail
        super().__init__(self.detail)


# ─── Auth ──────────────────────────────────────────────────────────────────────
class AuthError(PadelEngineError):
    status_code = status.HTTP_401_UNAUTHORIZED
    detail = "Authentication failed"

class InvalidCredentialsError(AuthError):
    detail = "Invalid credentials"

class TokenExpiredError(AuthError):
    detail = "Token has expired"

class PermissionDeniedError(PadelEngineError):
    status_code = status.HTTP_403_FORBIDDEN
    detail = "Permission denied"

class AccountInactiveError(AuthError):
    detail = "Account is inactive or suspended"


# ─── Resource ──────────────────────────────────────────────────────────────────
class NotFoundError(PadelEngineError):
    status_code = status.HTTP_404_NOT_FOUND
    detail = "Resource not found"

class ClubNotFoundError(NotFoundError):
    detail = "Club not found"

class MemberNotFoundError(NotFoundError):
    detail = "Member not found"

class MatchNotFoundError(NotFoundError):
    detail = "Match not found"

class CourtNotFoundError(NotFoundError):
    detail = "Court not found"

class HighlightNotFoundError(NotFoundError):
    detail = "Highlight not found"


# ─── Conflict ──────────────────────────────────────────────────────────────────
class ConflictError(PadelEngineError):
    status_code = status.HTTP_409_CONFLICT
    detail = "Resource conflict"

class EmailAlreadyExistsError(ConflictError):
    detail = "An account with this email already exists"

class MatchAlreadyActiveError(ConflictError):
    detail = "Match is already in an active state"


# ─── Validation ────────────────────────────────────────────────────────────────
class ValidationError(PadelEngineError):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    detail = "Validation failed"

class InvalidVideoFormatError(ValidationError):
    detail = "Unsupported video format"

class InvalidFileTypeError(ValidationError):
    detail = "Invalid file type"


# ─── CV Pipeline ───────────────────────────────────────────────────────────────
class CVPipelineError(PadelEngineError):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail = "CV pipeline error"

class ModelNotLoadedError(CVPipelineError):
    detail = "Required CV model is not loaded"

class GPUUnavailableError(CVPipelineError):
    detail = "No GPU available for processing"

class ProcessingJobAlreadyExistsError(ConflictError):
    detail = "A processing job already exists for this match"


# ─── Storage ───────────────────────────────────────────────────────────────────
class StorageError(PadelEngineError):
    status_code = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail = "Storage operation failed"

class FileUploadError(StorageError):
    detail = "File upload failed"


# ─── Rate Limiting ─────────────────────────────────────────────────────────────
class RateLimitError(PadelEngineError):
    status_code = status.HTTP_429_TOO_MANY_REQUESTS
    detail = "Rate limit exceeded. Please slow down."
