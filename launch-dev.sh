#!/bin/bash
# ─── PadelEngine — Combined Dev Launcher ─────────────────────────────────────
# Starts backend + frontend in the same shell with clean shutdown.
#
# Fixes vs the old RUN_DEV.sh:
#   1. No `set -e` — a non-fatal warning no longer HUPs the backend child.
#   2. Points at `frontend/` (real source) instead of the stale `.tmp-nm/`.
#   3. Frontend-missing is a warning, not `exit 1` — the backend keeps running
#      so you can at least poke the API while fixing npm.
#   4. Logs are tee'd to `logs/{backend,frontend}.log` for post-mortem.
#   5. Trap kills both child PIDs explicitly (no reliance on pkill patterns).
#
# Usage:     bash launch-dev.sh [--migrate]
# Stop:      Ctrl+C  (trap reaps both children)
# Logs:      tail -f logs/backend.log   (or logs/frontend.log)
# ─────────────────────────────────────────────────────────────────────────────

cd "$(dirname "$0")"
ROOT="$(pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
VENV="$BACKEND/venv"
LOGDIR="$ROOT/logs"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; RED='\033[0;31m'; CYAN='\033[0;36m'; MAGENTA='\033[0;35m'; NC='\033[0m'

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  echo -e "\n${YELLOW}Stopping services…${NC}"
  # Kill by stored PID first (most reliable)
  [[ -n "$BACKEND_PID"  ]] && kill -TERM "$BACKEND_PID"  2>/dev/null || true
  [[ -n "$FRONTEND_PID" ]] && kill -TERM "$FRONTEND_PID" 2>/dev/null || true
  sleep 1
  # Belt-and-braces pattern kill for any stragglers
  pkill -f "uvicorn.*app.main:app.*8000" 2>/dev/null || true
  pkill -f "vite.*5173"                   2>/dev/null || true
  echo -e "${GREEN}✓ Stopped${NC}"
  exit 0
}
trap cleanup SIGINT SIGTERM EXIT

# ── optional: apply DB migrations ──────────────────────────────────────────
for arg in "$@"; do
  if [[ "$arg" == "--migrate" ]]; then
    echo -e "${BLUE}▶ Applying DB schema…${NC}"
    if [[ -x "$VENV/bin/prisma" ]]; then
      (cd "$BACKEND" && "$VENV/bin/prisma" db push --schema prisma/schema.prisma) \
        && echo -e "${GREEN}  ✓ Schema applied${NC}" \
        || echo -e "${RED}  ✗ Migration failed${NC}"
    else
      echo -e "${RED}  ✗ prisma CLI not found in venv${NC}"
    fi
  fi
done

# ── sanity checks ──────────────────────────────────────────────────────────
if [[ ! -x "$VENV/bin/uvicorn" ]]; then
  echo -e "${RED}✗ Backend venv missing — expected $VENV/bin/uvicorn${NC}"
  echo -e "  Setup: cd backend && python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt"
  exit 1
fi

mkdir -p "$LOGDIR"
mkdir -p "$BACKEND/data/media/uploads" "$BACKEND/data/media/frames" \
         "$BACKEND/data/media/matches" "$BACKEND/data/media/profile-images"

# ── free ports ────────────────────────────────────────────────────────────
for PORT in 8000 5173; do
  if lsof -ti:$PORT >/dev/null 2>&1; then
    echo -e "${YELLOW}⚠ Port $PORT in use — killing previous process…${NC}"
    lsof -ti:$PORT | xargs kill -9 2>/dev/null || true
  fi
done
sleep 1

# ── backend ───────────────────────────────────────────────────────────────
echo -e "${BLUE}▶ Starting backend on :8000…${NC}"
(
  cd "$BACKEND"
  PYTHONPATH="$BACKEND" \
    "$VENV/bin/uvicorn" app.main:app \
      --host 0.0.0.0 --port 8000 --reload --log-level info \
    2>&1 | tee "$LOGDIR/backend.log" | sed "s/^/$(printf '\033[36m[API]\033[0m ')/"
) &
BACKEND_PID=$!

# ── wait for backend health ───────────────────────────────────────────────
echo -e "${YELLOW}  Waiting for /health…${NC}"
for i in {1..30}; do
  if curl -sf http://localhost:8000/health >/dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Backend ready (pid=$BACKEND_PID)${NC}"
    break
  fi
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo -e "${RED}  ✗ Backend died before becoming ready — see logs/backend.log${NC}"
    exit 1
  fi
  [[ $i -eq 30 ]] && {
    echo -e "${RED}  ✗ Backend health check timed out after 30s${NC}"
    echo -e "${YELLOW}    Backend is still running; inspect logs/backend.log for the stuck phase.${NC}"
  }
  sleep 1
done

# ── frontend ──────────────────────────────────────────────────────────────
VITE="$FRONTEND/node_modules/.bin/vite"
if [[ -x "$VITE" ]]; then
  echo -e "${BLUE}▶ Starting frontend on :5173…${NC}"
  (
    cd "$FRONTEND"
    "$VITE" --host 2>&1 | tee "$LOGDIR/frontend.log" | sed "s/^/$(printf '\033[35m[UI]\033[0m ')/"
  ) &
  FRONTEND_PID=$!
  sleep 2
  echo -e "${GREEN}  ✓ Frontend starting (pid=$FRONTEND_PID)${NC}"
else
  echo -e "${YELLOW}⚠ vite not found at $VITE${NC}"
  echo -e "${YELLOW}  Run:  cd frontend && npm install${NC}"
  echo -e "${YELLOW}  Backend keeps running so you can still hit the API.${NC}"
fi

echo ""
echo -e "${GREEN}╔═══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  PadelEngine dev servers running              ║${NC}"
echo -e "${GREEN}║                                               ║${NC}"
echo -e "${GREEN}║  App:      http://localhost:5173              ║${NC}"
echo -e "${GREEN}║  API:      http://localhost:8000              ║${NC}"
echo -e "${GREEN}║  API docs: http://localhost:8000/docs         ║${NC}"
echo -e "${GREEN}║                                               ║${NC}"
echo -e "${GREEN}║  Logs:     logs/backend.log                   ║${NC}"
echo -e "${GREEN}║            logs/frontend.log                  ║${NC}"
echo -e "${YELLOW}║  Stop:     Ctrl+C                             ║${NC}"
echo -e "${GREEN}╚═══════════════════════════════════════════════╝${NC}"
echo ""

# Block until either child exits (or Ctrl+C). If backend crashes we report it
# and keep the frontend running so you can still see the last state.
while true; do
  if [[ -n "$BACKEND_PID" ]] && ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo -e "${RED}✗ Backend process exited — see logs/backend.log for the phase${NC}"
    BACKEND_PID=""
  fi
  if [[ -n "$FRONTEND_PID" ]] && ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
    echo -e "${RED}✗ Frontend process exited — see logs/frontend.log${NC}"
    FRONTEND_PID=""
  fi
  # Both gone = nothing left to babysit
  [[ -z "$BACKEND_PID" && -z "$FRONTEND_PID" ]] && break
  sleep 2
done
