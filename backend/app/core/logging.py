"""Structured JSON logging configuration using Loguru."""
from __future__ import annotations

import logging
import sys

from loguru import logger


class _InterceptHandler(logging.Handler):
    """Redirect stdlib logging to loguru."""
    def emit(self, record: logging.LogRecord) -> None:
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = str(record.levelno)
        frame, depth = sys._getframe(6), 6
        while frame and frame.f_code.co_filename == logging.__file__:
            frame = frame.f_back  # type: ignore[assignment]
            depth += 1
        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def configure_logging() -> None:
    """Configure structured, JSON-compatible logging for production."""
    logger.remove()

    # Clean human-readable format for local dev (JSON can be toggled for prod)
    log_format = (
        "<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
        "<level>{message}</level>"
    )

    logger.add(
        sys.stdout,
        format=log_format,
        level="INFO",
        colorize=True,
        enqueue=True,
        backtrace=True,
        diagnose=False,
    )

    # Redirect standard library loggers
    logging.basicConfig(handlers=[_InterceptHandler()], level=0, force=True)
    for lib in ["uvicorn", "uvicorn.error", "uvicorn.access", "fastapi"]:
        logging.getLogger(lib).handlers = [_InterceptHandler()]
        logging.getLogger(lib).propagate = False


def get_logger(name: str) -> "loguru.Logger":
    return logger.bind(name=name)
