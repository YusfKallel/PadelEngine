"""
PadelEngine — 3-Second CV Pipeline Backend Test
================================================
Runs stages 2-4 + analytics on the first 3 seconds of alpha123.mp4
without any DB or Redis dependency.  Writes a JSON report to:
  /Users/oguntayo/Documents/PadelEngine/analysis_report_3sec.json
"""
from __future__ import annotations
import sys, os

# MUST set CWD to backend/ so relative weight paths in config resolve correctly
BACKEND_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "backend")
os.chdir(BACKEND_DIR)
sys.path.insert(0, BACKEND_DIR)

import asyncio, json, time, shutil, math
from pathlib import Path
from datetime import datetime

import cv2
import numpy as np

VIDEO   = "/Users/oguntayo/Documents/PadelEngine/backend/data/media/uploads/alpha123.mp4"
OUTDIR  = Path("/tmp/padel_3sec_test")
REPORT  = Path("/Users/oguntayo/Documents/PadelEngine/analysis_report_3sec.json")
MATCH_ID = "test_3sec"
CLIP_S   = 3          # seconds to analyse
TARGET_FPS = 8.0      # analysis fps — matches production pipeline default

# ── helpers ───────────────────────────────────────────────────────────────────

def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")

def _ok(label: str, t0: float) -> None:
    print(f"  ✅  {label}  ({time.time()-t0:.2f}s)")

def _fail(label: str, exc: Exception) -> None:
    print(f"  ❌  {label}: {exc}")

# ── stage 0: extract frames ───────────────────────────────────────────────────

def extract_frames(video_path: str, out_dir: Path, clip_s: float, target_fps: float) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(video_path)
    assert cap.isOpened(), f"Cannot open {video_path}"

    src_fps   = cap.get(cv2.CAP_PROP_FPS) or 30.0
    src_w     = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    src_h     = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    max_frames = int(src_fps * clip_s)
    stride     = max(1, round(src_fps / target_fps))

    written, read = 0, 0
    while read < max_frames:
        ret, frame = cap.read()
        if not ret:
            break
        if read % stride == 0:
            cv2.imwrite(str(out_dir / f"frame_{written:08d}.jpg"), frame,
                        [cv2.IMWRITE_JPEG_QUALITY, 85])
            written += 1
        read += 1
    cap.release()

    return {
        "video_path"       : video_path,
        "resolution"       : f"{src_w}x{src_h}",
        "fps"              : target_fps,   # analysis fps (not source fps)
        "frames_extracted" : written,
        "duration_seconds" : read / src_fps,
        "frames_path"      : str(out_dir),
        "width"            : src_w,
        "height"           : src_h,
    }

# ── stage 2: court detection (no DB) ─────────────────────────────────────────

async def run_court_detection(frames_path: str) -> dict:
    from app.cv.stages.stage2_court_detection import CourtDetectionStage

    class _FakeDB:
        async def match_find_unique(self, *a, **kw): return None

    stage = CourtDetectionStage(MATCH_ID, frames_path, {})
    # Bypass DB lookup — call _detect_court directly
    frames = sorted(Path(frames_path).glob("*.jpg"))[:10]
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(
        None, stage._detect_court, [str(f) for f in frames]
    )
    return result

# ── stage 3: ball tracking (no Redis) ────────────────────────────────────────

def run_ball_tracking_sync(ingestion: dict, court: dict) -> dict:
    """Run the batch TrackNet pipeline synchronously (no Redis publish)."""
    from app.cv.stages.stage3_ball_tracking import BallTrackingStage
    stage = BallTrackingStage(MATCH_ID, ingestion, court, {})
    return BallTrackingStage._run(stage, ingestion["frames_path"], loop=None)

# ── stage 4: player tracking (no Redis) ──────────────────────────────────────

def run_player_tracking_sync(ingestion: dict, court: dict) -> dict:
    from app.cv.stages.stage4_player_tracking import PlayerTrackingStage
    stage = PlayerTrackingStage(MATCH_ID, ingestion, {}, court_data=court)
    return PlayerTrackingStage._run(stage, ingestion["frames_path"], loop=None)

# ── stage 8: analytics (no DB) ───────────────────────────────────────────────

def run_analytics_sync(ball: dict, player: dict, court: dict) -> dict:
    from app.cv.stages.stage8_analytics import AnalyticsStage

    stage = AnalyticsStage(
        match_id=MATCH_ID,
        ball_data=ball,
        player_data=player,
        event_data={"events": [], "rallies": []},
        config={},
        court_data=court,
    )
    return stage._compute_analytics()

# ── report helpers ────────────────────────────────────────────────────────────

def _sample(lst: list, n: int = 5) -> list:
    """Return up to n evenly-spaced items from a list."""
    if not lst:
        return []
    step = max(1, len(lst) // n)
    return lst[::step][:n]

def _heatmap_summary(heatmap) -> dict:
    if not heatmap:
        return {}
    arr = np.array(heatmap)
    total = int(arr.sum())
    if total == 0:
        return {"total_positions": 0}
    yi, xi = np.unravel_index(arr.argmax(), arr.shape)
    return {
        "total_positions": total,
        "hotspot_grid_x" : int(xi),
        "hotspot_grid_y" : int(yi),
        "hotspot_pct_x"  : round(float(xi) / arr.shape[1] * 100, 1),
        "hotspot_pct_y"  : round(float(yi) / arr.shape[0] * 100, 1),
    }

# ── main ──────────────────────────────────────────────────────────────────────

async def main():
    print("=" * 62)
    print("  PadelEngine — 3-Second CV Pipeline Test")
    print(f"  {_ts()}")
    print("=" * 62)

    if OUTDIR.exists():
        shutil.rmtree(OUTDIR)
    frames_dir = OUTDIR / "frames"

    report = {
        "metadata": {
            "generated_at"  : datetime.now().isoformat(),
            "video"         : VIDEO,
            "clip_seconds"  : CLIP_S,
            "analysis_fps"  : TARGET_FPS,
            "pipeline_version": "2.0-temporal-ensemble",
        },
        "stages": {},
        "summary": {},
        "errors": [],
    }

    total_t0 = time.time()

    # ── 0. Frame extraction ───────────────────────────────────────────────────
    print(f"\n[0/4] Extracting {CLIP_S}s of frames  ({_ts()})")
    t0 = time.time()
    try:
        ingestion = extract_frames(VIDEO, frames_dir, CLIP_S, TARGET_FPS)
        report["stages"]["ingestion"] = {**ingestion, "elapsed_s": round(time.time()-t0, 3)}
        _ok(f"{ingestion['frames_extracted']} frames @ {ingestion['fps']}fps  "
            f"({ingestion['resolution']})", t0)
    except Exception as e:
        _fail("Frame extraction", e)
        report["errors"].append({"stage": "ingestion", "error": str(e)})
        print("Cannot continue without frames — aborting.")
        _write_report(report)
        return

    # ── 1. Court detection ────────────────────────────────────────────────────
    print(f"\n[1/4] Court detection  ({_ts()})")
    t0 = time.time()
    court = {}
    try:
        court = await run_court_detection(ingestion["frames_path"])
        has_H = court.get("homography_matrix") is not None
        conf  = round(float(court.get("confidence", 0)), 4)
        report["stages"]["court_detection"] = {
            "homography_available": has_H,
            "confidence"          : conf,
            "court_type"          : court.get("court_type"),
            "source"              : court.get("source", "hough"),
            "elapsed_s"           : round(time.time()-t0, 3),
        }
        _ok(f"homography={'✅' if has_H else '⚠️ none'}  confidence={conf}", t0)
    except Exception as e:
        _fail("Court detection", e)
        report["errors"].append({"stage": "court_detection", "error": str(e)})

    # ── 2. Ball tracking ──────────────────────────────────────────────────────
    print(f"\n[2/4] Ball tracking (TrackNet + temporal ensemble)  ({_ts()})")
    t0 = time.time()
    ball = {"trajectories": [], "total_detections": 0}
    try:
        loop = asyncio.get_event_loop()
        ball = await loop.run_in_executor(None, run_ball_tracking_sync, ingestion, court)
        trajs = ball.get("trajectories", [])
        visible = [t for t in trajs if t.get("visible")]
        speeds  = [t["speed"] for t in trajs if t.get("speed", 0) > 0]
        sample_trajs = _sample(visible, 5)

        report["stages"]["ball_tracking"] = {
            "total_frames_processed" : len(trajs),
            "total_detections"       : ball.get("total_detections", 0),
            "visibility_pct"         : round(len(visible) / max(len(trajs), 1) * 100, 1),
            "avg_speed_kmh"          : round(float(np.mean(speeds)), 1) if speeds else 0,
            "max_speed_kmh"          : round(float(max(speeds)), 1) if speeds else 0,
            "sample_detections"      : [
                {
                    "frame"     : t["frame_number"],
                    "ts_ms"     : round(t["timestamp_ms"], 1),
                    "x_pct"     : round(t["x"], 2),
                    "y_pct"     : round(t["y"], 2),
                    "speed_kmh" : round(t.get("speed", 0), 1),
                    "confidence": round(t.get("confidence", 0), 3),
                }
                for t in sample_trajs
            ],
            "elapsed_s": round(time.time()-t0, 3),
        }
        _ok(f"{ball['total_detections']} detections / {len(trajs)} frames  "
            f"({report['stages']['ball_tracking']['visibility_pct']}% visible)  "
            f"max={report['stages']['ball_tracking']['max_speed_kmh']} km/h", t0)
    except Exception as e:
        _fail("Ball tracking", e)
        report["errors"].append({"stage": "ball_tracking", "error": str(e)})

    # ── 3. Player tracking ────────────────────────────────────────────────────
    print(f"\n[3/4] Player tracking (YOLOv8 batch)  ({_ts()})")
    t0 = time.time()
    player = {"players": {}, "tracking_data": [], "total_frames": 0}
    try:
        loop = asyncio.get_event_loop()
        player = await loop.run_in_executor(None, run_player_tracking_sync, ingestion, court)
        td = player.get("tracking_data", [])
        all_people = [p for f in td for p in f.get("players", [])]
        unique_ids = set(p["tracking_id"] for p in all_people)
        confs = [p["confidence"] for p in all_people if p.get("confidence", 0) > 0]
        sample_frame = next((f for f in td if f.get("players")), None)

        report["stages"]["player_tracking"] = {
            "total_frames_processed": len(td),
            "unique_track_ids"      : sorted(unique_ids),
            "total_detections"      : len(all_people),
            "avg_confidence"        : round(float(np.mean(confs)), 3) if confs else 0,
            "sample_frame"          : {
                "frame_number": sample_frame["frame_number"],
                "timestamp_ms": round(sample_frame["timestamp_ms"], 1),
                "players": [
                    {
                        "tracking_id": p["tracking_id"],
                        "team"       : p["team"],
                        "x_pct"      : round(p["x"], 2),
                        "y_pct"      : round(p["y"], 2),
                        "bbox"       : [round(v, 2) for v in p["bbox"]],
                        "pos_3d"     : [round(v, 3) for v in p.get("pos_3d", [0, 0])],
                        "confidence" : round(p["confidence"], 3),
                    }
                    for p in sample_frame["players"]
                ],
            } if sample_frame else None,
            "elapsed_s": round(time.time()-t0, 3),
        }
        _ok(f"{len(unique_ids)} unique tracks  {len(all_people)} total detections  "
            f"avg_conf={report['stages']['player_tracking']['avg_confidence']}", t0)
    except Exception as e:
        _fail("Player tracking", e)
        report["errors"].append({"stage": "player_tracking", "error": str(e)})

    # ── 4. Analytics ──────────────────────────────────────────────────────────
    print(f"\n[4/4] Analytics  ({_ts()})")
    t0 = time.time()
    try:
        loop = asyncio.get_event_loop()
        analytics = await loop.run_in_executor(
            None, run_analytics_sync, ball, player, court
        )
        player_stats = analytics.get("player_stats", {})
        ball_stats   = analytics.get("ball_stats", {})

        report["stages"]["analytics"] = {
            "ball_stats": {
                "avg_speed_kmh": round(float(ball_stats.get("avg_speed", 0)), 1),
                "max_speed_kmh": round(float(ball_stats.get("max_speed", 0)), 1),
                "visible_pct"  : round(float(ball_stats.get("visible_pct", 0)), 1),
            },
            "player_stats": {
                str(tid): {
                    "total_distance_m"  : s.get("total_distance", 0),
                    "avg_speed_ms"      : s.get("avg_speed", 0),
                    "max_speed_ms"      : s.get("max_speed", 0),
                    "calories_burned"   : s.get("calories_burned", 0),
                    "performance_score" : s.get("performance_score", 0),
                    "consistency_index" : s.get("consistency_index", 0),
                    "aggression_index"  : s.get("aggression_index", 0),
                    "heatmap_summary"   : _heatmap_summary(s.get("position_heatmap")),
                }
                for tid, s in player_stats.items()
            },
            "elapsed_s": round(time.time()-t0, 3),
        }
        _ok(f"{len(player_stats)} player profiles  "
            f"ball avg={report['stages']['analytics']['ball_stats']['avg_speed_kmh']} km/h", t0)
    except Exception as e:
        _fail("Analytics", e)
        report["errors"].append({"stage": "analytics", "error": str(e)})

    # ── Summary ───────────────────────────────────────────────────────────────
    total_elapsed = round(time.time() - total_t0, 2)
    bt = report["stages"].get("ball_tracking", {})
    pt = report["stages"].get("player_tracking", {})
    an = report["stages"].get("analytics", {})

    report["summary"] = {
        "total_elapsed_s"        : total_elapsed,
        "video_clip_s"           : CLIP_S,
        "frames_extracted"       : ingestion.get("frames_extracted", 0),
        "analysis_fps"           : TARGET_FPS,
        "court_homography"       : report["stages"].get("court_detection", {}).get("homography_available", False),
        "ball_detections"        : bt.get("total_detections", 0),
        "ball_visibility_pct"    : bt.get("visibility_pct", 0),
        "ball_max_speed_kmh"     : bt.get("max_speed_kmh", 0),
        "unique_players_tracked" : len(pt.get("unique_track_ids", [])),
        "player_detections"      : pt.get("total_detections", 0),
        "pipeline_status"        : "PASS" if not report["errors"] else "PARTIAL",
        "errors"                 : len(report["errors"]),
    }

    _write_report(report)

    print("\n" + "=" * 62)
    print("  RESULTS")
    print("=" * 62)
    for k, v in report["summary"].items():
        print(f"  {k:<30} {v}")
    if report["errors"]:
        print("\n  ERRORS:")
        for e in report["errors"]:
            print(f"    [{e['stage']}] {e['error']}")
    print(f"\n  📄  Report → {REPORT}")
    print("=" * 62)


def _write_report(report: dict) -> None:
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    with open(REPORT, "w") as f:
        json.dump(report, f, indent=2, default=str)


if __name__ == "__main__":
    asyncio.run(main())
