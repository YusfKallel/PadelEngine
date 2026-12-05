"""Global FastAPI exception handlers."""
from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import ORJSONResponse
from fastapi.exceptions import RequestValidationError
from prisma.errors import PrismaError

from app.core.exceptions import PadelEngineError
from app.core.logging import get_logger

log = get_logger(__name__)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(PadelEngineError)
    async def padel_error_handler(request: Request, exc: PadelEngineError) -> ORJSONResponse:
        log.warning("PadelEngineError: {detail}", detail=exc.detail)
        return ORJSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail, "type": type(exc).__name__},
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> ORJSONResponse:
        return ORJSONResponse(
            status_code=422,
            content={
                "detail": "Validation error",
                "errors": exc.errors(),
            },
        )

    @app.exception_handler(PrismaError)
    async def prisma_error_handler(request: Request, exc: PrismaError) -> ORJSONResponse:
        log.error("Database error: {exc}", exc=str(exc))
        return ORJSONResponse(
            status_code=500,
            content={"detail": "A database error occurred"},
        )

    @app.exception_handler(Exception)
    async def generic_error_handler(request: Request, exc: Exception) -> ORJSONResponse:
        log.exception("Unhandled exception: {exc}", exc=str(exc))
        return ORJSONResponse(
            status_code=500,
            content={"detail": "An unexpected error occurred"},
        )
