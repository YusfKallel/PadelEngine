#!/bin/bash
# PadelEngine - Start with better error handling

set -e

cd "$(dirname "$0")"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
RED='\033[0;31m'
NC='\033[0m'

VENV_DIR="$(pwd)/backend/venv"   # Full venv: cv2, torch, ultralytics, yt-dlp
BACKEND_DIR="$(pwd)/backend"
VITE_DIR="$(pwd)/.tmp-nm"
VITE_BIN="$VITE_DIR/node_modules/.bin/vite"

# Correct DB URL matching docker-compose defaults
DB_URL="postgresql://padelengine:padelengine_secret@localhost:5432/padelengine?schema=public"

echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║   PadelEngine — Starting Services            ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"

# Cleanup function
cleanup() {
  echo -e "\n${YELLOW}Stopping services...${NC}"
  pkill -f "uvicorn.*8000" 2>/dev/null || true
  pkill -f "vite.*5173" 2>/dev/null || true
  exit 0
}
trap cleanup SIGINT SIGTERM

# Kill old processes
pkill -f "uvicorn.*8000" 2>/dev/null || true
pkill -f "vite.*5173" 2>/dev/null || true
sleep 1

# Start backend
echo -e "${BLUE}▶ Starting Backend...${NC}"
cd "$BACKEND_DIR"
PATH="$VENV_DIR/bin:$PATH" \
PYTHONPATH="$BACKEND_DIR" \
DATABASE_URL="$DB_URL" \
  "$VENV_DIR/bin/uvicorn" app.main:app \
  --host 0.0.0.0 \
  --port 8000 \
  --reload \
  --log-level info \
  2>&1 | sed 's/^/[BACKEND] /' &
BACKEND_PID=$!
cd ..

# Wait for backend
echo -e "${YELLOW}  Waiting for backend...${NC}"
for i in {1..20}; do
  if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Backend ready${NC}"
    break
  fi
  sleep 1
done

# Verify backend
if ! curl -sf http://localhost:8000/health > /dev/null 2>&1; then
  echo -e "${RED}✗ Backend failed to start!${NC}"
  echo -e "${YELLOW}Check logs above for errors${NC}"
  exit 1
fi

# Start frontend
if [ -f "$VITE_BIN" ]; then
  echo -e "${BLUE}▶ Starting Frontend...${NC}"
  cd "$VITE_DIR"
  "$VITE_BIN" 2>&1 | sed 's/^/[FRONTEND] /' &
  FRONTEND_PID=$!
  cd ..
  sleep 3
  
  if curl -sf http://localhost:5173 > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Frontend ready${NC}"
  else
    echo -e "${YELLOW}⚠ Frontend may still be starting...${NC}"
  fi
else
  echo -e "${RED}✗ Frontend not found!${NC}"
  echo "Run: cd .tmp-nm && npm install"
  exit 1
fi

echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  ✓ PadelEngine is running!                  ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Backend:   http://localhost:8000            ║${NC}"
echo -e "${GREEN}║  Frontend:  http://localhost:5173            ║${NC}"
echo -e "${GREEN}║  Test:      http://localhost:8000/media/test.html${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════╣${NC}"
echo -e "${YELLOW}║  Press Ctrl+C to stop                       ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"
echo ""
echo -e "${BLUE}ℹ️  If you see connection errors:${NC}"
echo -e "   1. Clear browser cache (Cmd+Shift+Delete)"
echo -e "   2. Hard refresh (Cmd+Shift+R)"
echo -e "   3. Or use Incognito mode (Cmd+Shift+N)"
echo ""

wait
