#!/bin/bash
# PadelEngine - Production Secrets Generator
# Usage: ./scripts/generate-secrets.sh

set -e

echo "🔐 PadelEngine - Production Secrets Generator"
echo "=============================================="
echo ""

# Check if .env exists
if [ ! -f ".env" ]; then
    echo "❌ .env file not found!"
    echo "Please copy .env.example to .env first:"
    echo "  cp .env.example .env"
    exit 1
fi

# Generate secure secrets
echo "🔄 Generating secure secrets..."
echo ""

# APP_SECRET_KEY (32 bytes = 64 hex chars)
APP_SECRET_KEY=$(openssl rand -hex 32)
echo "✅ Generated APP_SECRET_KEY (${#APP_SECRET_KEY} chars)"

# JWT_SECRET_KEY (64 bytes = 128 hex chars)
JWT_SECRET_KEY=$(openssl rand -hex 64)
echo "✅ Generated JWT_SECRET_KEY (${#JWT_SECRET_KEY} chars)"

# POSTGRES_PASSWORD (32 chars)
POSTGRES_PASSWORD=$(openssl rand -base64 24 | tr -dc 'a-zA-Z0-9' | head -c 32)
echo "✅ Generated POSTGRES_PASSWORD (${#POSTGRES_PASSWORD} chars)"

# REDIS_PASSWORD (32 chars)
REDIS_PASSWORD=$(openssl rand -base64 24 | tr -dc 'a-zA-Z0-9' | head -c 32)
echo "✅ Generated REDIS_PASSWORD (${#REDIS_PASSWORD} chars)"

# RABBITMQ_PASSWORD (32 chars)
RABBITMQ_PASSWORD=$(openssl rand -base64 24 | tr -dc 'a-zA-Z0-9' | head -c 32)
echo "✅ Generated RABBITMQ_PASSWORD (${#RABBITMQ_PASSWORD} chars)"

# MINIO_ROOT_PASSWORD (32 chars)
MINIO_ROOT_PASSWORD=$(openssl rand -base64 24 | tr -dc 'a-zA-Z0-9' | head -c 32)
echo "✅ Generated MINIO_ROOT_PASSWORD (${#MINIO_ROOT_PASSWORD} chars)"

# FLOWER_PASSWORD (16 chars)
FLOWER_PASSWORD=$(openssl rand -base64 12 | tr -dc 'a-zA-Z0-9' | head -c 16)
echo "✅ Generated FLOWER_PASSWORD (${#FLOWER_PASSWORD} chars)"

# GRAFANA_PASSWORD (32 chars)
GRAFANA_PASSWORD=$(openssl rand -base64 24 | tr -dc 'a-zA-Z0-9' | head -c 32)
echo "✅ Generated GRAFANA_PASSWORD (${#GRAFANA_PASSWORD} chars)"

echo ""
echo "📝 Updating .env file..."

# Create backup
cp .env .env.backup.$(date +%Y%m%d_%H%M%S)
echo "✅ Created backup: .env.backup.*"

# Update secrets in .env file
# Using a temporary file for safe sed operations
TEMP_FILE=$(mktemp)
cp .env "$TEMP_FILE"

# Function to update or add env variable
update_env() {
    local key=$1
    local value=$2
    if grep -q "^${key}=" "$TEMP_FILE"; then
        sed -i.bak "s|^${key}=.*|${key}=${value}|" "$TEMP_FILE"
    else
        echo "${key}=${value}" >> "$TEMP_FILE"
    fi
}

# Update all secrets
update_env "APP_SECRET_KEY" "$APP_SECRET_KEY"
update_env "JWT_SECRET_KEY" "$JWT_SECRET_KEY"
update_env "POSTGRES_PASSWORD" "$POSTGRES_PASSWORD"
update_env "REDIS_PASSWORD" "$REDIS_PASSWORD"
update_env "RABBITMQ_PASSWORD" "$RABBITMQ_PASSWORD"
update_env "MINIO_ROOT_PASSWORD" "$MINIO_ROOT_PASSWORD"
update_env "FLOWER_PASSWORD" "$FLOWER_PASSWORD"
update_env "GRAFANA_PASSWORD" "$GRAFANA_PASSWORD"

# Move temp file to .env
mv "$TEMP_FILE" .env
rm -f "$TEMP_FILE" "$TEMP_FILE.bak" 2>/dev/null || true

echo "✅ .env file updated successfully"
echo ""
echo "⚠️  IMPORTANT: Store these secrets securely!"
echo ""
echo "Generated Secrets Summary:"
echo "========================="
echo "APP_SECRET_KEY: ${APP_SECRET_KEY:0:10}... (truncated)"
echo "JWT_SECRET_KEY: ${JWT_SECRET_KEY:0:10}... (truncated)"
echo "POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:0:10}... (truncated)"
echo "REDIS_PASSWORD: ${REDIS_PASSWORD:0:10}... (truncated)"
echo "RABBITMQ_PASSWORD: ${RABBITMQ_PASSWORD:0:10}... (truncated)"
echo "MINIO_ROOT_PASSWORD: ${MINIO_ROOT_PASSWORD:0:10}... (truncated)"
echo "FLOWER_PASSWORD: ${FLOWER_PASSWORD:0:10}... (truncated)"
echo "GRAFANA_PASSWORD: ${GRAFANA_PASSWORD:0:10}... (truncated)"
echo ""
echo "📋 Next steps:"
echo "  1. Review and update .env with your production domain"
echo "  2. Set CORS_ORIGINS to your production URL"
echo "  3. Configure SSL certificates in nginx/ssl/"
echo "  4. Run: docker compose build"
echo "  5. Run: docker compose up -d"
echo "  6. Run: make db-generate && make db-migrate"
echo ""
