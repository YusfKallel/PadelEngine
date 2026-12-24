"""Application settings loaded from environment variables via Pydantic BaseSettings."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), '.env'),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # ── Application ──────────────────────────────────────────────────────────
    APP_ENV: str = "development"
    APP_DEBUG: bool = True
    APP_SECRET_KEY: str = "dev-secret-key-change-in-production-minimum32chars"
    API_V1_PREFIX: str = "/api/v1"
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:5173", "http://localhost:4173"]

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def parse_cors(cls, v: Any) -> list[str]:
        if isinstance(v, str):
            return [origin.strip() for origin in v.split(",")]
        return v

    # ── Database ─────────────────────────────────────────────────────────────
    DATABASE_URL: str = "postgresql://padelengine:padelengine_secret@localhost:5432/padelengine"

    # ── Redis ────────────────────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"
    REDIS_PASSWORD: str = ""

    # ── Local Storage ────────────────────────────────────────────────────────
    LOCAL_STORAGE_DIR: str = "./data/media"
    STORAGE_BASE_URL: str = "http://localhost:8000/media"

    # ── JWT ──────────────────────────────────────────────────────────────────
    JWT_SECRET_KEY: str = "dev-jwt-secret-change-in-production-minimum32chars"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    JWT_REFRESH_TOKEN_EXPIRE_DAYS: int = 30

    # ── CV Pipeline ──────────────────────────────────────────────────────────
    CV_MODEL_DIR: str = "../weights"
    YOLO_BALL_WEIGHTS: str = "../weights/yolov8_ball.pt"
    YOLO_PERSON_WEIGHTS: str = "../weights/players_detection/yolov8m.pt"
    TRACKNET_WEIGHTS: str = "../weights/ball_detection/TrackNet_best.pt"
    INPAINTNET_WEIGHTS: str = "../weights/ball_detection/InpaintNet_best.pt"
    COURT_KP_WEIGHTS: str = "../weights/court_keypoints_detection/best.pt"
    PLAYER_KP_WEIGHTS: str = "../weights/players_keypoints_detection/best.pt"
    INSIGHTFACE_MODEL: str = "buffalo_l"
    BALL_DETECTION_CONFIDENCE: float = 0.4   # old sequential stages only
    FACE_RECOGNITION_CONFIDENCE: float = 0.85
    CV_BATCH_SIZE: int = 4                   # reduced from 8 to prevent GPU spikes
    CV_MAX_FPS: int = 8                      # hard cap at 8fps for live analysis
    CV_THREAD_LIMIT: int = 2                 # max OS threads for CV executor

    # ── Hardware ─────────────────────────────────────────────────────────────
    USE_MPS: bool = False
    MPS_DEVICE_ID: int = 0
    USE_GPU: bool = False
    CUDA_DEVICE_ID: int = 0

    # ── Feature Flags ────────────────────────────────────────────────────────
    ENABLE_FACE_RECOGNITION: bool = False
    ENABLE_POSE_ESTIMATION: bool = True
    ENABLE_HIGHLIGHT_GENERATION: bool = False
    ENABLE_LIVE_TRACKING: bool = True

    # ── RTMP ─────────────────────────────────────────────────────────────────
    RTMP_SERVER_URL: str = ""
    RTMP_SECRET_KEY: str = ""

    # ── LLM / Ollama ─────────────────────────────────────────────────────────
    OLLAMA_BASE_URL: str = "http://localhost:11434"
    OLLAMA_MODEL: str = "llama3.2"
    OLLAMA_TIMEOUT_SECONDS: float = 300.0    # a 3B model on a laptop CPU needs minutes
    OLLAMA_NUM_CTX: int = 8192               # Ollama's own default silently cuts long prompts

    # ── Sentry ───────────────────────────────────────────────────────────────
    SENTRY_DSN: str = ""
    SENTRY_ENVIRONMENT: str = "development"


# lru_cache so Settings() is constructed once per process.
# The cache is cleared automatically when the process restarts.
# In development you can call get_settings.cache_clear() after changing .env.
@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    if settings.APP_ENV == "development":
        if os.getenv("DESKTOP_MODE") == "1":
            storage_dir = settings.LOCAL_STORAGE_DIR
        else:
            storage_dir = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                "data", "media",
            )
        os.makedirs(storage_dir, exist_ok=True)
    return settings
