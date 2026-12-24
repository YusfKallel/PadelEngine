"""Video upload with frame extraction for calibration."""
from __future__ import annotations

import os
import uuid
import base64
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, UploadFile, BackgroundTasks
from loguru import logger

from app.core.config import get_settings

router = APIRouter()
settings = get_settings()


@router.post("/upload-and-extract")
async def upload_video_and_extract(
    file: UploadFile = File(...),
) -> dict:
    """
    Upload video and extract first frame for court calibration.
    Returns video info + base64 encoded first frame.
    """
    # Some browsers send an empty or generic content_type on drag-and-drop;
    # accept if the filename extension is a known video format.
    VIDEO_EXTS = {"mp4", "mov", "m4v", "mkv", "avi", "webm", "mpeg", "mpg", "ts"}
    ext_guess = (file.filename or "").rsplit(".", 1)[-1].lower() if file.filename else ""
    ct = (file.content_type or "").lower()
    is_video_ct = ct.startswith("video/") or ct == "application/octet-stream"
    if not (is_video_ct or ext_guess in VIDEO_EXTS):
        raise HTTPException(status_code=400,
                            detail=f"Only video files are allowed (got content_type={file.content_type!r}, filename={file.filename!r})")

    # Generate unique filename
    file_extension = ext_guess or "mp4"
    filename = f"{uuid.uuid4().hex}.{file_extension}"

    # Create directories
    upload_dir = Path(settings.LOCAL_STORAGE_DIR) / "uploads"
    frames_dir = Path(settings.LOCAL_STORAGE_DIR) / "frames"
    upload_dir.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)

    # Save video file
    file_path = upload_dir / filename
    
    try:
        import cv2  # lazy import

        # Stream video to disk in chunks — never read entire file into RAM.
        # Prefer aiofiles if available; otherwise use plain open() in a thread
        # so we don't block the event loop on the disk write.
        file_size = 0
        try:
            import aiofiles  # type: ignore
            async with aiofiles.open(file_path, "wb") as f:
                while True:
                    chunk = await file.read(1024 * 1024)  # 1MB
                    if not chunk:
                        break
                    await f.write(chunk)
                    file_size += len(chunk)
        except ImportError:
            # Fallback: sync write, small blocking cost per chunk (acceptable)
            logger.warning("aiofiles not installed; using sync write for upload")
            with open(file_path, "wb") as f:
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    file_size += len(chunk)

        # Extract first frame using OpenCV — force FFMPEG backend so MP4s
        # with HEVC/H.265 or odd audio tracks don't fall through to CAP_IMAGES.
        cap = cv2.VideoCapture(str(file_path), cv2.CAP_FFMPEG)
        if not cap.isOpened():
            cap = cv2.VideoCapture(str(file_path), cv2.CAP_ANY)
        if not cap.isOpened():
            raise HTTPException(
                status_code=500,
                detail=f"Failed to open video file (codec not supported?). Saved to {file_path}"
            )

        # BUG-27 FIX: read metadata BEFORE releasing the capture object
        fps = cap.get(cv2.CAP_PROP_FPS) or 30
        frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        video_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        video_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        video_duration = frame_count / fps if fps else 0

        ret, frame = cap.read()
        cap.release()

        if not ret:
            raise HTTPException(status_code=500, detail="Failed to extract frame from video")

        # Save first frame for calibration
        frame_filename = f"{uuid.uuid4().hex}.jpg"
        frame_path = frames_dir / frame_filename
        cv2.imwrite(str(frame_path), frame)

        # Encode frame as base64 for frontend
        _, buffer = cv2.imencode('.jpg', frame)
        frame_base64 = base64.b64encode(buffer).decode()

        logger.info(f"Video uploaded and frame extracted: {filename}, frame: {frame_filename}")

        return {
            "video": {
                "filename": filename,
                "path": str(file_path),
                "url": f"{settings.STORAGE_BASE_URL}/uploads/{filename}",
                "size": file_size,
                "content_type": file.content_type,
                "duration": video_duration,
                "width": video_width,
                "height": video_height,
            },
            "calibration_frame": {
                "filename": frame_filename,
                "path": str(frame_path),
                "url": f"{settings.STORAGE_BASE_URL}/frames/{frame_filename}",
                "base64": f"data:image/jpeg;base64,{frame_base64}",
                "width": frame.shape[1],
                "height": frame.shape[0],
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        # Keep the full traceback in the backend log so we can diagnose fast
        logger.opt(exception=True).error(f"Video upload failed: {e}")
        # Best-effort cleanup of half-written file
        try:
            if file_path.exists():
                file_path.unlink()
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Upload failed: {type(e).__name__}: {e}")


@router.get("/uploads/{filename}")
async def get_upload_url(filename: str) -> dict:
    """Get URL for uploaded file."""
    file_path = Path(settings.LOCAL_STORAGE_DIR) / "uploads" / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    return {
        "filename": filename,
        "url": f"{settings.STORAGE_BASE_URL}/uploads/{filename}",
    }


@router.get("/frames/{filename}")
async def get_frame_url(filename: str) -> dict:
    """Get URL for extracted frame."""
    file_path = Path(settings.LOCAL_STORAGE_DIR) / "frames" / filename

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Frame not found")

    return {
        "filename": filename,
        "url": f"{settings.STORAGE_BASE_URL}/frames/{filename}",
    }


@router.get("/frame")
async def extract_calibration_frame(url: str) -> dict:
    """
    Extract first frame from video for court calibration.

    Handles:
      - http://localhost:8000/media/uploads/<file>  → local file via OpenCV
      - youtube.com / youtu.be URLs                → thumbnail via yt-dlp
      - rtmp:// streams                            → OpenCV direct capture
      - /media/<path> relative paths               → local file
      - absolute paths                             → local file
    """
    import cv2
    import base64

    OWN_ORIGINS = ("http://localhost:8000", "http://127.0.0.1:8000")

    # ── 1. Resolve our own server URLs to a local file path ──────────────────
    if url.startswith(("http://", "https://")):
        resolved_local: str | None = None

        # Our own media server
        for origin in OWN_ORIGINS:
            if url.startswith(origin + "/media/"):
                rel = url[len(origin) + len("/media/"):]
                for sub in ("uploads", "media/uploads", "matches", "frames", "videos", ""):
                    p = (
                        Path(settings.LOCAL_STORAGE_DIR) / sub / rel
                        if sub
                        else Path(settings.LOCAL_STORAGE_DIR) / rel
                    )
                    if p.exists():
                        resolved_local = str(p)
                        break
                break

        if resolved_local:
            url = resolved_local  # fall through to OpenCV section below

        elif "youtube.com" in url or "youtu.be" in url:
            # Extract thumbnail via yt-dlp (fast, no video download)
            return await _extract_youtube_thumbnail(url)

        elif url.startswith("rtmp://") or url.startswith("rtmps://"):
            pass  # OpenCV can open rtmp:// directly — fall through

        else:
            return {"frame": None, "error": "Unsupported remote URL"}

    # ── 2. /media/<path> relative paths ─────────────────────────────────────
    video_path: str | None = None

    if isinstance(url, str) and url.startswith("/media/"):
        rel = url[len("/media/"):]
        for sub in ("uploads", "media/uploads", "matches", "frames", "videos", ""):
            p = (
                Path(settings.LOCAL_STORAGE_DIR) / sub / rel
                if sub
                else Path(settings.LOCAL_STORAGE_DIR) / rel
            )
            if p.exists():
                video_path = str(p)
                break

    # ── 3. Absolute local path ────────────────────────────────────────────────
    from app.cv.live_pipeline import LIVE_SCHEMES, open_capture
    if not video_path:
        candidate = Path(url) if not url.startswith(LIVE_SCHEMES) else None
        if candidate and candidate.is_absolute() and candidate.exists():
            video_path = str(candidate)
        elif url.startswith(LIVE_SCHEMES):
            video_path = url
        else:
            video_path = url  # last resort — let OpenCV try

    if not video_path:
        return {"frame": None, "error": "Video not found"}

    # ── 4. Extract frame via OpenCV ───────────────────────────────────────────
    try:
        def grab():
            cap = open_capture(video_path)
            try:
                if not cap.isOpened():
                    return None
                ok = False
                for _ in range(10 if video_path.startswith("camera:") else 1):   # webcams start dark
                    ok, img = cap.read()
                return (ok, img)
            finally:
                cap.release()

        import asyncio
        got = await asyncio.get_running_loop().run_in_executor(None, grab)
        if got is None:
            return {"frame": None, "error": f"Cannot open video: {video_path}"}
        ret, frame = got

        if not ret:
            return {"frame": None, "error": "Cannot read frame from video"}

        _, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        frame_base64 = base64.b64encode(buffer).decode("utf-8")
        return {"frame": f"data:image/jpeg;base64,{frame_base64}"}

    except Exception as e:
        logger.error(f"Frame extraction failed for {video_path!r}: {e}")
        return {"frame": None, "error": str(e)}


async def _extract_youtube_thumbnail(url: str) -> dict:
    """Fetch a YouTube video's thumbnail as a calibration frame (no video download)."""
    import asyncio
    import tempfile
    import base64
    import re

    # Extract video ID
    m = re.search(r"(?:v=|youtu\.be/)([\w-]{11})", url)
    if not m:
        return {"frame": None, "error": "Cannot parse YouTube video ID"}
    video_id = m.group(1)

    # Try high-res thumbnail first, fall back to lower res
    thumbnail_urls = [
        f"https://img.youtube.com/vi/{video_id}/maxresdefault.jpg",
        f"https://img.youtube.com/vi/{video_id}/hqdefault.jpg",
        f"https://img.youtube.com/vi/{video_id}/mqdefault.jpg",
    ]

    import httpx
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            for thumb_url in thumbnail_urls:
                resp = await client.get(thumb_url)
                if resp.status_code == 200 and len(resp.content) > 5000:
                    frame_base64 = base64.b64encode(resp.content).decode("utf-8")
                    return {"frame": f"data:image/jpeg;base64,{frame_base64}",
                            "source": "youtube_thumbnail"}
    except Exception as e:
        logger.warning(f"YouTube thumbnail fetch failed: {e}")

    return {"frame": None, "error": "Could not fetch YouTube thumbnail"}
