#!/bin/bash
# PadelEngine - Local Production Setup (No Docker Required)
set -e

echo "╔══════════════════════════════════════════════════════════╗"
echo "║   PadelEngine - Local Production Setup (No Docker)       ║"
echo "╚══════════════════════════════════════════════════════════╝"

cd "$(dirname "$0")"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
RED='\033[0;31m'
NC='\033[0m'

# Check Homebrew
if ! command -v brew &> /dev/null; then
    echo -e "${RED}✗ Homebrew not installed${NC}"
    echo "Install from: https://brew.sh"
    exit 1
fi
echo -e "${GREEN}✓ Homebrew installed${NC}"

# Install PostgreSQL
if ! command -v psql &> /dev/null; then
    echo -e "${BLUE}→ Installing PostgreSQL...${NC}"
    brew install postgresql@15
    brew services start postgresql@15
    echo -e "${GREEN}✓ PostgreSQL installed & started${NC}"
else
    echo -e "${GREEN}✓ PostgreSQL already installed${NC}"
fi

# Install Redis
if ! command -v redis-server &> /dev/null; then
    echo -e "${BLUE}→ Installing Redis...${NC}"
    brew install redis
    brew services start redis
    echo -e "${GREEN}✓ Redis installed & started${NC}"
else
    echo -e "${GREEN}✓ Redis already installed${NC}"
    brew services start redis
fi

# Wait for services
echo -e "${YELLOW}→ Waiting for services to start...${NC}"
sleep 3

# Test connections
echo -e "${BLUE}→ Testing database connections...${NC}"
psql --version
redis-cli ping || echo "Redis not responding yet"

# Create PostgreSQL database
echo -e "${BLUE}→ Creating PostgreSQL database...${NC}"
createdb padelengine 2>/dev/null || echo "Database already exists"
psql -d padelengine -c "SELECT version();" || echo "PostgreSQL connection test"

# Update .env for PostgreSQL
echo -e "${BLUE}→ Updating environment configuration...${NC}"
cat > .env.local << 'EOF'
# Local Production Configuration
APP_ENV=production
APP_DEBUG=true
APP_SECRET_KEY=local-prod-secret-key-change-in-real-production

DATABASE_URL=postgresql://padelengine:padelengine@localhost:5432/padelengine
REDIS_URL=redis://localhost:6379/0

JWT_SECRET_KEY=local-jwt-secret-key-change-in-production
JWT_ALGORITHM=HS256
JWT_ACCESS_TOKEN_EXPIRE_MINUTES=60

LOCAL_STORAGE_DIR=./data/media
STORAGE_BASE_URL=http://localhost:8000/media

CELERY_BROKER_URL=redis://localhost:6379/1
CELERY_RESULT_BACKEND=redis://localhost:6379/2

USE_GPU=false
ENABLE_LIVE_TRACKING=true
EOF
echo -e "${GREEN}✓ Environment configured${NC}"

# Install Python dependencies
echo -e "${BLUE}→ Installing Python dependencies...${NC}"
cd backend
if [ ! -d "venv" ]; then
    python3 -m venv venv
fi
source venv/bin/activate
pip install -q --upgrade pip
pip install -q -r requirements.txt
echo -e "${GREEN}✓ Python dependencies installed${NC}"

# Generate Prisma client for PostgreSQL
echo -e "${BLUE}→ Generating Prisma client for PostgreSQL...${NC}"
export DATABASE_URL="postgresql://padelengine:padelengine@localhost:5432/padelengine"
python -m prisma generate
echo -e "${GREEN}✓ Prisma client generated${NC}"

# Run migrations
echo -e "${BLUE}→ Running database migrations...${NC}"
python -m prisma migrate deploy 2>/dev/null || python -m prisma db push
echo -e "${GREEN}✓ Database schema created${NC}"

# Seed demo data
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

asyncio.run(seed())
PYTHON_EOF
echo -e "${GREEN}✓ Demo data seeded${NC}"

cd ..

# Start Celery worker in background
echo -e "${BLUE}→ Starting Celery worker for CV tracking...${NC}"
pkill -f "celery.*padelengine" 2>/dev/null || true
cd backend
source venv/bin/activate
celery -A app.workers.celery_app:celery_app worker --loglevel=info --queues=cv_pipeline --concurrency=2 > /tmp/celery.log 2>&1 &
CELERY_PID=$!
echo $CELERY_PID > /tmp/padelengine_celery.pid
echo -e "${GREEN}✓ Celery worker started (PID: $CELERY_PID)${NC}"
cd ..

# Create startup script
cat > start-prod.sh << 'START_EOF'
#!/bin/bash
cd "$(dirname "$0")"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${GREEN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║       PadelEngine - Local Production Mode                ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════════════╝${NC}"

# Check services
echo -e "${BLUE}→ Checking services...${NC}"
if ! redis-cli ping > /dev/null 2>&1; then
    echo -e "${YELLOW}⚠ Redis not running, starting...${NC}"
    brew services start redis
fi

if ! psql -d padelengine -c "SELECT 1;" > /dev/null 2>&1; then
    echo -e "${YELLOW}⚠ PostgreSQL not running, starting...${NC}"
    brew services start postgresql@15
fi

sleep 2

# Start backend
echo -e "${BLUE}→ Starting Backend API (Port 8000)...${NC}"
cd backend
source venv/bin/activate
export DATABASE_URL="postgresql://padelengine:padelengine@localhost:5432/padelengine"
export REDIS_URL="redis://localhost:6379/0"
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload &
BACKEND_PID=$!
cd ..

# Wait for backend
for i in {1..15}; do
    if curl -sf http://localhost:8000/health > /dev/null 2>&1; then
        echo -e "${GREEN}  ✓ Backend ready${NC}"
        break
    fi
    sleep 1
done

# Start frontend
echo -e "${BLUE}→ Starting Frontend (Port 5173)...${NC}"
cd .tmp-nm
npm run dev &
FRONTEND_PID=$!
cd ..

sleep 3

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
echo -e "${YELLOW}║  Press Ctrl+C to stop all services                      ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════════════╝${NC}"
echo ""

# Wait for processes
wait $BACKEND_PID $FRONTEND_PID 2>/dev/null
START_EOF

chmod +x start-prod.sh

echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  ✓ Setup Complete!                                      ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Services Configured:                                    ║${NC}"
echo -e "${GREEN}║  ✓ PostgreSQL (Port 5432)                               ║${NC}"
echo -e "${GREEN}║  ✓ Redis (Port 6379)                                    ║${NC}"
echo -e "${GREEN}║  ✓ Celery Worker (CV Tracking)                          ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  To start the application:                               ║${NC}"
echo -e "${GREEN}║  ./start-prod.sh                                         ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Access Points:                                          ║${NC}"
echo -e "${GREEN}║  Frontend:  http://localhost:5173                       ║${NC}"
echo -e "${GREEN}║  API:       http://localhost:8000                       ║${NC}"
echo -e "${GREEN}║  API Docs:  http://localhost:8000/docs                  ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Login Credentials:                                      ║${NC}"
echo -e "${GREEN}║  Email: demo@padelengine.com                            ║${NC}"
echo -e "${GREEN}║  Password: demo123                                      ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════════════╝${NC}"
echo ""
