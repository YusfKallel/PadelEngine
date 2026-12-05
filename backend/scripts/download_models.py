#!/usr/bin/env python3
"""
Download CV model weights for PadelEngine.

This script downloads pre-trained model weights required for the CV pipeline.
Models are downloaded from Hugging Face or other public repositories.

Usage:
    python scripts/download_models.py [--output-dir PATH]

Default output directory: backend/app/cv/models/weights
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# Add backend to path
sys.path.insert(0, str(Path(__file__).parent.parent))

# Model download URLs
MODELS = {
    "yolov8_ball.pt": {
        "url": "https://github.com/ultralytics/assets/releases/download/v0.0.0/yolov8n.pt",
        "description": "YOLOv8 nano for ball detection (placeholder - train custom model)",
        "size_mb": 6.2,
    },
    "yolov8m.pt": {
        "url": "https://github.com/ultralytics/assets/releases/download/v0.0.0/yolov8m.pt",
        "description": "YOLOv8 medium for person detection",
        "size_mb": 49.7,
    },
    "court_keypoints/best.pt": {
        "url": "https://github.com/ultralytics/assets/releases/download/v0.0.0/yolov8n-pose.pt",
        "description": "YOLOv8 pose for court detection (placeholder)",
        "size_mb": 7.4,
    },
    "players_keypoints/best.pt": {
        "url": "https://github.com/ultralytics/assets/releases/download/v0.0.0/yolov8m-pose.pt",
        "description": "YOLOv8 pose for player keypoints",
        "size_mb": 55.2,
    },
    "tracknet/TrackNet_best.pt": {
        "url": None,  # Custom model - needs training
        "description": "TrackNetv3 for ball tracking - requires custom training",
        "size_mb": 0,
        "note": "This model needs to be trained on your ball tracking dataset",
    },
    "inpaintnet/InpaintNet_best.pt": {
        "url": None,  # Custom model - needs training
        "description": "InpaintNet for ball trajectory smoothing - requires custom training",
        "size_mb": 0,
        "note": "This model needs to be trained on your ball tracking dataset",
    },
}


def download_file(url: str, dest: Path) -> bool:
    """Download a file from URL with progress bar."""
    import httpx
    from rich.progress import Progress, DownloadColumn, TransferSpeedColumn
    
    print(f"\nDownloading: {dest.name}")
    print(f"Source: {url}")
    
    try:
        with httpx.stream("GET", url, follow_redirects=True, timeout=30.0) as response:
            response.raise_for_status()
            total = int(response.headers.get("Content-Length", 0))
            
            with Progress(
                *Progress.get_default_columns(),
                DownloadColumn(),
                TransferSpeedColumn(),
            ) as progress:
                task = progress.add_task("Download", total=total)
                
                with open(dest, "wb") as f:
                    for chunk in response.iter_bytes(chunk_size=8192):
                        f.write(chunk)
                        progress.update(task, advance=len(chunk))
        
        print(f"✓ Downloaded to: {dest}")
        return True
        
    except httpx.HTTPError as e:
        print(f"✗ Download failed: {e}")
        return False
    except Exception as e:
        print(f"✗ Error: {e}")
        return False


def main():
    parser = argparse.ArgumentParser(description="Download CV models for PadelEngine")
    parser.add_argument(
        "--output-dir",
        type=str,
        default=str(Path(__file__).parent.parent / "app" / "cv" / "models" / "weights"),
        help="Output directory for model weights",
    )
    parser.add_argument(
        "--list-only",
        action="store_true",
        help="List available models without downloading",
    )
    args = parser.parse_args()
    
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    
    print("=" * 60)
    print("PadelEngine - CV Model Downloader")
    print("=" * 60)
    print(f"\nOutput directory: {output_dir}")
    
    if args.list_only:
        print("\nAvailable models:")
        for name, info in MODELS.items():
            status = "✓" if info["url"] else "⚠ (requires training)"
            size = f"{info['size_mb']:.1f} MB" if info['size_mb'] > 0 else "N/A"
            print(f"\n  {status} {name}")
            print(f"     Description: {info['description']}")
            print(f"     Size: {size}")
            if "note" in info:
                print(f"     Note: {info['note']}")
        return
    
    # Create subdirectories
    (output_dir / "court_keypoints").mkdir(exist_ok=True)
    (output_dir / "players_keypoints").mkdir(exist_ok=True)
    (output_dir / "tracknet").mkdir(exist_ok=True)
    (output_dir / "inpaintnet").mkdir(exist_ok=True)
    (output_dir / "players_detection").mkdir(exist_ok=True)
    
    downloaded = 0
    skipped = 0
    failed = 0
    
    print("\n" + "=" * 60)
    print("Downloading models...")
    print("=" * 60)
    
    for name, info in MODELS.items():
        dest = output_dir / name
        
        # Skip if already exists
        if dest.exists():
            print(f"\n⊘ Skipping {name} (already exists)")
            skipped += 1
            continue
        
        # Skip models without download URL
        if not info["url"]:
            print(f"\n⊘ Skipping {name}: {info.get('note', 'No download URL')}")
            skipped += 1
            continue
        
        # Download
        if download_file(info["url"], dest):
            downloaded += 1
        else:
            failed += 1
    
    # Summary
    print("\n" + "=" * 60)
    print("Download Summary")
    print("=" * 60)
    print(f"  Downloaded: {downloaded}")
    print(f"  Skipped:    {skipped}")
    print(f"  Failed:     {failed}")
    
    if failed > 0:
        print("\n⚠ Some downloads failed. Check your internet connection.")
        sys.exit(1)
    
    print("\n✓ Model download complete!")
    print("\nNote: Some models (TrackNet, InpaintNet) require custom training.")
    print("See docs/training.md for instructions.")


if __name__ == "__main__":
    main()
