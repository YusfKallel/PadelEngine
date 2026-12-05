#!/bin/bash
# PadelEngine - Production Deployment Validator
# Usage: ./scripts/validate-production.sh

set -e

echo "🔍 PadelEngine - Production Deployment Validation"
echo "================================================="
echo ""

ERRORS=0
WARNINGS=0

# Color codes
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Function to check if a command exists
command_exists() {
    command -v "$1" >/dev/null 2>&1
}

# Function to check environment variable
check_env() {
    local var=$1
    local required=$2
    local value="${!var}"
    
    if [ -z "$value" ]; then
        if [ "$required" = "required" ]; then
            echo -e "${RED}❌ $var is not set${NC}"
            ((ERRORS++))
        else
            echo -e "${YELLOW}⚠️  $var is not set (optional)${NC}"
            ((WARNINGS++))
        fi
    else
        echo -e "${GREEN}✅ $var is set${NC}"
    fi
}

# Function to check .env file value
check_env_file() {
    local var=$1
    local required=$2
    local file=${3:-.env}
    
    if [ ! -f "$file" ]; then
        echo -e "${RED}❌ $file not found${NC}"
        ((ERRORS++))
        return
    fi
    
    local value=$(grep "^${var}=" "$file" | cut -d'=' -f2)
    
    if [ -z "$value" ] || [[ "$value" == "CHANGE_ME"* ]]; then
        if [ "$required" = "required" ]; then
            echo -e "${RED}❌ $var needs to be configured in $file${NC}"
            ((ERRORS++))
        else
            echo -e "${YELLOW}⚠️  $var should be configured in $file${NC}"
            ((WARNINGS++))
        fi
    else
        echo -e "${GREEN}✅ $var is configured${NC}"
    fi
}

echo "1️⃣  Checking System Requirements"
echo "--------------------------------"

# Check Docker
if command_exists docker; then
    DOCKER_VERSION=$(docker --version | cut -d' ' -f3)
    echo -e "${GREEN}✅ Docker installed (v${DOCKER_VERSION})${NC}"
else
    echo -e "${RED}❌ Docker not installed${NC}"
    echo "   Install Docker Desktop: https://www.docker.com/products/docker-desktop"
    ((ERRORS++))
fi

# Check Docker Compose
if command_exists docker-compose || docker compose version >/dev/null 2>&1; then
    COMPOSE_VERSION=$(docker compose version 2>/dev/null | cut -d' ' -f4 || docker-compose --version | cut -d' ' -f3)
    echo -e "${GREEN}✅ Docker Compose installed (v${COMPOSE_VERSION})${NC}"
else
    echo -e "${YELLOW}⚠️  Docker Compose not found (may be included in Docker Desktop)${NC}"
    ((WARNINGS++))
fi

# Check OpenSSL
if command_exists openssl; then
    echo -e "${GREEN}✅ OpenSSL installed${NC}"
else
    echo -e "${YELLOW}⚠️  OpenSSL not installed (needed for secret generation)${NC}"
    ((WARNINGS++))
fi

echo ""
echo "2️⃣  Checking Environment Configuration"
echo "--------------------------------------"

# Check .env file exists
if [ -f ".env" ]; then
    echo -e "${GREEN}✅ .env file exists${NC}"
else
    echo -e "${RED}❌ .env file not found${NC}"
    echo "   Run: cp .env.example .env"
    ((ERRORS++))
fi

# Check critical environment variables in .env
echo ""
echo "Checking critical variables in .env:"
check_env_file "APP_ENV" "required"
check_env_file "APP_DEBUG" "required"
check_env_file "APP_SECRET_KEY" "required"
check_env_file "JWT_SECRET_KEY" "required"
check_env_file "DATABASE_URL" "required"
check_env_file "REDIS_URL" "required"
check_env_file "CELERY_BROKER_URL" "required"
check_env_file "CORS_ORIGINS" "required"

# Validate APP_ENV is production
APP_ENV_VALUE=$(grep "^APP_ENV=" .env 2>/dev/null | cut -d'=' -f2)
if [ "$APP_ENV_VALUE" = "production" ]; then
    echo -e "${GREEN}✅ APP_ENV is set to 'production'${NC}"
else
    echo -e "${RED}❌ APP_ENV should be 'production' (current: ${APP_ENV_VALUE:-not set})${NC}"
    ((ERRORS++))
fi

# Validate APP_DEBUG is false
APP_DEBUG_VALUE=$(grep "^APP_DEBUG=" .env 2>/dev/null | cut -d'=' -f2)
if [ "$APP_DEBUG_VALUE" = "false" ]; then
    echo -e "${GREEN}✅ APP_DEBUG is set to 'false'${NC}"
else
    echo -e "${YELLOW}⚠️  APP_DEBUG should be 'false' in production (current: ${APP_DEBUG_VALUE:-not set})${NC}"
    ((WARNINGS++))
fi

echo ""
echo "3️⃣  Checking Docker Services Configuration"
echo "------------------------------------------"

# Check docker-compose.yml exists
if [ -f "docker-compose.yml" ] || [ -f "docker-compose.prod.yml" ]; then
    echo -e "${GREEN}✅ Docker Compose configuration exists${NC}"
else
    echo -e "${RED}❌ docker-compose.yml not found${NC}"
    ((ERRORS++))
fi

# Check nginx configuration
if [ -f "nginx/nginx.conf" ]; then
    echo -e "${GREEN}✅ Nginx configuration exists${NC}"
    
    # Check if SSL is configured
    if grep -q "listen 443 ssl" nginx/nginx.conf; then
        echo -e "${GREEN}✅ SSL/TLS is configured in nginx${NC}"
    else
        echo -e "${YELLOW}⚠️  SSL/TLS not configured in nginx (recommended for production)${NC}"
        ((WARNINGS++))
    fi
else
    echo -e "${RED}❌ nginx/nginx.conf not found${NC}"
    ((ERRORS++))
fi

echo ""
echo "4️⃣  Checking CV Models"
echo "---------------------"

# Check if models directory exists
if [ -d "backend/app/cv/models" ] || [ -d "backend/models" ]; then
    echo -e "${GREEN}✅ CV models directory exists${NC}"
else
    echo -e "${YELLOW}⚠️  CV models directory not found${NC}"
    echo "   Run: make download-models"
    ((WARNINGS++))
fi

# Check for makefile
if [ -f "Makefile" ]; then
    if grep -q "download-models" Makefile; then
        echo -e "${GREEN}✅ Model download script available${NC}"
    else
        echo -e "${YELLOW}⚠️  download-models target not found in Makefile${NC}"
        ((WARNINGS++))
    fi
else
    echo -e "${YELLOW}⚠️  Makefile not found${NC}"
    ((WARNINGS++))
fi

echo ""
echo "5️⃣  Checking Database Configuration"
echo "-----------------------------------"

# Check Prisma schema
if [ -f "backend/prisma/schema.prisma" ]; then
    echo -e "${GREEN}✅ Prisma schema exists${NC}"
    
    # Check if using PostgreSQL
    if grep -q 'provider = "postgresql"' backend/prisma/schema.prisma; then
        echo -e "${GREEN}✅ Database provider is PostgreSQL${NC}"
    else
        echo -e "${RED}❌ Database provider should be PostgreSQL for production${NC}"
        ((ERRORS++))
    fi
else
    echo -e "${RED}❌ Prisma schema not found${NC}"
    ((ERRORS++))
fi

echo ""
echo "6️⃣  Checking Monitoring Configuration"
echo "-------------------------------------"

# Check Prometheus configuration
if [ -f "monitoring/prometheus.yml" ]; then
    echo -e "${GREEN}✅ Prometheus configuration exists${NC}"
else
    echo -e "${YELLOW}⚠️  Prometheus configuration not found${NC}"
    ((WARNINGS++))
fi

# Check Grafana configuration
if [ -d "monitoring/grafana" ]; then
    echo -e "${GREEN}✅ Grafana configuration exists${NC}"
else
    echo -e "${YELLOW}⚠️  Grafana configuration not found${NC}"
    ((WARNINGS++))
fi

echo ""
echo "========================================="
echo "📊 Validation Summary"
echo "========================================="
echo -e "Errors:   ${RED}${ERRORS}${NC}"
echo -e "Warnings: ${YELLOW}${WARNINGS}${NC}"
echo ""

if [ $ERRORS -gt 0 ]; then
    echo -e "${RED}❌ Validation FAILED - Please fix the errors above${NC}"
    echo ""
    echo "Next steps:"
    echo "  1. Fix all errors marked with ❌"
    echo "  2. Review warnings marked with ⚠️"
    echo "  3. Run this script again to re-validate"
    echo ""
    exit 1
else
    echo -e "${GREEN}✅ Validation PASSED${NC}"
    echo ""
    echo "Your system is ready for production deployment!"
    echo ""
    echo "Next steps:"
    echo "  1. Generate secure secrets: ./scripts/generate-secrets.sh"
    echo "  2. Build Docker images: docker compose build"
    echo "  3. Start services: docker compose up -d"
    echo "  4. Run migrations: make db-generate && make db-migrate"
    echo "  5. Verify deployment: curl http://localhost:8000/health"
    echo ""
    exit 0
fi
