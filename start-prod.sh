#!/bin/bash
# PadelEngine - Quick Start (Current Setup - No New Installs)
set -e

cd "$(dirname "$0")"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${GREEN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║       PadelEngine - Quick Start                          ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════════════╝${NC}"

# Kill old processes
pkill -f "uvicorn.*8000" 2>/dev/null || true
pkill -f "vite.*5173" 2>/dev/null || true
sleep 1

# Start backend
echo -e "${BLUE}→ Starting Backend API...${NC}"
cd backend
DATABASE_URL="file:./data/padelengine.db" \
  .venv/bin/uvicorn app.main:app \
  --host 0.0.0.0 \
  --port 8000 \
  --reload \
  --log-level info \
  2>&1 | sed 's/^/[BACKEND] /' &
BACKEND_PID=$!
cd ..

# Wait for backend
echo -e "${YELLOW}  Waiting for backend...${NC}"
for i in {1..15}; do
    if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
        echo -e "${GREEN}  ✓ Backend ready${NC}"
        break
    fi
    sleep 1
done

# Start frontend
echo -e "${BLUE}→ Starting Frontend...${NC}"
cd .tmp-nm
npm run dev 2>&1 | sed 's/^/[FRONTEND] /' &
FRONTEND_PID=$!
cd ..

sleep 3

# Verify
if curl -sf http://localhost:5173 > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Frontend ready${NC}"
else
    echo -e "${YELLOW}  ⚠ Frontend may still be starting...${NC}"
fi

echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  ✓ PadelEngine is running!                              ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Frontend:  http://localhost:5173                       ║${NC}"
echo -e "${GREEN}║  API:       http://localhost:8000                       ║${NC}"
echo -e "${GREEN}║  API Docs:  http://localhost:8000/docs                  ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Login: demo@padelengine.com / demo123                  ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${YELLOW}║  Press Ctrl+C to stop                                   ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════════════╝${NC}"
echo ""

# Save PIDs
echo "$BACKEND_PID" > /tmp/padelengine_backend.pid
echo "$FRONTEND_PID" > /tmp/padelengine_frontend.pid

# Wait
wait $BACKEND_PID $FRONTEND_PID 2>/dev/null
