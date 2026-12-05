"""
3-Second CV Pipeline Test - Generate JSON Analysis Report

This script runs a quick 3-second analysis of a video through the CV pipeline
and generates a comprehensive JSON report of the results.
"""
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent / "backend"))

import asyncio
import json
import time
from pathlib import Path
from datetime import datetime
from typing import Any

import cv2
import numpy as np


async def extract_3_seconds(video_path: str, output_dir: Path, target_fps: int = 30) -> dict[str, Any]:
    """Extract first 3 seconds of video as frames."""
    output_dir.mkdir(parents=True, exist_ok=True)
    
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Cannot open video: {video_path}")
    
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total_frames = int(fps * 3)  # 3 seconds
    
    print(f"Video: {width}x{height} @ {fps}fps")
    print(f"Extracting {total_frames} frames (3 seconds)...")
    
    frames_extracted = 0
    for i in range(total_frames):
        ret, frame = cap.read()
        if not ret:
            break
        frame_path = output_dir / f"frame_{i:08d}.jpg"
        cv2.imwrite(str(frame_path), frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        frames_extracted += 1
    
    cap.release()
    print(f"Extracted {frames_extracted} frames to {output_dir}")
    
    return {
        "video_path": video_path,
        "resolution": f"{width}x{height}",
        "fps": fps,
        "frames_extracted": frames_extracted,
        "duration_seconds": frames_extracted / fps,
        "frames_path": str(output_dir),
    }


async def run_court_detection(frames_path: Path) -> dict[str, Any]:
    """Run court detection on extracted frames."""
    from app.cv.stages.stage2_court_detection import CourtDetectionStage
    
    stage = CourtDetectionStage(
        match_id="test_3sec",
        frames_path=str(frames_path),
        config={}
    )
    return await stage.run()


async def run_ball_tracking(ingestion_data: dict, court_data: dict) -> dict[str, Any]:
    """Run ball tracking on extracted frames."""
    from app.cv.stages.stage3_ball_tracking import BallTrackingStage
    
    stage = BallTrackingStage(
        match_id="test_3sec",
        ingestion_data=ingestion_data,
        court_data=court_data,
        config={"target_fps": 30}
    )
    return await stage.run()


async def run_player_tracking(ingestion_data: dict, court_data: dict) -> dict[str, Any]:
    """Run player tracking on extracted frames."""
    from app.cv.stages.stage4_player_tracking import PlayerTrackingStage
    
    stage = PlayerTrackingStage(
        match_id="test_3sec",
        ingestion_data=ingestion_data,
        config={"target_fps": 30},
        court_data=court_data
    )
    return await stage.run()


async def run_analytics(ball_data: dict, player_data: dict, court_data: dict) -> dict[str, Any]:
    """Run analytics on tracking data."""
    from app.cv.stages.stage8_analytics import AnalyticsStage
    
    stage = AnalyticsStage(
        match_id="test_3sec",
        ball_data=ball_data,
        player_data=player_data,
        event_data={"events": [], "rallies": []},
        config={},
        court_data=court_data
    )
    
    # Skip DB save for standalone test
    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, stage._compute_analytics)
    return result


async def main():
    """Main entry point."""
    print("=" * 60)
    print("3-Second CV Pipeline Analysis")
    print("=" * 60)
    
    # Use the uploaded video
    video_path = "/Users/oguntayo/Documents/PadelEngine/backend/data/media/uploads/d6d0c74a5d54445aa2e4519918fc360a.mp4"
    temp_dir = Path("/tmp/padel_3sec_test")
    frames_dir = temp_dir / "frames"
    
    # Clean up previous run
    import shutil
    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    
    results = {
        "metadata": {
            "timestamp": datetime.now().isoformat(),
            "video_path": video_path,
            "analysis_type": "3_second_cv_pipeline_test",
        },
        "stages": {}
    }
    
    # Stage 1: Ingestion (frame extraction)
    print("\n[1/5] Extracting frames...")
    start = time.time()
    ingestion_result = await extract_3_seconds(video_path, frames_dir)
    results["stages"]["ingestion"] = {
        **ingestion_result,
        "duration_seconds": time.time() - start
    }
    print(f"✓ Ingestion complete in {results['stages']['ingestion']['duration_seconds']:.2f}s")
    
    # Stage 2: Court Detection
    print("\n[2/5] Detecting court...")
    start = time.time()
    court_result = await run_court_detection(frames_dir)
    results["stages"]["court_detection"] = {
        **court_result,
        "duration_seconds": time.time() - start
    }
    print(f"✓ Court detection complete in {results['stages']['court_detection']['duration_seconds']:.2f}s")
    
    # Stage 3: Ball Tracking
    print("\n[3/5] Tracking ball...")
    start = time.time()
    ball_result = await run_ball_tracking(ingestion_result, court_result)
    results["stages"]["ball_tracking"] = {
        "total_detections": ball_result.get("total_detections", 0),
        "trajectories_count": len(ball_result.get("trajectories", [])),
        "sample_trajectories": ball_result.get("trajectories", [])[:5],  # First 5
        "duration_seconds": time.time() - start
    }
    print(f"✓ Ball tracking complete in {results['stages']['ball_tracking']['duration_seconds']:.2f}s")
    
    # Stage 4: Player Tracking
    print("\n[4/5] Tracking players...")
    start = time.time()
    player_result = await run_player_tracking(ingestion_result, court_result)
    results["stages"]["player_tracking"] = {
        "total_detections": player_result.get("total_detections", 0),
        "frames_processed": len(player_result.get("tracking_data", [])),
        "sample_frame": player_result.get("tracking_data", [{}])[0] if player_result.get("tracking_data") else None,
        "duration_seconds": time.time() - start
    }
    print(f"✓ Player tracking complete in {results['stages']['player_tracking']['duration_seconds']:.2f}s")
    
    # Stage 5: Analytics
    print("\n[5/5] Computing analytics...")
    start = time.time()
    analytics_result = await run_analytics(ball_result, player_result, court_result)
    results["stages"]["analytics"] = {
        **analytics_result,
        "duration_seconds": time.time() - start
    }
    print(f"✓ Analytics complete in {results['stages']['analytics']['duration_seconds']:.2f}s")
    
    # Summary
    total_time = sum(s.get("duration_seconds", 0) for s in results["stages"].values())
    results["summary"] = {
        "total_pipeline_time_seconds": total_time,
        "video_duration_analyzed": ingestion_result.get("duration_seconds", 0),
        "frames_processed": ingestion_result.get("frames_extracted", 0),
        "court_detected": court_result.get("detected", False),
        "ball_detections": ball_result.get("total_detections", 0),
        "players_tracked": player_result.get("total_detections", 0),
    }
    
    # Save JSON report
    report_path = Path("/tmp/padel_3sec_analysis_report.json")
    with open(report_path, "w") as f:
        json.dump(results, f, indent=2, default=str)
    
    print("\n" + "=" * 60)
    print("ANALYSIS SUMMARY")
    print("=" * 60)
    print(f"Video duration analyzed: {results['summary']['video_duration_analyzed']:.2f}s")
    print(f"Frames processed: {results['summary']['frames_processed']}")
    print(f"Total pipeline time: {results['summary']['total_pipeline_time_seconds']:.2f}s")
    print(f"Court detected: {results['summary']['court_detected']}")
    print(f"Ball detections: {results['summary']['ball_detections']}")
    print(f"Players tracked: {results['summary']['players_tracked']}")
    print(f"\n✓ JSON report saved to: {report_path}")
    print("=" * 60)
    
    return results


if __name__ == "__main__":
    asyncio.run(main())
