#!/bin/bash
# ─── PadelEngine — Frontend-only launcher ────────────────────────────────────
# Standalone Vite dev server. Runs against `frontend/` (the real source tree,
# not the old `.tmp-nm/` copy that RUN_DEV.sh pointed at).
#
# Usage:   bash launch-frontend.sh
# Stop:    Ctrl+C
# Open:    http://localhost:5173
# ─────────────────────────────────────────────────────────────────────────────

cd "$(dirname "$0")"
ROOT="$(pwd)"
FRONTEND="$ROOT/frontend"

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; RED='\033[0;31m'; NC='\033[0m'

# ── sanity checks ──────────────────────────────────────────────────────────
if [[ ! -d "$FRONTEND" ]]; then
  echo -e "${RED}✗ $FRONTEND does not exist${NC}"
  exit 1
fi
if [[ ! -x "$FRONTEND/node_modules/.bin/vite" ]]; then
  echo -e "${YELLOW}⚠ vite not found — running npm install first…${NC}"
  (cd "$FRONTEND" && npm install) || {
    echo -e "${RED}✗ npm install failed${NC}"
    exit 1
  }
fi

# ── stop any stale vite on :5173 ───────────────────────────────────────────
if lsof -ti:5173 >/dev/null 2>&1; then
  echo -e "${YELLOW}⚠ Port 5173 in use — killing old vite…${NC}"
  lsof -ti:5173 | xargs kill -9 2>/dev/null || true
  sleep 1
fi

echo -e "${BLUE}▶ Starting frontend on http://localhost:5173${NC}"
echo ""

cd "$FRONTEND"
exec "$FRONTEND/node_modules/.bin/vite" --host
