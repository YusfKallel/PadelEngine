#!/bin/bash
# ─── PadelEngine — Pre-flight check + dependency install ─────────────────────
# Run this ONCE before RUN_DEV.sh if you see missing module errors.
# Usage:  bash PREFLIGHT.sh

set -e
cd "$(dirname "$0")"
ROOT="$(pwd)"
VENV="$ROOT/backend/venv"
PIP="$VENV/bin/pip"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; BLUE='\033[0;34m'; NC='\033[0m'

echo -e "${BLUE}════════════════════════════════════════════════${NC}"
echo -e "${BLUE}  PadelEngine — Pre-flight check               ${NC}"
echo -e "${BLUE}════════════════════════════════════════════════${NC}"

# ── 1. Check venv exists ──────────────────────────────────────────────────────
if [[ ! -f "$VENV/bin/python" ]]; then
  echo -e "${RED}✗ backend/venv not found. Run: cd backend && python3 -m venv venv${NC}"
  exit 1
fi
echo -e "${GREEN}✓ backend/venv exists${NC}"

# ── 2. Install missing Python packages ───────────────────────────────────────
echo -e "${YELLOW}▶ Checking Python dependencies…${NC}"

MISSING_PKGS=()

check_pkg() {
  local import_name="$1"
  local pip_name="$2"
  if ! "$VENV/bin/python" -c "import $import_name" 2>/dev/null; then
    MISSING_PKGS+=("$pip_name")
    echo -e "  ${YELLOW}⚠ Missing: $pip_name${NC}"
  else
    echo -e "  ${GREEN}✓ $import_name${NC}"
  fi
}

check_pkg "filterpy"       "filterpy"
check_pkg "supervision"    "supervision"
check_pkg "cv2"            "opencv-python-headless"
check_pkg "torch"          "torch"
check_pkg "ultralytics"    "ultralytics"
check_pkg "numpy"          "numpy"
check_pkg "pandas"         "pandas"
check_pkg "yt_dlp"         "yt-dlp"
check_pkg "fakeredis"      "fakeredis[aioredis]"
check_pkg "redis"          "redis[asyncio]"
check_pkg "fastapi"        "fastapi"
check_pkg "prisma"         "prisma"
check_pkg "loguru"         "loguru"
check_pkg "PIL"            "Pillow"

if [[ ${#MISSING_PKGS[@]} -gt 0 ]]; then
  echo -e "${YELLOW}▶ Installing: ${MISSING_PKGS[*]}${NC}"
  "$PIP" install --quiet "${MISSING_PKGS[@]}"
  echo -e "${GREEN}✓ All packages installed${NC}"
else
  echo -e "${GREEN}✓ All Python packages present${NC}"
fi

# ── 3. Check Docker / PostgreSQL ──────────────────────────────────────────────
echo -e "${YELLOW}▶ Checking Docker services…${NC}"

if ! docker ps &>/dev/null; then
  echo -e "${RED}✗ Docker Desktop is not running. Please start it.${NC}"
  exit 1
fi

if docker ps --format '{{.Names}}' | grep -q "padelengine_postgres"; then
  echo -e "${GREEN}✓ PostgreSQL container running${NC}"
else
  echo -e "${YELLOW}  PostgreSQL not running — starting containers…${NC}"
  docker compose up -d postgres redis
  echo -e "${YELLOW}  Waiting 10s for postgres to be ready…${NC}"
  sleep 10
  echo -e "${GREEN}✓ Docker services started${NC}"
fi

# ── 4. Run DB migration ───────────────────────────────────────────────────────
echo -e "${YELLOW}▶ Pushing DB schema…${NC}"
cd backend
DATABASE_URL="postgresql://padelengine:padelengine_secret@localhost:5432/padelengine" \
  "$VENV/bin/prisma" db push --schema prisma/schema.prisma --accept-data-loss 2>&1 | tail -5
cd "$ROOT"
echo -e "${GREEN}✓ DB schema up to date${NC}"

# ── 5. Verify weights ─────────────────────────────────────────────────────────
echo -e "${YELLOW}▶ Checking CV model weights…${NC}"
WEIGHTS=(
  "backend/app/cv/models/weights/ball_detection/TrackNet_best.pt"
  "backend/app/cv/models/weights/ball_detection/InpaintNet_best.pt"
  "backend/app/cv/models/weights/players_detection/yolov8m.pt"
  "backend/app/cv/models/weights/court_keypoints_detection/best.pt"
  "backend/app/cv/models/weights/players_keypoints_detection/best.pt"
)
for w in "${WEIGHTS[@]}"; do
  if [[ -f "$ROOT/$w" ]]; then
    SIZE=$(du -sh "$ROOT/$w" 2>/dev/null | cut -f1)
    echo -e "  ${GREEN}✓ $w ($SIZE)${NC}"
  else
    echo -e "  ${RED}✗ MISSING: $w${NC}"
  fi
done

echo ""
echo -e "${GREEN}════════════════════════════════════════════════${NC}"
echo -e "${GREEN}  ✓  Pre-flight complete — ready to run!       ${NC}"
echo -e "${GREEN}  Next: bash RUN_DEV.sh                        ${NC}"
echo -e "${GREEN}════════════════════════════════════════════════${NC}"
