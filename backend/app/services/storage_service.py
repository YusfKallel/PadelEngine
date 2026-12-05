"""Local file system storage service for Mac Mini M4."""
from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path

from loguru import logger

from app.core.config import get_settings

settings = get_settings()


class StorageService:
    def __init__(self) -> None:
        self.base_dir = Path(settings.LOCAL_STORAGE_DIR)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.base_url = settings.STORAGE_BASE_URL.rstrip("/")

    async def upload_bytes(
        self, data: bytes, bucket: str, key: str, content_type: str = "application/octet-stream"
    ) -> str:
        dest_path = self.base_dir / bucket / key
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self._write_bytes, dest_path, data)
        return self._build_url(bucket, key)

    def _write_bytes(self, path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)

    async def upload_file(self, bucket: str, key: str, file_path: str) -> str:
        dest_path = self.base_dir / bucket / key
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self._copy_file, Path(file_path), dest_path)
        return self._build_url(bucket, key)

    def _copy_file(self, src: Path, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    async def download_file(self, bucket: str, key: str, dest_path: str) -> None:
        src_path = self.base_dir / bucket / key
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self._copy_file, src_path, Path(dest_path))

    async def get_presigned_url(
        self, bucket: str, key: str, expires_seconds: int = 3600
    ) -> str:
        # For local deployment, we just serve files publicly through FastAPI StaticFiles
        return self._build_url(bucket, key)

    async def delete_object(self, bucket: str, key: str) -> None:
        target_path = self.base_dir / bucket / key
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self._delete_file, target_path)

    def _delete_file(self, path: Path) -> None:
        if path.exists():
            path.unlink()

    def _build_url(self, bucket: str, key: str) -> str:
        # Example output: http://localhost:8000/media/videos/match123/video.mp4
        return f"{self.base_url}/{bucket}/{key}"
