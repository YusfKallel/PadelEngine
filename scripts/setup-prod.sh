#!/bin/bash
# PadelEngine - Production Setup Script
set -e

echo "╔══════════════════════════════════════════════════════════╗"
echo "║     PadelEngine - Production Environment Setup           ║"
echo "╚══════════════════════════════════════════════════════════╝"

cd "$(dirname "$0")"

# Colors
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
RED='\033[0;31m'
NC='\033[0m'

# Check Docker
if ! command -v docker &> /dev/null; then
    echo -e "${RED}✗ Docker is not installed${NC}"
    echo "Please install Docker Desktop: https://www.docker.com/products/docker-desktop"
    exit 1
fi
echo -e "${GREEN}✓ Docker installed${NC}"

# Check Docker Compose
if ! command -v docker-compose &> /dev/null; then
    echo -e "${RED}✗ Docker Compose is not installed${NC}"
    exit 1
fi
echo -e "${GREEN}✓ Docker Compose installed${NC}"

# Copy environment file
if [ ! -f .env ]; then
    echo -e "${BLUE}→ Creating .env file...${NC}"
    cp .env.example .env
    
    # Generate secure secrets
    echo -e "${YELLOW}→ Generating secure secrets...${NC}"
    sed -i.bak "s/local-dev-secret-change-in-production-abc123xyz789/$(openssl rand -hex 32)/g" .env
    sed -i.bak "s/local-jwt-secret-change-in-production-abc123xyz789/$(openssl rand -hex 32)/g" .env
    rm .env.bak 2>/dev/null || true
    
    echo -e "${GREEN}✓ Environment file created${NC}"
else
    echo -e "${GREEN}✓ Environment file exists${NC}"
fi

# Download CV models
echo -e "${BLUE}→ Downloading CV models...${NC}"
if [ -f backend/scripts/download_models.py ]; then
    cd backend && .venv/bin/python scripts/download_models.py && cd ..
    echo -e "${GREEN}✓ CV models downloaded${NC}"
else
    echo -e "${YELLOW}⚠ Model download script not found${NC}"
fi

# Start Docker services
echo -e "${BLUE}→ Starting Docker services...${NC}"
docker-compose -f docker-compose.prod.yml up -d

# Wait for services
echo -e "${YELLOW}→ Waiting for services to be healthy...${NC}"
sleep 15

# Check service health
echo -e "${BLUE}→ Checking service health...${NC}"
docker-compose -f docker-compose.prod.yml ps

# Generate Prisma client
echo -e "${BLUE}→ Generating Prisma client...${NC}"
cd backend
../.venv/bin/python -m prisma generate
echo -e "${GREEN}✓ Prisma client generated${NC}"

# Run database migrations
echo -e "${BLUE}→ Running database migrations...${NC}"
DATABASE_URL="postgresql://padelengine:padelengine_prod_secret_2024@localhost:5432/padelengine" \
  ../.venv/bin/python -m prisma migrate deploy
echo -e "${GREEN}✓ Database migrations completed${NC}"

# Seed demo data
echo -e "${BLUE}→ Seeding demo data...${NC}"
cat > /tmp/seed_demo.py << 'EOF'
import asyncio
import sys
sys.path.insert(0, '.')

from prisma_client import Prisma
from app.core.security import hash_password

async def seed():
    db = Prisma()
    await db.connect()
    
    # Check if user exists
    existing = await db.user.find_first(where={"email": "demo@padelengine.com"})
    if existing:
        print("Demo user already exists")
        await db.disconnect()
        return
    
    # Create demo user
    user = await db.user.create(
        data={
            "email": "demo@padelengine.com",
            "name": "Demo User",
            "passwordHash": hash_password("demo123"),
        }
    )
    print(f"Created user: {user.email}")
    
    # Create demo club
    club = await db.club.create(
        data={
            "name": "Demo Padel Club",
            "slug": "demo-padel-club",
            "description": "Production demo club",
            "location": "Madrid, Spain",
            "country": "ES",
            "timezone": "Europe/Madrid",
            "ownerId": user.id,
        }
    )
    print(f"Created club: {club.name}")
    
    # Create membership
    await db.clubmember.create(
        data={
            "clubId": club.id,
            "userId": user.id,
            "role": "ADMIN",
        }
    )
    
    # Create demo players
    players = [
        {"name": "Carlos Martinez", "email": "carlos@demo.com", "skillLevel": 7.5},
        {"name": "Ana Garcia", "email": "ana@demo.com", "skillLevel": 6.0},
        {"name": "Juan Lopez", "email": "juan@demo.com", "skillLevel": 8.0},
        {"name": "Maria Rodriguez", "email": "maria@demo.com", "skillLevel": 5.5},
    ]
    
    for p in players:
        await db.member.create(
            data={
                "clubId": club.id,
                "name": p["name"],
                "email": p["email"],
                "skillLevel": p["skillLevel"],
                "handedness": "right",
            }
        )
        print(f"Created player: {p['name']}")
    
    await db.disconnect()
    print("\n✓ Demo data seeded successfully!")

if __name__ == '__main__':
    asyncio.run(seed())
EOF

.venv/bin/python /tmp/seed_demo.py
rm /tmp/seed_demo.py
cd ..

echo -e "${GREEN}✓ Demo data seeded${NC}"

# Show access information
echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║  ✓ PadelEngine Production Setup Complete!               ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Services Running:                                       ║${NC}"
echo -e "${GREEN}║                                                          ║${NC}"
echo -e "${GREEN}║  Frontend:     http://localhost:5173                    ║${NC}"
echo -e "${GREEN}║  API:          http://localhost:8000                    ║${NC}"
echo -e "${GREEN}║  API Docs:     http://localhost:8000/docs               ║${NC}"
echo -e "${GREEN}║  Grafana:      http://localhost:3000                    ║${NC}"
echo -e "${GREEN}║  Prometheus:   http://localhost:9090                    ║${NC}"
echo -e "${GREEN}║  MinIO:        http://localhost:9001                    ║${NC}"
echo -e "${GREEN}║  RabbitMQ:     http://localhost:15672                   ║${NC}"
echo -e "${GREEN}║  Flower:       http://localhost:5555                    ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${GREEN}║  Login Credentials:                                      ║${NC}"
echo -e "${GREEN}║  Email: demo@padelengine.com                            ║${NC}"
echo -e "${GREEN}║  Password: demo123                                      ║${NC}"
echo -e "${GREEN}╠══════════════════════════════════════════════════════════╣${NC}"
echo -e "${YELLOW}║  To view logs: docker-compose -f docker-compose.prod.yml logs -f${NC}"
echo -e "${YELLOW}║  To stop: docker-compose -f docker-compose.prod.yml down${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════════════════╝${NC}"
echo ""
