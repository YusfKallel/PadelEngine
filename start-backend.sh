#!/bin/bash
# Start PadelEngine Backend

cd /Users/oguntayo/Documents/PadelEngine/backend

# Activate virtual environment
source venv/bin/activate

# Set environment variables
export APP_ENV=development
export APP_DEBUG=true
export LOCAL_STORAGE_DIR="./data/media"
export STORAGE_BASE_URL="http://localhost:8000/media"
export DATABASE_URL="postgresql://padelengine:padelengine_secret@localhost:5432/padelengine"
export REDIS_URL="redis://:padelengine_secret@localhost:6379/0"
export CELERY_BROKER_URL="amqp://guest:guest@localhost:5672//"

# Start uvicorn
exec python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
