#!/bin/bash
# ─── PadelEngine — Force-stop all dev servers ────────────────────────────────
# Nukes anything bound to :8000 (backend) and :5173 (frontend). Use when
# Ctrl+C didn't clean up or when you need a fresh slate.
# ─────────────────────────────────────────────────────────────────────────────

YELLOW='\033[1;33m'; GREEN='\033[0;32m'; NC='\033[0m'

killed=0
for PORT in 8000 5173; do
  pids=$(lsof -ti:$PORT 2>/dev/null || true)
  if [[ -n "$pids" ]]; then
    echo -e "${YELLOW}Killing pid(s) on port $PORT: $pids${NC}"
    echo "$pids" | xargs kill -9 2>/dev/null || true
    killed=$((killed+1))
  fi
done

# Belt-and-braces: anything matching the app names
pkill -f "uvicorn.*app.main:app" 2>/dev/null && killed=$((killed+1))
pkill -f "vite.*5173"            2>/dev/null && killed=$((killed+1))

if [[ $killed -gt 0 ]]; then
  echo -e "${GREEN}✓ Stopped${NC}"
else
  echo -e "${GREEN}✓ Nothing was running${NC}"
fi
