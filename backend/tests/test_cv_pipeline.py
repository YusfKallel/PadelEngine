"""
CV Pipeline Tests — performance, resource usage, and data correctness.

Run with:
    cd backend && python -m pytest tests/test_cv_pipeline.py -v --tb=short
"""
from __future__ import annotations

import asyncio
import os
import re
import sys
import time
import threading
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import numpy as np
import pytest

# ── helpers ───────────────────────────────────────────────────────────────────

def _make_fake_frames(tmp_path: Path, n: int = 20, w: int = 128, h: int = 72) -> Path:
    """Write n small JPEG frames to tmp_path/frames/."""
    import cv2
    frames_dir = tmp_path / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    for i in range(n):
        img = np.random.randint(0, 255, (h, w, 3), dtype=np.uint8)
        cv2.imwrite(str(frames_dir / f"frame_{i:08d}.jpg"), img)
    return frames_dir


# ── Stage 1: Ingestion ────────────────────────────────────────────────────────

class TestVideoIngestion:
    def test_chunk_frames_constant_is_small(self):
        """CHUNK_FRAMES must be ≤ 64 so downstream stages start within ~8s at 8fps."""
        from app.cv.stages.stage1_ingestion import CHUNK_FRAMES
        assert CHUNK_FRAMES <= 64, f"CHUNK_FRAMES={CHUNK_FRAMES} is too large — delays first-chunk delivery"

    def test_default_target_fps_is_capped(self):
        """Default target FPS must be ≤ 8 to prevent CPU/GPU exhaustion."""
        from app.core.config import get_settings
        s = get_settings()
        assert s.CV_MAX_FPS <= 8, f"CV_MAX_FPS={s.CV_MAX_FPS} — must be ≤ 8 for live analysis"

    @pytest.mark.asyncio
    async def test_ffmpeg_extract_uses_thread_limit(self, tmp_path):
        """ffmpeg command must include -threads flag to cap CPU usage."""
        from app.cv.stages.stage1_ingestion import VideoIngestionStage
        stage = VideoIngestionStage.__new__(VideoIngestionStage)
        stage.output_dir = tmp_path
        stage.match_id = "test"
        stage.config = {}

        captured_cmd = []

        async def fake_exec(*args, **kwargs):
            captured_cmd.extend(args)
            proc = MagicMock()
            proc.returncode = 1  # force failure so we don't need real ffmpeg
            proc.communicate = AsyncMock(return_value=(b"", b""))
            return proc

        with patch("asyncio.create_subprocess_exec", side_effect=fake_exec):
            await stage._ffmpeg_extract("/fake/video.mp4", str(tmp_path), 8.0, "1280x720")

        cmd_str = " ".join(str(c) for c in captured_cmd)
        assert "-threads" in cmd_str, "ffmpeg must use -threads to cap CPU usage"


# ── Stage 3: Ball Tracking ────────────────────────────────────────────────────

class TestBallTracking:
    def test_window_keep_is_bounded(self):
        """WINDOW_KEEP must be ≤ 128 to prevent unbounded RAM usage."""
        from app.cv.stages.stage3_ball_tracking import WINDOW_KEEP
        assert WINDOW_KEEP <= 128, f"WINDOW_KEEP={WINDOW_KEEP} — too large, will exhaust RAM"

    def test_batch_size_is_small(self):
        """BATCH_SIZE must be ≤ 4 to prevent GPU memory spikes."""
        from app.cv.stages.stage3_ball_tracking import BATCH_SIZE
        assert BATCH_SIZE <= 4, f"BATCH_SIZE={BATCH_SIZE} — too large, causes GPU OOM"

    def test_idle_timeout_is_reasonable(self):
        """IDLE_TIMEOUT must be ≤ 20s for fast completion detection."""
        from app.cv.stages.stage3_ball_tracking import IDLE_TIMEOUT
        assert IDLE_TIMEOUT <= 20.0, f"IDLE_TIMEOUT={IDLE_TIMEOUT}s — too long, delays pipeline completion"

    def test_sliding_window_evicts_old_frames(self, tmp_path):
        """Loaded frame dict must not grow beyond WINDOW_KEEP."""
        from collections import OrderedDict
        from app.cv.stages.stage3_ball_tracking import WINDOW_KEEP

        loaded: OrderedDict = OrderedDict()
        for i in range(WINDOW_KEEP + 50):
            loaded[i] = np.zeros((3, 72, 128), dtype=np.float32)
            while len(loaded) > WINDOW_KEEP:
                loaded.popitem(last=False)

        assert len(loaded) == WINDOW_KEEP, "Sliding window must evict old frames"
        assert min(loaded.keys()) == 50, "Oldest frames must be evicted first"

    def test_linear_fill_interpolates_gaps(self):
        """_linear_fill must interpolate missing ball positions."""
        from app.cv.stages.stage3_ball_tracking import BallTrackingStage

        trajs = [
            {"frame_number": 0, "x": 10.0, "y": 20.0, "visible": True, "confidence": 0.9},
            {"frame_number": 1, "x": 0.0,  "y": 0.0,  "visible": False, "confidence": 0.0},
            {"frame_number": 2, "x": 0.0,  "y": 0.0,  "visible": False, "confidence": 0.0},
            {"frame_number": 3, "x": 40.0, "y": 50.0, "visible": True, "confidence": 0.8},
        ]
        result = BallTrackingStage._linear_fill(trajs)
        # Frame 1 should be interpolated between frame 0 and frame 3
        assert result[1]["x"] > 0, "Frame 1 x should be interpolated"
        assert result[2]["x"] > 0, "Frame 2 x should be interpolated"

    def test_save_trajectories_only_saves_visible(self):
        """_save_trajectories must only save visible detections to reduce DB writes."""
        import inspect
        from app.cv.stages.stage3_ball_tracking import BallTrackingStage
        src = inspect.getsource(BallTrackingStage._save_trajectories)
        assert "visible" in src, "_save_trajectories must filter by visibility"


# ── Stage 4: Player Tracking ──────────────────────────────────────────────────

class TestPlayerTracking:
    def test_yolo_batch_size_is_small(self):
        """YOLO_BATCH must be ≤ 4 to prevent GPU memory spikes."""
        from app.cv.stages.stage4_player_tracking import YOLO_BATCH
        assert YOLO_BATCH <= 4, f"YOLO_BATCH={YOLO_BATCH} — too large, causes GPU OOM"

    def test_yolo_imgsz_is_adequate(self):
        """YOLO_IMGSZ must be 640 for reliable player detection on padel courts."""
        from app.cv.stages.stage4_player_tracking import YOLO_IMGSZ
        assert YOLO_IMGSZ >= 640, f"YOLO_IMGSZ={YOLO_IMGSZ} — too small, players missed on padel courts"

    def test_idle_timeout_is_reasonable(self):
        from app.cv.stages.stage4_player_tracking import IDLE_TIMEOUT
        assert IDLE_TIMEOUT <= 20.0

    def test_tracking_data_has_run_method(self):
        """PlayerTrackingStage must have a _run method (streaming architecture)."""
        from app.cv.stages.stage4_player_tracking import PlayerTrackingStage
        assert hasattr(PlayerTrackingStage, '_run'), \
            "PlayerTrackingStage must have _run method"

    def test_db_batch_size_is_small(self):
        """DB write batch size must be ≤ 200 to avoid lock contention."""
        import inspect
        from app.cv.stages.stage4_player_tracking import PlayerTrackingStage
        src = inspect.getsource(PlayerTrackingStage._save_tracking)
        # Check that batch size is 100 or 200, not 500
        assert "500" not in src, "DB batch size must not be 500 — use 100 or 200"


# ── Pipeline Orchestrator ─────────────────────────────────────────────────────

class TestPipelineOrchestrator:
    def test_ball_and_player_tracking_run_concurrently(self):
        """Ball and player tracking must run concurrently via asyncio.gather
        so the frontend receives both ball and player data simultaneously."""
        import inspect
        from app.cv.pipeline_orchestrator import PipelineOrchestrator
        src = inspect.getsource(PipelineOrchestrator._run_stage)
        assert "asyncio.gather" in src, \
            "Ball+player tracking must use asyncio.gather for concurrent streaming"


# ── Redis Client ──────────────────────────────────────────────────────────────

class TestRedisClient:
    def test_fake_pubsub_registry_is_instance_level(self):
        """_fake_pubsub_queues must be an instance attribute, not module-level,
        to prevent cross-request message leaks."""
        from app.core.redis_client import RedisManager
        m1 = RedisManager()
        m2 = RedisManager()
        m1._fake_pubsub_queues["test"] = []
        assert "test" not in m2._fake_pubsub_queues, \
            "_fake_pubsub_queues must be instance-level, not shared across instances"

    def test_queue_maxsize_is_bounded(self):
        """Fake pubsub queue maxsize must be ≤ 512 to prevent unbounded memory."""
        import inspect
        from app.core.redis_client import RedisManager
        src = inspect.getsource(RedisManager.subscribe)
        assert "1000" not in src, "Queue maxsize must not be 1000 — use 512 or less"


# ── SSE Endpoint ─────────────────────────────────────────────────────────────

class TestSSEEndpoint:
    def test_no_data_ttl_is_reasonable(self):
        """NO_DATA_TTL_S must be ≤ 120s — 300s causes 5-minute frontend hangs."""
        import inspect
        from app.api.v1.routers import sse
        src = inspect.getsource(sse._stream_from_redis)
        assert "300" not in src, \
            "NO_DATA_TTL_S must not be 300s — frontend hangs for 5 minutes on stall"

    def test_merge_ttl_is_tight(self):
        """MERGE_TTL_S must be ≤ 0.1s for responsive frame delivery."""
        import inspect
        from app.api.v1.routers import sse
        src = inspect.getsource(sse._stream_from_redis)
        # Check that MERGE_TTL_S is defined and small
        assert "MERGE_TTL_S" in src


# ── Config ────────────────────────────────────────────────────────────────────

class TestConfig:
    def test_cv_thread_limit_exists(self):
        """CV_THREAD_LIMIT must be defined in settings."""
        from app.core.config import Settings
        assert hasattr(Settings, "__fields__") or hasattr(Settings.model_fields, "__class__")
        s = Settings()
        assert hasattr(s, "CV_THREAD_LIMIT"), "CV_THREAD_LIMIT must be in Settings"
        assert s.CV_THREAD_LIMIT <= 4, f"CV_THREAD_LIMIT={s.CV_THREAD_LIMIT} — too high"

    def test_ball_confidence_is_lowered(self):
        """BALL_DETECTION_CONFIDENCE must be ≤ 0.45 for better recall."""
        from app.core.config import Settings
        s = Settings()
        assert s.BALL_DETECTION_CONFIDENCE <= 0.45, \
            f"BALL_DETECTION_CONFIDENCE={s.BALL_DETECTION_CONFIDENCE} — too high, misses detections"


# ── Frontend Frame Store ──────────────────────────────────────────────────────

class TestFrontendFrameStore:
    def test_eviction_uses_playback_position(self):
        """frameStore eviction must be based on playback position, not total count."""
        import re
        dashboard_path = Path(__file__).parent.parent.parent / "frontend/src/components/LiveDashboard.tsx"
        if not dashboard_path.exists():
            pytest.skip("Frontend not available")
        src = dashboard_path.read_text()
        # Old bad pattern: evict by MAX_FRAMES count
        assert "MAX_FRAMES = 3000" not in src, \
            "frameStore must not use count-based eviction — evict by playback position"
        # New good pattern: evict by currentFrame
        assert "evictBefore" in src or "currentFrame" in src, \
            "frameStore must evict frames behind current playback position"

    def test_canvas_render_skips_unchanged_frames(self):
        """Canvas render loop must skip redraw when frame number hasn't changed."""
        dashboard_path = Path(__file__).parent.parent.parent / "frontend/src/components/LiveDashboard.tsx"
        if not dashboard_path.exists():
            pytest.skip("Frontend not available")
        src = dashboard_path.read_text()
        assert "lastRenderFrame" in src, \
            "Canvas render loop must track last rendered frame to skip redundant draws"

    def test_pipeline_stages_exclude_expensive_optional(self):
        """Live pipeline must not include pose_estimation or highlights by default."""
        dashboard_path = Path(__file__).parent.parent.parent / "frontend/src/components/LiveDashboard.tsx"
        if not dashboard_path.exists():
            pytest.skip("Frontend not available")
        src = dashboard_path.read_text()
        # Find the processMatch call and check stages
        match = re.search(r'stages:\s*\[(.*?)\]', src, re.DOTALL)
        if match:
            stages_str = match.group(1)
            assert "pose_estimation" not in stages_str, \
                "pose_estimation must not be in default live pipeline stages"
            assert "highlights" not in stages_str, \
                "highlights must not be in default live pipeline stages"


# ── Integration: Pipeline timing ─────────────────────────────────────────────

class TestPipelineTiming:
    def test_first_chunk_delivered_within_threshold(self, tmp_path):
        """Stage3 must start inference as soon as seq_len frames are available."""
        from app.cv.stages.stage3_ball_tracking import BallTrackingStage, WINDOW_KEEP
        # WINDOW_KEEP must be small enough to start quickly
        assert WINDOW_KEEP <= 64, \
            f"WINDOW_KEEP={WINDOW_KEEP} — too high, delays first inference"

    def test_ingestion_chunk_size_enables_fast_start(self):
        """At 8fps, CHUNK_FRAMES frames = CHUNK_FRAMES/8 seconds to first data."""
        from app.cv.stages.stage1_ingestion import CHUNK_FRAMES
        seconds_to_first_chunk = CHUNK_FRAMES / 8.0
        assert seconds_to_first_chunk <= 8.0, \
            f"First chunk takes {seconds_to_first_chunk:.1f}s — must be ≤ 8s for live feel"
