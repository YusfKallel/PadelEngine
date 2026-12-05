#!/bin/bash
# Script to safely bundle PadelEngine for transfer to another machine
# Excludes venv, pycache, OS-specific binaries, and temp files

echo "🎾 Bundling PadelEngine for safe transfer..."
cd "$(dirname "$0")"

# Output zip name
ARCHIVE_NAME="padelengine_export_$(date +%Y%m%d).zip"

# Create the archive, securely excluding troublesome directories and large redundant files
zip -r "$ARCHIVE_NAME" . \
    -x "*/venv/*" \
    -x "*/venv2/*" \
    -x "*/__pycache__/*" \
    -x "*/.pytest_cache/*" \
    -x "*/.git/*" \
    -x "*/.DS_Store" \
    -x "*/node_modules/*" \
    -x "*/.next/*" \
    -x "*/tmp_*" \
    -x "*/yolov8*.pt" \
    -x "*/TrackNet*.pt" \
    -x "*/alpha123.mp4" \
    -x "*/.env"

echo "✅ Created safe bundle: $ARCHIVE_NAME"
echo "Note: You will need to recreate the virtual environment and download the ML models on the new machine."
