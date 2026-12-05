#!/bin/bash
# ─── PadelEngine — One-click setup script ──────────────────────────────────────
# Run this once to install all dependencies.
# Usage: chmod +x setup.sh && ./setup.sh

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m' # No Color

echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║       PadelEngine — Setup                     ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"
echo ""

# ─── Python check ──────────────────────────────────────────────────────────────
PYTHON=$(command -v python3 || command -v python)
if [ -z "$PYTHON" ]; then
  echo -e "${RED}✗ Python 3 not found. Install from https://python.org${NC}"
  exit 1
fi
echo -e "${GREEN}✓ Python: $($PYTHON --version)${NC}"

# ─── Node check ────────────────────────────────────────────────────────────────
NODE=$(command -v node)
if [ -z "$NODE" ]; then
  echo -e "${RED}✗ Node.js not found. Install from https://nodejs.org${NC}"
  exit 1
fi
echo -e "${GREEN}✓ Node.js: $($NODE --version)${NC}"
echo -e "${GREEN}✓ npm: $(npm --version)${NC}"

# ─── Fix npm permissions (common issue after root/sudo npm usage) ──────────────
echo ""
echo -e "${YELLOW}▶ Fixing npm permissions...${NC}"
if [ -d "$HOME/.npm" ]; then
  sudo chown -R "$(id -u):$(id -g)" "$HOME/.npm" 2>/dev/null || true
fi
if [ -d "frontend/node_modules" ]; then
  sudo chown -R "$(id -u):$(id -g)" frontend/node_modules 2>/dev/null || true
fi
echo -e "${GREEN}✓ npm permissions fixed${NC}"

# ─── Copy .env if missing ──────────────────────────────────────────────────────
if [ ! -f ".env" ]; then
  if [ -f ".env.example" ]; then
    cp .env.example .env
    echo -e "${YELLOW}⚠  .env created from .env.example — review settings${NC}"
  fi
else
  echo -e "${GREEN}✓ .env already exists${NC}"
fi

# ─── Backend Python dependencies ──────────────────────────────────────────────
echo ""
echo -e "${YELLOW}▶ Installing backend Python dependencies...${NC}"
cd backend
$PYTHON -m pip install --upgrade pip --quiet
$PYTHON -m pip install -r requirements.txt --quiet
echo -e "${GREEN}✓ Backend dependencies installed${NC}"
cd ..

# ─── Frontend JS dependencies ──────────────────────────────────────────────────
echo ""
echo -e "${YELLOW}▶ Installing frontend dependencies...${NC}"
cd frontend
# Remove broken node_modules from previous root-owned installs
if [ -d "node_modules" ]; then
  rm -rf node_modules
fi
npm install --cache "$HOME/tmp/npm-setup-cache"
if [ ! -f "node_modules/.bin/vite" ]; then
  echo -e "${RED}✗ Frontend install failed — vite binary not found${NC}"
  echo -e "${YELLOW}  Try: cd frontend && npm install${NC}"
else
  echo -e "${GREEN}✓ Frontend dependencies installed${NC}"
fi
cd ..

# ─── Create data directories ──────────────────────────────────────────────────
mkdir -p backend/data/{media,photos}
echo -e "${GREEN}✓ Data directories created${NC}"

echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  Setup complete! Run ./start.sh to launch    ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"
