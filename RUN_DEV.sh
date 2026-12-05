#!/bin/bash
# ─── PadelEngine — One-command Dev Startup ───────────────────────────────────
set -e
cd "$(dirname "$0")"
ROOT="$(pwd)"
VENV="$ROOT/backend/venv"   # Full venv with cv2, torch, ultralytics, yt-dlp
BACKEND="$ROOT/backend"
FRONTEND_DEV="$ROOT/.tmp-nm"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; RED='\033[0;31m'; NC='\033[0m'

DB_URL="postgresql://padelengine:padelengine_secret@localhost:5432/padelengine"
STORAGE="$BACKEND/data/media"   # must match where uploads.py writes files

cleanup() {
  echo -e "\n${YELLOW}Stopping services…${NC}"
  pkill -f "uvicorn.*8000" 2>/dev/null || true
  pkill -f "vite.*5173"    2>/dev/null || true
  exit 0
}
trap cleanup SIGINT SIGTERM

for arg in "$@"; do [[ "$arg" == "--migrate" ]] && {
  echo -e "${BLUE}▶ Applying DB schema…${NC}"
  cd "$BACKEND"
  DATABASE_URL="$DB_URL" "$VENV/bin/prisma" db push --schema prisma/schema.prisma
  cd "$ROOT"
  echo -e "${GREEN}  ✓ Done${NC}"
}; done

pkill -f "uvicorn.*8000" 2>/dev/null || true
pkill -f "vite.*5173"    2>/dev/null || true
sleep 1

mkdir -p "$STORAGE/uploads" "$STORAGE/frames" "$STORAGE/matches" "$STORAGE/profile-images"

echo -e "${BLUE}▶ Starting Backend on :8000…${NC}"
cd "$BACKEND"
DATABASE_URL="$DB_URL" \
PYTHONPATH="$BACKEND" \
LOCAL_STORAGE_DIR="./data/media" \
STORAGE_BASE_URL="http://localhost:8000/media" \
CORS_ORIGINS='["http://localhost:5173","http://localhost:3000"]' \
  "$VENV/bin/uvicorn" app.main:app --host 0.0.0.0 --port 8000 --reload --log-level info \
  2>&1 | sed 's/^/\x1b[36m[API]\x1b[0m /' &
cd "$ROOT"

echo -e "${YELLOW}  Waiting for backend…${NC}"
for i in {1..30}; do
  curl -sf http://localhost:8000/health >/dev/null 2>&1 && echo -e "${GREEN}  ✓ Backend ready${NC}" && break
  [[ $i -eq 30 ]] && echo -e "${RED}  ✗ Backend failed to start${NC}" && exit 1
  sleep 1
done

VITE_BIN="$FRONTEND_DEV/node_modules/.bin/vite"
if [[ -f "$VITE_BIN" ]]; then
  echo -e "${BLUE}▶ Starting Frontend on :5173…${NC}"
  cd "$FRONTEND_DEV"
  "$VITE_BIN" 2>&1 | sed 's/^/\x1b[35m[UI]\x1b[0m /' &
  cd "$ROOT"
  sleep 3
  echo -e "${GREEN}  ✓ Frontend at http://localhost:5173${NC}"
else
  echo -e "${RED}  ✗ Frontend not found. Run: cd .tmp-nm && npm install${NC}"
  exit 1
fi

echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  ✓  PadelEngine running                     ║${NC}"
echo -e "${GREEN}║  App:      http://localhost:5173             ║${NC}"
echo -e "${GREEN}║  API:      http://localhost:8000             ║${NC}"
echo -e "${GREEN}║  API Docs: http://localhost:8000/docs        ║${NC}"
echo -e "${YELLOW}║  Ctrl+C to stop                             ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"
echo ""
wait
