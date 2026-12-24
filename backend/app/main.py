"""
PadelEngine — Enterprise Backend
Main FastAPI application entry point.
"""
from __future__ import annotations

import time
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator

import uvicorn
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import db_client
from app.core.logging import configure_logging
from app.core.redis_client import redis_manager
from app.core.rate_limiter import setup_rate_limiting
from app.api.v1.routers.websockets import ws_manager

# ── Optional telemetry (gracefully disabled when not installed) ────────────────
try:
    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    from sentry_sdk.integrations.starlette import StarletteIntegration
    HAS_SENTRY = True
except ImportError:
    HAS_SENTRY = False

try:
    from prometheus_fastapi_instrumentator import Instrumentator
    HAS_PROMETHEUS = True
except ImportError:
    HAS_PROMETHEUS = False

try:
    from fastapi.responses import ORJSONResponse as _ORJSONResponse
    DEFAULT_RESPONSE = _ORJSONResponse
except ImportError:
    DEFAULT_RESPONSE = JSONResponse

settings = get_settings()


# ─── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Manage startup and shutdown of all connections and resources."""
    configure_logging()

    if __import__("os").getenv("DESKTOP_MODE") == "1":
        # Bundle FFmpeg as a Python package and expose it to legacy subprocess calls.
        import os
        import shutil
        from pathlib import Path
        import imageio_ffmpeg
        ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        local_bin = Path(settings.LOCAL_STORAGE_DIR).parent / "bin"
        local_bin.mkdir(parents=True, exist_ok=True)
        bundled_ffmpeg = local_bin / "ffmpeg.exe"
        if not bundled_ffmpeg.exists():
            shutil.copy2(ffmpeg_path, bundled_ffmpeg)
        os.environ["PATH"] = str(local_bin) + os.pathsep + os.environ.get("PATH", "")

    # Install a bounded thread pool executor to prevent CV stages from
    # spawning unlimited OS threads and exhausting CPU/RAM
    import asyncio
    from concurrent.futures import ThreadPoolExecutor
    settings_now = get_settings()
    executor = ThreadPoolExecutor(
        max_workers=settings_now.CV_THREAD_LIMIT,
        thread_name_prefix="cv-worker",
    )
    loop = asyncio.get_event_loop()
    loop.set_default_executor(executor)

    # Sentry — only if DSN is configured AND sentry_sdk is installed
    if HAS_SENTRY and settings.SENTRY_DSN:
        sentry_sdk.init(
            dsn=settings.SENTRY_DSN,
            environment=settings.SENTRY_ENVIRONMENT,
            integrations=[
                FastApiIntegration(transaction_style="endpoint"),
                StarletteIntegration(),
            ],
            traces_sample_rate=0.1,
        )

    # Database — fail hard in production, graceful fallback for local dev
    if settings.APP_ENV == "production":
        await db_client.connect()  # Will raise exception on failure
        logging.getLogger("padelengine").info("✅ Database connection established")
    else:
        try:
            await db_client.connect()
            logging.getLogger("padelengine").info("✅ Database connection established (development)")
        except Exception as e:
            logging.getLogger("padelengine").warning(f"Development mode without database: {e}")

    # Redis — fail hard in production, graceful fallback for local dev
    if settings.APP_ENV == "production":
        await redis_manager.connect()  # Will raise exception on failure
        logging.getLogger("padelengine").info("✅ Redis connection established")
    else:
        try:
            await redis_manager.connect()
            logging.getLogger("padelengine").info("✅ Redis connection established (development)")
        except Exception as e:
            logging.getLogger("padelengine").warning(f"Development mode without Redis: {e}")

    # Pre-warm CV models in background so first analysis starts immediately
    async def _prewarm_models():
        try:
            from app.cv.models.accel import full_speed
            from app.cv.models.model_manager import model_manager
            import asyncio as _asyncio
            full_speed()
            loop = _asyncio.get_event_loop()
            # Only pre-warm models used in the live pipeline (tracknet + yolo)
            # InpaintNet is NOT pre-warmed — it's not used in the live pipeline
            await loop.run_in_executor(None, lambda: [
                model_manager.get_model("tracknet_ball_detector"),
                model_manager.get_model("person_detector"),
                model_manager.get_model("court_keypoints_detector"),
            ])
            logging.getLogger("padelengine").info("✅ CV models pre-warmed (tracknet + yolo)")
        except Exception as e:
            logging.getLogger("padelengine").warning(f"CV model pre-warm failed (non-fatal): {e}")

    import asyncio as _asyncio
    _asyncio.create_task(_prewarm_models())

    yield  # Application runs

    # Cleanup
    try:
        await redis_manager.disconnect()
        await db_client.disconnect()
        executor.shutdown(wait=False)
    except Exception:
        pass


# ─── App factory ───────────────────────────────────────────────────────────────

def create_application() -> FastAPI:
    app = FastAPI(
        title="PadelEngine API",
        description="Enterprise-grade real-time AI-powered padel tennis analytics platform",
        version="1.0.0",
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        default_response_class=DEFAULT_RESPONSE,
        lifespan=lifespan,
    )

    # ── Middlewares ──────────────────────────────────────────────────────────
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    # Rate limiting (graceful degradation if Redis unavailable)
    setup_rate_limiting(app, requests_per_second=10.0, burst_size=20)

    # Handle OPTIONS requests globally for CORS preflight
    @app.options("/{path:path}")
    async def options_handler():
        return {}

    @app.middleware("http")
    async def add_process_time_header(request: Request, call_next: Any) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        elapsed = time.perf_counter() - start
        response.headers["X-Process-Time"] = f"{elapsed:.4f}"
        response.headers["X-API-Version"] = "1.0.0"
        return response

    # ── Prometheus metrics (optional) ────────────────────────────────────────
    if HAS_PROMETHEUS:
        Instrumentator(
            should_group_status_codes=True,
            should_ignore_untemplated=True,
            should_group_untemplated=True,
            excluded_handlers=["/health", "/metrics"],
        ).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

    # ── Routers ──────────────────────────────────────────────────────────────
    app.include_router(api_router, prefix=settings.API_V1_PREFIX)

    # ── Static Media ──────────────────────────────────────────────────────────
    import os
    # Use absolute path for local storage (works in both dev and Docker)
    storage_path = settings.LOCAL_STORAGE_DIR
    if not os.path.isabs(storage_path):
        # Resolve local paths relative to the backend package for dev and desktop.
        storage_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), storage_path)
    os.makedirs(storage_path, exist_ok=True)
    app.mount("/media", StaticFiles(directory=storage_path), name="media")

    # ── Health check ─────────────────────────────────────────────────────────
    @app.get("/health", include_in_schema=False)
    async def health_check() -> dict:
        return {
            "status": "healthy",
            "version": "1.0.0",
            "environment": settings.APP_ENV,
            "telemetry": {
                "sentry": HAS_SENTRY and bool(settings.SENTRY_DSN),
                "prometheus": HAS_PROMETHEUS,
            }
        }

    return app


app = create_application()

if __name__ == "__main__":
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=8001,
        reload=settings.APP_DEBUG,
        workers=1,
    )
