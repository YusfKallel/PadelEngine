#!/bin/bash
# ─── PadelEngine — Backend-only launcher ─────────────────────────────────────
# Standalone uvicorn start. Env vars come from backend/.env (auto-loaded by
# pydantic-settings). Tees log to logs/backend.log for post-mortem debugging.
#
# Usage:   bash launch-backend.sh
# Stop:    Ctrl+C  (cleanup trap kills the uvicorn process tree)
# Logs:    tail -f logs/backend.log
# ─────────────────────────────────────────────────────────────────────────────

cd "$(dirname "$0")"
ROOT="$(pwd)"
BACKEND="$ROOT/backend"
VENV="$BACKEND/venv"
LOGDIR="$ROOT/logs"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; RED='\033[0;31m'; NC='\033[0m'

# ── sanity checks ──────────────────────────────────────────────────────────
if [[ ! -x "$VENV/bin/uvicorn" ]]; then
  echo -e "${RED}✗ uvicorn not found at $VENV/bin/uvicorn${NC}"
  echo -e "  Set up the venv first:"
  echo -e "    cd backend && python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt"
  exit 1
fi
if [[ ! -f "$BACKEND/.env" ]]; then
  echo -e "${YELLOW}⚠ $BACKEND/.env not found — backend will use default settings${NC}"
fi

mkdir -p "$LOGDIR"
mkdir -p "$BACKEND/data/media/uploads" "$BACKEND/data/media/frames" \
         "$BACKEND/data/media/matches" "$BACKEND/data/media/profile-images"

# ── stop any stale uvicorn on :8000 ────────────────────────────────────────
if lsof -ti:8000 >/dev/null 2>&1; then
  echo -e "${YELLOW}⚠ Port 8000 in use — killing old uvicorn…${NC}"
  lsof -ti:8000 | xargs kill -9 2>/dev/null || true
  sleep 1
fi

# ── run uvicorn in foreground so Ctrl+C kills it cleanly ──────────────────
echo -e "${BLUE}▶ Starting backend on http://localhost:8000${NC}"
echo -e "${BLUE}  Logging to $LOGDIR/backend.log${NC}"
echo -e "${BLUE}  API docs at http://localhost:8000/docs${NC}"
echo ""

cd "$BACKEND"
export PYTHONPATH="$BACKEND"

# Run uvicorn, tee output to both stdout and log file. Ctrl+C reaches uvicorn
# because it's the foreground process of the pipeline.
"$VENV/bin/uvicorn" app.main:app \
    --host 0.0.0.0 \
    --port 8000 \
    --reload \
    --log-level info \
  2>&1 | tee "$LOGDIR/backend.log"
