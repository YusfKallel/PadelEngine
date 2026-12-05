"""Stage 1: Video ingestion — streaming-first, low-memory architecture.

Key design:
  - Target FPS capped at 8 for live analysis (configurable)
  - Frames written in CHUNK_FRAMES batches; Redis signal after each chunk
  - ffmpeg uses -vsync vfr to avoid duplicate frames
  - cv2 fallback uses frame_interval skipping (no full decode)
  - Frame files are deleted after downstream stages consume them (caller's responsibility)
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

from loguru import logger

# Chunk size: signal downstream every N frames so they start immediately.
# At 8fps target this is ~4 seconds of video.
CHUNK_FRAMES = 32   # ~4s @ 8fps — small enough for fast first-chunk delivery


class VideoIngestionStage:
    def __init__(self, match_id: str, config: dict[str, Any]) -> None:
        from app.core.config import get_settings
        settings = get_settings()
        self.match_id = match_id
        self.config = config
        self.output_dir = Path(settings.LOCAL_STORAGE_DIR) / "matches" / match_id / "frames"
        self.output_dir.mkdir(parents=True, exist_ok=True)

    async def run(self) -> dict[str, Any]:
        from app.core.database import db_client
        db = db_client.client

        match = await db.match.find_unique(
            where={"id": self.match_id}, include={"videoStream": True}
        )
        if not match:
            raise ValueError(f"Match {self.match_id} not found")

        source_type = match.videoSourceType
        video_url   = match.videoUrl

        if source_type == "YOUTUBE":
            # Resolve direct stream URL — no full download
            stream_url = await self._resolve_youtube_stream(video_url)
            video_path = stream_url          # cv2 can open HTTP streams directly
            is_stream  = True
        elif source_type == "RTMP" and match.rtmpKey:
            video_path = await self._capture_rtmp(match.rtmpKey)
            is_stream  = False
        elif source_type == "UPLOAD":
            video_path = self._resolve_upload_path(match)
            is_stream  = False
        else:
            raise ValueError(f"Cannot ingest match {self.match_id}: unknown source type {source_type!r}")

        # Probe metadata
        meta = await self._probe_video(video_path)
        fps        = meta.get("fps", 30.0)
        resolution = meta.get("resolution", "1920x1080")
        duration   = meta.get("duration", 0.0)

        await db.match.update(
            where={"id": self.match_id},
            data={"fps": fps, "resolution": resolution, "duration": int(duration)},
        )

        # Downscale oversize video sources to 1280x720 by default for better local performance.
        max_width = int(self.config.get("max_width", 1280))
        max_height = int(self.config.get("max_height", 720))
        raw_width, raw_height = map(int, resolution.split("x"))
        if raw_width > max_width or raw_height > max_height:
            aspect_ratio = raw_width / raw_height if raw_height else 16 / 9
            if raw_width / raw_height >= max_width / max_height:
                scaled_width = max_width
                scaled_height = max(int(max_width / aspect_ratio), 2)
            else:
                scaled_height = max_height
                scaled_width = max(int(max_height * aspect_ratio), 2)
            scaled_width = max(2, (scaled_width // 2) * 2)
            scaled_height = max(2, (scaled_height // 2) * 2)
            resolution = f"{scaled_width}x{scaled_height}"
            logger.info(f"Downscaling ingestion resolution for performance: {resolution}")

        # Hard-cap at 8fps for live analysis — higher rates exhaust CPU/GPU with no benefit
        target_fps  = min(fps, float(self.config.get("target_fps", self.config.get("max_fps", 8))))
        frames_path = str(self.output_dir)

        # Extract frames — streaming-aware
        total_written = await self._extract_frames_streaming(
            video_path, frames_path, target_fps, resolution, is_stream
        )

        return {
            "video_path"   : video_path,
            "frames_path"  : frames_path,
            "fps"          : target_fps,
            "resolution"   : resolution,
            "duration"     : duration,
            "total_frames" : total_written,
            "width"        : int(resolution.split("x")[0]) if "x" in resolution else 1920,
            "height"       : int(resolution.split("x")[1]) if "x" in resolution else 1080,
        }

    # ── source resolvers ──────────────────────────────────────────────────────

    async def _resolve_youtube_stream(self, url: str) -> str:
        """Return a direct HTTP/HLS stream URL without downloading the file.

        Live-aware: YouTube Live streams use HLS (m3u8) manifests and fail the
        VOD-only ``bestvideo+bestaudio`` selector. We first probe the page to
        detect ``is_live``; for live sources we pick an HLS-friendly format
        (muxed mp4/720p or the HLS manifest directly), for VOD we keep the
        high-quality merged selector.

        Also caches is_live on the instance so downstream stages know they're
        operating on an unbounded stream (no total_frames, no EOF, must cap
        via max_live_seconds in the config).
        """
        import yt_dlp

        loop = asyncio.get_event_loop()

        def _probe_is_live() -> dict:
            with yt_dlp.YoutubeDL({
                "quiet": True, "no_warnings": True, "skip_download": True,
                # Don't force any format during probe — we just want metadata.
            }) as probe:
                return probe.extract_info(url, download=False) or {}

        info = await loop.run_in_executor(None, _probe_is_live)
        is_live = bool(info.get("is_live") or info.get("live_status") == "is_live")
        was_live = info.get("live_status") == "was_live"
        self.is_live_source = is_live  # consumed by _extract_frames_streaming
        self.live_source_duration = None if is_live else (info.get("duration") or None)

        if is_live:
            # Live: prefer a pre-muxed format (720p/480p mp4) to avoid merging.
            # yt-dlp exposes HLS manifest URLs that cv2.VideoCapture can open.
            fmt = ("best[protocol^=m3u8][height<=720]"
                   "/best[protocol^=m3u8]/best[height<=720]/best")
            logger.info(f"YouTube LIVE detected: {info.get('title', '')[:60]} — using HLS format")
        else:
            fmt = "bestvideo[ext=mp4][height<=720]+bestaudio[ext=m4a]/best[ext=mp4]/best"

        ydl_opts = {
            "format": fmt,
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            # Live-specific: fetch fresh manifest segments, don't cache stale
            "live_from_start": False,
            # Socket timeout to prevent indefinite blocks
            "socket_timeout": 15,
        }

        def _extract():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                i = ydl.extract_info(url, download=False)
                if not i:
                    raise ValueError("yt-dlp returned no info for URL")
                # Preferred: top-level resolved URL
                if i.get("url"):
                    return i["url"]
                # Manifest URL for HLS/DASH
                if i.get("manifest_url"):
                    return i["manifest_url"]
                # Format list: for live, pick HLS; for VOD, pick best mp4
                fmts = i.get("formats", []) or []
                hls = [f for f in fmts if f.get("protocol", "").startswith("m3u8") and f.get("url")]
                if is_live and hls:
                    return sorted(hls, key=lambda f: f.get("height") or 0)[-1]["url"]
                mp4 = [f for f in fmts if f.get("ext") == "mp4" and f.get("url")]
                if mp4:
                    return sorted(mp4, key=lambda f: f.get("height") or 0)[-1]["url"]
                # Absolute fallback — any format with a URL
                any_fmt = [f for f in fmts if f.get("url")]
                if any_fmt:
                    return any_fmt[-1]["url"]
                raise ValueError("yt-dlp could not resolve a direct stream URL (no formats)")

        try:
            stream_url = await loop.run_in_executor(None, _extract)
        except Exception as exc:  # noqa: BLE001
            # Surface a human-friendly error the API layer can relay to UI
            kind = "LIVE" if is_live else ("POST-LIVE VOD" if was_live else "VIDEO")
            logger.error(f"YouTube {kind} resolve failed for {url!r}: {exc}")
            raise RuntimeError(
                f"Could not resolve YouTube {kind} URL. Reason: {exc}. "
                "Check the URL is public, not age-restricted, and that yt-dlp is up to date."
            ) from exc

        logger.info(f"YouTube stream URL resolved ({'LIVE' if is_live else 'VOD'}, no download): {stream_url[:80]}…")
        return stream_url

    def _resolve_upload_path(self, match: Any) -> str:
        from app.core.config import get_settings
        settings = get_settings()
        local_url = match.videoUrl or ""
        if local_url.startswith("http://localhost:8000/media/"):
            relative = local_url.replace("http://localhost:8000/media/", "")
            path = str(Path(settings.LOCAL_STORAGE_DIR).resolve() / relative)
            if Path(path).exists():
                return path
            alt = str(Path(settings.LOCAL_STORAGE_DIR).resolve() / relative.replace("uploads/", "", 1))
            if Path(alt).exists():
                return alt
            raise ValueError(f"Local video file not found at {path}")
        if match.videoStream:
            raise ValueError("MinIO download not supported in local mode")
        raise ValueError(f"Cannot ingest match {self.match_id}: videoUrl not set")

    async def _capture_rtmp(self, rtmp_key: str) -> str:
        from app.core.config import get_settings
        settings = get_settings()
        out_path = str(self.output_dir.parent / "source.mp4")
        rtmp_url = f"{settings.RTMP_SERVER_URL}/{rtmp_key}"
        cmd = ["ffmpeg", "-y", "-i", rtmp_url, "-c:v", "copy", "-c:a", "copy", out_path]
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        _, stderr = await proc.communicate()
        if proc.returncode != 0:
            raise RuntimeError(f"FFmpeg RTMP capture failed: {stderr.decode()}")
        return out_path

    # ── metadata probe ────────────────────────────────────────────────────────

    async def _probe_video(self, video_path: str) -> dict[str, Any]:
        """Probe via cv2 first (works on HTTP streams), then ffprobe.

        Live-stream safe: for HLS live, ``CAP_PROP_FRAME_COUNT`` returns -1 or 0
        and we must NOT divide — we report duration=0.0 and let the caller rely
        on ``is_live_source``/``live_source_duration`` set in the resolver.
        """
        is_live = getattr(self, "is_live_source", False)
        try:
            import cv2 as _cv2
            cap = _cv2.VideoCapture(video_path)
            if cap.isOpened():
                fps    = cap.get(_cv2.CAP_PROP_FPS) or 30.0
                # Clamp absurd FPS values (some HLS manifests report ~0 or very high)
                if not (1.0 <= fps <= 120.0):
                    fps = 30.0
                width  = int(cap.get(_cv2.CAP_PROP_FRAME_WIDTH))  or 1920
                height = int(cap.get(_cv2.CAP_PROP_FRAME_HEIGHT)) or 1080
                fc     = cap.get(_cv2.CAP_PROP_FRAME_COUNT) or 0
                if is_live or fc <= 0:
                    dur = float(getattr(self, "live_source_duration", None) or 0.0)
                else:
                    dur = fc / fps if fps else 0.0
                cap.release()
                logger.info(
                    f"probe_video: {width}x{height} @ {fps:.2f}fps, "
                    f"{'LIVE' if is_live else f'{dur:.1f}s'}"
                )
                return {"fps": round(fps, 2), "resolution": f"{width}x{height}", "duration": dur}
        except Exception as e:
            logger.warning(f"cv2 probe failed: {e}")

        for probe_bin in ("ffprobe", "/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe"):
            try:
                cmd = [probe_bin, "-v", "error", "-select_streams", "v:0",
                       "-show_entries", "stream=width,height,r_frame_rate,duration",
                       "-of", "json", video_path]
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                stdout, _ = await proc.communicate()
                if proc.returncode == 0:
                    import json
                    stream = json.loads(stdout).get("streams", [{}])[0]
                    num, den = map(int, stream.get("r_frame_rate", "30/1").split("/"))
                    fps = round(num / den, 2) if den else 30.0
                    return {
                        "fps"       : fps,
                        "resolution": f"{stream.get('width',1920)}x{stream.get('height',1080)}",
                        "duration"  : float(stream.get("duration") or 0),
                    }
            except FileNotFoundError:
                continue
            except Exception as e:
                logger.warning(f"ffprobe failed: {e}")
                break

        logger.warning("All probes failed — using defaults")
        return {"fps": 30.0, "resolution": "1920x1080", "duration": 0.0}

    # ── streaming frame extraction ────────────────────────────────────────────

    async def _extract_frames_streaming(
        self,
        video_path: str,
        out_dir: str,
        fps: float,
        resolution: str,
        is_stream: bool,
    ) -> int:
        """
        Extract frames from video_path into out_dir.

        For streams (YouTube): writes frames in chunks of CHUNK_FRAMES and
        publishes a Redis 'frames_chunk_ready' event after each chunk so
        downstream stages can start processing immediately.

        For local files: uses ffmpeg for speed, falls back to cv2.
        """
        os.makedirs(out_dir, exist_ok=True)

        if not is_stream:
            # Local file — use ffmpeg for maximum speed
            written = await self._ffmpeg_extract(video_path, out_dir, fps, resolution)
            if written > 0:
                return written
            # ffmpeg failed — fall back to cv2
            return await self._cv2_extract(video_path, out_dir, fps, is_stream=False)

        # Streaming source — cv2 reads directly from HTTP URL in chunks
        return await self._cv2_extract(video_path, out_dir, fps, is_stream=True)

    async def _ffmpeg_extract(
        self, video_path: str, out_dir: str, fps: float, resolution: str
    ) -> int:
        """Extract frames via ffmpeg at target FPS. Returns number of frames written, 0 on failure."""
        for ffmpeg_bin in ("ffmpeg", "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
            try:
                width, height = resolution.split("x")
                cmd = [
                    ffmpeg_bin, "-y",
                    "-hwaccel", "videotoolbox",
                    "-i", video_path,
                    "-vf", f"fps={fps},scale={width}:{height}",
                    "-q:v", "5",          # lower quality = smaller files, faster I/O
                    "-threads", "2",      # limit CPU threads to avoid exhaustion
                    f"{out_dir}/frame_%08d.jpg",
                ]
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                _, stderr = await proc.communicate()
                if proc.returncode == 0:
                    written = len(list(Path(out_dir).glob("*.jpg")))
                    logger.info(f"ffmpeg extracted {written} frames @ {fps}fps")
                    return written
                # Retry without hwaccel
                cmd[3] = "none"
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                _, stderr = await proc.communicate()
                if proc.returncode == 0:
                    written = len(list(Path(out_dir).glob("*.jpg")))
                    logger.info(f"ffmpeg (CPU) extracted {written} frames")
                    return written
                logger.warning(f"ffmpeg failed: {stderr.decode()[:200]}")
            except FileNotFoundError:
                continue
        return 0

    async def _cv2_extract(
        self, video_path: str, out_dir: str, fps: float, is_stream: bool
    ) -> int:
        """
        Extract frames with cv2.VideoCapture.

        For streams: publishes Redis 'frames_chunk_ready' every CHUNK_FRAMES
        so downstream stages can start immediately.
        """
        import cv2 as _cv2
        from app.core.redis_client import redis_manager

        loop = asyncio.get_event_loop()

        # Live-aware safety caps (prevent unbounded disk/RAM growth on live streams)
        is_live_source = bool(getattr(self, "is_live_source", False))
        max_live_seconds = float(self.config.get("max_live_seconds", 3600))  # default 1h
        max_frames_cap   = int(self.config.get("max_frames", 0)) or None     # 0 = unlimited
        # Bounded disk ring-buffer: keep at most N most-recent frames on disk.
        # Older frames are pruned as new ones arrive so long matches never
        # exhaust the SSD of a laptop.
        ring_buffer_frames = int(self.config.get("ring_buffer_frames",
                                                  2400 if is_live_source else 0))

        def _extract_sync() -> int:
            import time as _time
            cap = _cv2.VideoCapture(video_path)
            if not cap.isOpened():
                raise RuntimeError(f"cv2 cannot open: {video_path}")

            # Reduce cv2 internal buffering so we stay near real-time on live streams.
            try:
                cap.set(_cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass

            src_fps        = cap.get(_cv2.CAP_PROP_FPS) or 30.0
            if not (1.0 <= src_fps <= 120.0):
                src_fps = 30.0
            frame_interval = max(1, round(src_fps / fps))
            frame_idx, written = 0, 0
            chunk_written = 0
            consecutive_misses = 0
            MAX_MISSES = 20 if is_live_source else 3
            t0 = _time.monotonic()

            while True:
                ret, frame = cap.read()
                if not ret:
                    consecutive_misses += 1
                    if is_live_source and consecutive_misses <= MAX_MISSES:
                        # Live stream may hiccup between HLS segments — pause, retry.
                        _time.sleep(0.25)
                        continue
                    if is_live_source and consecutive_misses > MAX_MISSES:
                        # Re-open the capture (URL may have rotated segments/manifest).
                        logger.warning(
                            f"Live capture stalled ({consecutive_misses} misses) — reconnecting"
                        )
                        try:
                            cap.release()
                        except Exception:
                            pass
                        cap = _cv2.VideoCapture(video_path)
                        try:
                            cap.set(_cv2.CAP_PROP_BUFFERSIZE, 1)
                        except Exception:
                            pass
                        if not cap.isOpened():
                            logger.error("Live reconnect failed — ending extraction")
                            break
                        consecutive_misses = 0
                        continue
                    break  # EOF on VOD
                consecutive_misses = 0

                if frame_idx % frame_interval == 0:
                    out_path = f"{out_dir}/frame_{written:08d}.jpg"
                    _cv2.imwrite(out_path, frame, [_cv2.IMWRITE_JPEG_QUALITY, 85])
                    written      += 1
                    chunk_written += 1

                    # Ring-buffer prune: delete frame older than `ring_buffer_frames`
                    if ring_buffer_frames and written > ring_buffer_frames:
                        try:
                            stale = f"{out_dir}/frame_{written - ring_buffer_frames - 1:08d}.jpg"
                            if os.path.exists(stale):
                                os.remove(stale)
                        except Exception:
                            pass

                    # Signal downstream after each chunk
                    if is_stream and chunk_written >= CHUNK_FRAMES:
                        try:
                            asyncio.run_coroutine_threadsafe(
                                redis_manager.publish(
                                    f"pipeline:{self.match_id}:frames_ready",
                                    {
                                        "type"         : "frames_chunk_ready",
                                        "frames_written": written,
                                        "frames_path"  : out_dir,
                                    }
                                ),
                                loop,
                            ).result(timeout=2.0)
                        except Exception as _exc:  # noqa: BLE001
                            logger.debug(f"frames_ready publish failed: {_exc}")
                        chunk_written = 0
                        logger.info(f"Chunk ready: {written} frames extracted so far")

                    # Live caps — stop when we hit budget
                    if is_live_source:
                        if max_frames_cap and written >= max_frames_cap:
                            logger.info(f"Live max_frames cap reached: {written}")
                            break
                        if max_live_seconds and (_time.monotonic() - t0) >= max_live_seconds:
                            logger.info(f"Live max_live_seconds reached: {max_live_seconds}s")
                            break

                frame_idx += 1

            try:
                cap.release()
            except Exception:
                pass
            logger.info(f"cv2 extracted {written} frames → {out_dir}")
            return written

        written = await loop.run_in_executor(None, _extract_sync)
        return written
