#!/bin/bash
# PadelEngine - Quick Setup Script for Development
# This script installs dependencies and sets up the development environment

set -e

echo "======================================"
echo "PadelEngine - Development Setup"
echo "======================================"

# Check Python version
echo ""
echo "→ Checking Python version..."
python3 --version || { echo "Python 3.9+ required"; exit 1; }

# Create virtual environment if it doesn't exist
if [ ! -d "venv" ]; then
    echo ""
    echo "→ Creating virtual environment..."
    cd backend
    python3 -m venv venv
    cd ..
fi

# Activate virtual environment
echo ""
echo "→ Activating virtual environment..."
source backend/venv/bin/activate

# Install dependencies
echo ""
echo "→ Installing Python dependencies..."
cd backend
pip install --upgrade pip
pip install -r requirements.txt
cd ..

# Copy environment file if it doesn't exist
if [ ! -f ".env" ]; then
    echo ""
    echo "→ Creating .env file..."
    cp .env.example .env
    echo "⚠️  Please edit .env and update secrets before running"
fi

# Create necessary directories
echo ""
echo "→ Creating data directories..."
mkdir -p backend/data/storage
mkdir -p backend/data/models
mkdir -p data/storage

# Download models (optional)
echo ""
read -p "→ Download CV models now? (recommended, ~100MB) [y/N] " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    echo "→ Downloading models..."
    cd backend
    python scripts/download_models.py
    cd ..
fi

# Generate Prisma client
echo ""
echo "→ Generating Prisma client..."
cd backend
python -m prisma generate
cd ..

# Run database migrations (requires PostgreSQL running)
echo ""
echo "→ Database setup..."
echo "   To run migrations, first start PostgreSQL:"
echo "   docker compose up -d postgres"
echo "   Then run: make db-migrate"

echo ""
echo "======================================"
echo "✓ Setup complete!"
echo "======================================"
echo ""
echo "Next steps:"
echo "1. Edit .env and update all secrets"
echo "2. Start services: docker compose up -d"
echo "3. Run migrations: make db-migrate"
echo "4. Start API: make dev"
echo "5. Start workers: make worker-cv && make worker-io"
echo ""
echo "Or run everything with Docker:"
echo "  docker compose up -d"
echo ""
