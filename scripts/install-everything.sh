#!/bin/bash
# PadelEngine - COMPLETE Installation Script
# This installs EVERYTHING: Homebrew, Docker, PostgreSQL, Redis, CV models, etc.

set -e

echo "╔══════════════════════════════════════════════════════════╗"
echo "║   PadelEngine - COMPLETE Production Installation         ║"
echo "║   This will install ALL dependencies automatically       ║"
echo "╚══════════════════════════════════════════════════════════╝"
echo ""

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
RED='\033[0;31m'
NC='\033[0m'

cd "$(dirname "$0")"

# Function to check if command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Step 1: Install Homebrew
if ! command_exists brew; then
    echo -e "${BLUE}→ Installing Homebrew...${NC}"
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
    
    # Add to PATH
    echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> ~/.zprofile
    eval "$(/opt/homebrew/bin/brew shellenv)"
    
    echo -e "${GREEN}✓ Homebrew installed${NC}"
else
    echo -e "${GREEN}✓ Homebrew already installed${NC}"
fi

# Step 2: Install Docker Desktop
if ! command_exists docker; then
    echo -e "${BLUE}→ Installing Docker Desktop...${NC}"
    echo -e "${YELLOW}  Downloading Docker Desktop installer...${NC}"
    
    # Download Docker Desktop
    curl -L -o /tmp/Docker.dmg "https://desktop.docker.com/mac/main/arm64/Docker.dmg"
    
    echo -e "${YELLOW}  Installing Docker Desktop...${NC}"
    echo -e "${RED}  ⚠ IMPORTANT: Please complete the Docker Desktop installation manually:${NC}"
    echo -e "${RED}    1. Open /tmp/Docker.dmg${NC}"
    echo -e "${RED}    2. Drag Docker to Applications folder${NC}"
    echo -e "${RED}    3. Open Docker from Applications${NC}"
    echo -e "${RED}    4. Accept terms and complete setup${NC}"
    echo -e "${RED}    5. Wait for Docker to start (whale icon in menu bar)${NC}"
    echo ""
    echo -e "${YELLOW}  Press ENTER after completing Docker installation...${NC}"
    read -r
    
    # Cleanup
    rm -f /tmp/Docker.dmg
    
    echo -e "${GREEN}✓ Docker Desktop installation initiated${NC}"
else
    echo -e "${GREEN}✓ Docker already installed${NC}"
fi

# Wait for Docker to be running
echo -e "${YELLOW}→ Checking Docker status...${NC}"
for i in {1..30}; do
    if docker ps >/dev/null 2>&1; then
        echo -e "${GREEN}✓ Docker is running${NC}"
        break
    fi
    if [ $i -eq 30 ]; then
        echo -e "${RED}✗ Docker not running. Please start Docker Desktop manually.${NC}"
        exit 1
    fi
    echo -n "."
    sleep 2
done

# Step 3: Install PostgreSQL (for local development)
if ! command_exists psql; then
    echo -e "${BLUE}→ Installing PostgreSQL...${NC}"
    brew install postgresql@15
    brew services start postgresql@15
    sleep 3
    echo -e "${GREEN}✓ PostgreSQL installed & started${NC}"
else
    echo -e "${GREEN}✓ PostgreSQL already installed${NC}"
fi

# Step 4: Install Redis
if ! command_exists redis-server; then
    echo -e "${BLUE}→ Installing Redis...${NC}"
    brew install redis
    brew services start redis
    sleep 2
    echo -e "${GREEN}✓ Redis installed & started${NC}"
else
    echo -e "${GREEN}✓ Redis already installed${NC}"
    brew services start redis
fi

# Step 5: Install Python dependencies
echo -e "${BLUE}→ Setting up Python environment...${NC}"
cd backend

if [ ! -d "venv" ]; then
    python3 -m venv venv
fi

source venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

echo -e "${GREEN}✓ Python dependencies installed${NC}"

# Step 6: Download CV models
echo -e "${BLUE}→ Downloading CV models...${NC}"
if [ -f "scripts/download_models.py" ]; then
    python scripts/download_models.py
    echo -e "${GREEN}✓ CV models downloaded${NC}"
else
    echo -e "${YELLOW}⚠ Model download script not found${NC}"
fi

# Step 7: Generate Prisma client
echo -e "${BLUE}→ Generating Prisma client...${NC}"
python -m prisma generate
echo -e "${GREEN}✓ Prisma client generated${NC}"

# Step 8: Setup database (PostgreSQL if available, else SQLite)
if command_exists psql && psql --version >/dev/null 2>&1; then
    echo -e "${BLUE}→ Setting up PostgreSQL database...${NC}"
    
    # Create database
    createdb padelengine 2>/dev/null || echo "Database already exists"
    
    # Run migrations
    export DATABASE_URL="postgresql://padelengine:padelengine@localhost:5432/padelengine"
    python -m prisma migrate deploy 2>/dev/null || python -m prisma db push
    
    echo -e "${GREEN}✓ PostgreSQL database ready${NC}"
else
    echo -e "${BLUE}→ Setting up SQLite database...${NC}"
    export DATABASE_URL="file:./data/padelengine.db"
    python -m prisma migrate deploy 2>/dev/null || python -m prisma db push
    echo -e "${GREEN}✓ SQLite database ready${NC}"
fi

# Step 9: Seed demo data
echo -e "${BLUE}→ Seeding demo data...${NC}"
python << 'PYTHON_EOF'
import asyncio
import sys
sys.path.insert(0, '.')

from prisma_client import Prisma
from app.core.security import hash_password

async def seed():
    db = Prisma()
    await db.connect()
    
    # Check if demo user exists
    existing = await db.user.find_first(where={"email": "demo@padelengine.com"})
    if existing:
        print("  Demo user already exists")
    else:
        user = await db.user.create(
            data={
                "email": "demo@padelengine.com",
                "name": "Demo User",
                "passwordHash": hash_password("demo123"),
            }
        )
        print(f"  ✓ Created user: {user.email}")
        
        club = await db.club.create(
            data={
                "name": "Demo Padel Club",
                "slug": "demo-padel-club",
                "location": "Madrid, Spain",
                "country": "ES",
                "ownerId": user.id,
            }
        )
        print(f"  ✓ Created club: {club.name}")
        
        await db.clubmember.create(
            data={"clubId": club.id, "userId": user.id, "role": "ADMIN"}
        )
        
        players = [
            {"name": "Carlos Martinez", "skillLevel": 7.5},
            {"name": "Ana Garcia", "skillLevel": 6.0},
            {"name": "Juan Lopez", "skillLevel": 8.0},
            {"name": "Maria Rodriguez", "skillLevel": 5.5},
        ]
        
        for p in players:
            await db.member.create(
                data={
                    "clubId": club.id,
                    "name": p["name"],
                    "email": f"{p['name'].lower().replace(' ', '.')}@demo.com",
                    "skillLevel": p["skillLevel"],
                    "handedness": "right",
                }
            )
            print(f"  ✓ Created player: {p['name']}")
    
    await db.disconnect()
    print("\n✓ Demo data seeded successfully!")

asyncio.run(seed())
PYTHON_EOF

cd ..

# Step 10: Create .env file
echo -e "${BLUE}→ Creating environment configuration...${NC}"
if [ ! -f .env ]; then
    cat > .env << 'ENV_EOF'
# PadelEngine - Production Configuration
APP_ENV=production
APP_DEBUG=true
APP_SECRET_KEY=auto-generated-production-secret-key-2024

DATABASE_URL=postgresql://padelengine:padelengine@localhost:5432/padelengine
REDIS_URL=redis://localhost:6379/0

JWT_SECRET_KEY=auto-generated-jwt-secret-2024
JWT_ALGORITHM=HS256
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=60

LOCAL_STORAGE_DIR=./data/media
STORAGE_BASE_URL=http://localhost:8000/media

CELERY_BROKER_URL=redis://localhost:6379/1
CELERY_RESULT_BACKEND=redis://localhost:6379/2

USE_GPU=false
ENABLE_LIVE_TRACKING=true
ENABLE_FACE_RECOGNITION=false
ENABLE_POSE_ESTIMATION=true
ENV_EOF
    echo -e "${GREEN}✓ Environment file created${NC}"
else
    echo -e "${GREEN}✓ Environment file exists${NC}"
fi

# Step 11: Start all services
echo -e "${BLUE}→ Starting all services...${NC}"

# Kill old processes
pkill -f "uvicorn.*8000" 2>/dev/null || true
pkill -f "vite.*5173" 2>/dev/null || true
pkill -f "celery.*padelengine" 2>/dev/null || true
sleep 2

# Start Redis (ensure it's running)
brew services start redis 2>/dev/null || true

# Start PostgreSQL (ensure it's running)
brew services start postgresql@15 2>/dev/null || true

# Start Celery worker
echo -e "${YELLOW}  Starting Celery CV worker...${NC}"
cd backend
source venv/bin/activate
export DATABASE_URL="postgresql://padelengine:padelengine@localhost:5432/padelengine"
export REDIS_URL="redis://localhost:6379/0"
celery -A app.workers.celery_app:celery_app worker --loglevel=info --queues=cv_pipeline --concurrency=2 > /tmp/padelengine_celery.log 2>&1 &
CELERY_PID=$!
echo $CELERY_PID > /tmp/padelengine_celery.pid
echo -e "${GREEN}  ✓ Celery worker started (PID: $CELERY_PID)${NC}"
cd ..

# Start backend
echo -e "${YELLOW}  Starting Backend API...${NC}"
cd backend
source venv/bin/activate
export DATABASE_URL="postgresql://padelengine:padelengine@localhost:5432/padelengine"
export REDIS_URL="redis://localhost:6379/0"
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload > /tmp/padelengine_backend.log 2>&1 &
BACKEND_PID=$!
echo $BACKEND_PID > /tmp/padelengine_backend.pid
cd ..

# Wait for backend
echo -e "${YELLOW}  Waiting for backend to start...${NC}"
for i in {1..20}; do
    if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
        echo -e "${GREEN}  ✓ Backend ready${NC}"
        break
    fi
    sleep 1
done

# Start frontend
echo -e "${YELLOW}  Starting Frontend...${NC}"
cd .tmp-nm
npm run dev > /tmp/padelengine_frontend.log 2>&1 &
FRONTEND_PID=$!
echo $FRONTEND_PID > /tmp/padelengine_frontend.pid
cd ..

sleep 5

# Final verification
echo ""
echo -e "${BLUE}→ Verifying all services...${NC}"

SERVICES_OK=true

if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Backend API (Port 8000)${NC}"
else
    echo -e "${RED}  ✗ Backend API not responding${NC}"
    SERVICES_OK=false
fi

if curl -sf http://localhost:5173 > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Frontend (Port 5173)${NC}"
else
    echo -e "${RED}  ✗ Frontend not responding${NC}"
    SERVICES_OK=false
fi

if redis-cli ping > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Redis (Port 6379)${NC}"
else
    echo -e "${YELLOW}  ⚠ Redis not responding${NC}"
fi

if psql -d padelengine -c "SELECT 1;" > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ PostgreSQL (Port 5432)${NC}"
else
    echo -e "${YELLOW}  ⚠ PostgreSQL not responding${NC}"
fi

if docker ps > /dev/null 2>&1; then
    echo -e "${GREEN}  ✓ Docker Desktop${NC}"
else
    echo -e "${YELLOW}  ⚠ Docker not running${NC}"
fi

echo ""

if [ "$SERVICES_OK" = true ]; then
    echo -e "${GREEN}╔══════════════════════════════════════════════════════════╗${NC}"
    echo -e "${GREEN}║  ✓ INSTALLATION COMPLETE!                                ║${NC}"
    echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
    echo -e "${GREEN}║  All Services Running:                                   ║${NC}"
    echo -e "${GREEN}║                                                          ║${NC}"
    echo -e "${GREEN}║  Frontend:     http://localhost:5173                    ║${NC}"
    echo -e "${GREEN}║  API:          http://localhost:8000                    ║${NC}"
    echo -e "${GREEN}║  API Docs:     http://localhost:8000/docs               ║${NC}"
    echo -e "${GREEN}║  Redis:        localhost:6379                           ║${NC}"
    echo -e "${GREEN}║  PostgreSQL:   localhost:5432                           ║${NC}"
    echo -e "${GREEN}║  Celery Worker: PID $CELERY_PID                         ║${NC}"
    echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
    echo -e "${GREEN}║  Login Credentials:                                      ║${NC}"
    echo -e "${GREEN}║  Email: demo@padelengine.com                            ║${NC}"
    echo -e "${GREEN}║  Password: demo123                                      ║${NC}"
    echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
    echo -e "${GREEN}║  Next Steps:                                             ║${NC}"
    echo -e "${GREEN}║  1. Open http://localhost:5173                          ║${NC}"
    echo -e "${GREEN}║  2. Login with demo credentials                         ║${NC}"
    echo -e "${GREEN}║  3. Start a match to see LIVE CV tracking!              ║${NC}"
    echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
    echo -e "${YELLOW}║  To restart: ./start-prod.sh                             ║${NC}"
    echo -e "${YELLOW}║  To stop: killall -9 uvicorn node celery python          ║${NC}"
    echo -e "${GREEN}╚══════════════════════════════════════════════════════════╝${NC}"
else
    echo -e "${RED}╔══════════════════════════════════════════════════════════╗${NC}"
    echo -e "${RED}║  ⚠ Installation completed with some issues               ║${NC}"
    echo -e "${RED}╠══════════════════════════════════════════════════════════╣${NC}"
    echo -e "${RED}║  Please check the logs:                                  ║${NC}"
    echo -e "${RED}║  Backend:  /tmp/padelengine_backend.log                  ║${NC}"
    echo -e "${RED}║  Frontend: /tmp/padelengine_frontend.log                 ║${NC}"
    echo -e "${RED}║  Celery:   /tmp/padelengine_celery.log                   ║${NC}"
    echo -e "${RED}╚══════════════════════════════════════════════════════════╝${NC}"
fi

echo ""
