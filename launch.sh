#!/bin/bash
# ─── PadelEngine — One-command Dev Launcher ───────────────────────────────────
# Syncs frontend/src → .tmp-nm/src then starts backend + Vite.
# Usage: bash launch.sh
set -e
cd "$(dirname "$0")"
ROOT="$(pwd)"
VENV="$ROOT/backend/venv"
BACKEND="$ROOT/backend"
FRONTEND_DEV="$ROOT/.tmp-nm"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; RED='\033[0;31m'; NC='\033[0m'

DB_URL="postgresql://padelengine:padelengine_secret@localhost:5432/padelengine"
STORAGE="$BACKEND/data/media"

cleanup() {
  echo -e "\n${YELLOW}Stopping services…${NC}"
  pkill -f "uvicorn.*8000" 2>/dev/null || true
  pkill -f "vite.*5173"    2>/dev/null || true
  exit 0
}
trap cleanup SIGINT SIGTERM

# Kill any existing processes
pkill -f "uvicorn.*8000" 2>/dev/null || true
pkill -f "vite.*5173"    2>/dev/null || true
sleep 1

# Sync latest frontend source into the dev working directory
echo -e "${BLUE}▶ Syncing frontend/src → .tmp-nm/src…${NC}"
rsync -a --delete "$ROOT/frontend/src/" "$FRONTEND_DEV/src/"
echo -e "${GREEN}  ✓ Frontend source synced${NC}"

# Create storage directories
mkdir -p "$STORAGE/uploads" "$STORAGE/frames" "$STORAGE/matches" "$STORAGE/profile-images"

# Start backend (development mode — graceful DB fallback)
echo -e "${BLUE}▶ Starting Backend on :8000…${NC}"
cd "$BACKEND"
APP_ENV=development \
DATABASE_URL="$DB_URL" \
PYTHONPATH="$BACKEND" \
LOCAL_STORAGE_DIR="./data/media" \
STORAGE_BASE_URL="http://localhost:8000/media" \
CORS_ORIGINS='["http://localhost:5173","http://localhost:3000","http://localhost:4173"]' \
  "$VENV/bin/uvicorn" app.main:app \
    --host 0.0.0.0 --port 8000 --reload --log-level info \
  2>&1 | sed 's/^/\x1b[36m[API]\x1b[0m /' &
cd "$ROOT"

# Wait for backend health check
echo -e "${YELLOW}  Waiting for backend…${NC}"
for i in {1..40}; do
  curl -sf http://localhost:8000/health >/dev/null 2>&1 && \
    echo -e "${GREEN}  ✓ Backend healthy${NC}" && break
  [[ $i -eq 40 ]] && echo -e "${RED}  ✗ Backend failed to start — check DB/Redis${NC}" && exit 1
  sleep 1
done

# Start frontend Vite dev server
VITE_BIN="$FRONTEND_DEV/node_modules/.bin/vite"
if [[ -f "$VITE_BIN" ]]; then
  echo -e "${BLUE}▶ Starting Frontend on :5173…${NC}"
  cd "$FRONTEND_DEV"
  "$VITE_BIN" 2>&1 | sed 's/^/\x1b[35m[UI]\x1b[0m /' &
  cd "$ROOT"
  sleep 3
  echo -e "${GREEN}  ✓ Frontend at http://localhost:5173${NC}"
else
  echo -e "${RED}  ✗ Vite not found — run: cd .tmp-nm && npm install${NC}"
  exit 1
fi

echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  ✅  PadelEngine is running                      ║${NC}"
echo -e "${GREEN}║  App:      http://localhost:5173                  ║${NC}"
echo -e "${GREEN}║  API Docs: http://localhost:8000/docs             ║${NC}"
echo -e "${GREEN}║  Health:   http://localhost:8000/health           ║${NC}"
echo -e "${YELLOW}║  Ctrl+C to stop all services                     ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════╝${NC}"
echo ""
wait
