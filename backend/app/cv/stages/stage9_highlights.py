"""Stage 9: AI-powered highlight generation with FFmpeg clip extraction."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from loguru import logger


HIGHLIGHT_THRESHOLDS = {
    "BEST_RALLY": 10,      # shot count
    "LONG_RALLY": 7,
    "WINNER": 1,
    "ACE": 1,
}


class HighlightGenerationStage:
    def __init__(
        self,
        match_id: str,
        event_data: dict[str, Any],
        analytics_data: dict[str, Any],
        config: dict[str, Any],
    ) -> None:
        self.match_id = match_id
        self.event_data = event_data
        self.analytics_data = analytics_data
        self.config = config
        self.min_rally_shots = int(config.get("min_highlight_shots", 5))

    async def run(self) -> dict[str, Any]:
        from app.core.config import get_settings
        settings = get_settings()
        if not settings.ENABLE_HIGHLIGHT_GENERATION:
            return {"highlights": [], "skipped": True}

        loop = asyncio.get_event_loop()
        candidates = await loop.run_in_executor(None, self._identify_candidates)
        logger.info(f"Highlight candidates: match={self.match_id}, count={len(candidates)}")

        highlights = []
        for candidate in candidates:
            highlight = await self._generate_clip(candidate)
            if highlight:
                highlights.append(highlight)

        logger.info(f"Highlights generated: match={self.match_id}, count={len(highlights)}")
        return {"highlights": highlights}

    def _identify_candidates(self) -> list[dict]:
        rallies = self.event_data.get("rallies", [])
        events = self.event_data.get("events", [])
        candidates: list[dict] = []

        for rally in rallies:
            shots = rally.get("shot_count", 0)
            if shots >= HIGHLIGHT_THRESHOLDS["BEST_RALLY"]:
                candidates.append({**rally, "highlight_type": "BEST_RALLY"})
            elif shots >= HIGHLIGHT_THRESHOLDS["LONG_RALLY"]:
                candidates.append({**rally, "highlight_type": "LONG_RALLY"})

        # Winner shots
        for event in events:
            if event["event_type"] in ("SMASH", "WINNER"):
                candidates.append({
                    "start_ms": max(0, event["timestamp_ms"] - 2000),
                    "end_ms": event["timestamp_ms"] + 3000,
                    "duration_ms": 5000,
                    "shot_count": 1,
                    "events": [event],
                    "highlight_type": "WINNER",
                })

        # Sort by duration descending, take top 15
        return sorted(candidates, key=lambda c: c["duration_ms"], reverse=True)[:15]

    async def _generate_clip(self, candidate: dict) -> dict | None:
        """Extract video clip using FFmpeg and upload to storage."""
        try:
            from app.core.config import get_settings
            settings = get_settings()
            
            # Use settings.LOCAL_STORAGE_DIR consistently
            source_path = Path(settings.LOCAL_STORAGE_DIR) / "matches" / self.match_id / "source.mp4"
            if not source_path.exists():
                return None

            start_s = candidate["start_ms"] / 1000.0
            duration_s = candidate["duration_ms"] / 1000.0
            clip_name = f"highlight_{int(candidate['start_ms'])}.mp4"
            out_path = Path(settings.LOCAL_STORAGE_DIR) / "matches" / self.match_id / "highlights" / clip_name
            out_path.parent.mkdir(parents=True, exist_ok=True)

            cmd = [
                "ffmpeg", "-y",
                "-ss", str(start_s),
                "-i", str(source_path),
                "-t", str(duration_s),
                "-c:v", "libx264", "-crf", "23",
                "-c:a", "aac",
                str(out_path),
            ]
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            await proc.communicate()

            if proc.returncode != 0 or not out_path.exists():
                return None

            # Generate thumbnail
            thumb_path = out_path.with_suffix(".jpg")
            thumb_cmd = [
                "ffmpeg", "-y", "-ss", "1",
                "-i", str(out_path),
                "-frames:v", "1", "-q:v", "2",
                str(thumb_path),
            ]
            proc2 = await asyncio.create_subprocess_exec(
                *thumb_cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
            )
            await proc2.communicate()

            # Upload to storage
            from app.services.storage_service import StorageService
            storage = StorageService()
            video_url = await storage.upload_file(
                "highlights", f"{self.match_id}/{clip_name}", str(out_path)
            )
            thumb_url = await storage.upload_file(
                "thumbnails", f"{self.match_id}/{thumb_path.name}", str(thumb_path)
            ) if thumb_path.exists() else None

            # Save to DB
            from app.core.database import db_client
            from datetime import datetime, timezone
            UTC = timezone.utc
            db = db_client.client
            await db.highlight.create(
                data={
                    "matchId": self.match_id,
                    "startTimestamp": datetime.fromtimestamp(candidate["start_ms"] / 1000, UTC),
                    "endTimestamp": datetime.fromtimestamp(
                        (candidate["start_ms"] + candidate["duration_ms"]) / 1000, UTC
                    ),
                    "durationMs": int(candidate["duration_ms"]),
                    "highlightType": candidate["highlight_type"],
                    "videoClipUrl": video_url,
                    "thumbnailUrl": thumb_url,
                }
            )
            return {
                "highlight_type": candidate["highlight_type"],
                "video_url": video_url,
                "thumbnail_url": thumb_url,
                "duration_ms": candidate["duration_ms"],
            }
        except Exception as exc:
            logger.error(f"Highlight clip generation failed: {exc}")
            return None
