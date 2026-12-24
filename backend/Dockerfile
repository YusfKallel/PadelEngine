FROM python:3.11-slim AS base

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libgl1 \
    libglib2.0-0 \
    libsm6 \
    libxext6 \
    libxrender-dev \
    libgomp1 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# ─── Dependencies ──────────────────────────────────────────────────────────────
FROM base AS deps
COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

# ─── Production image ──────────────────────────────────────────────────────────
FROM deps AS production
COPY . .
RUN python -m prisma generate

# Create directories
RUN mkdir -p /app/data/storage /app/data/models

EXPOSE 8000

# One worker: a running analysis lives in this process, and every extra worker
# would load its own copy of the AI models
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
    "--workers", "1", "--loop", "uvloop", "--http", "httptools"]

# ─── Development image ─────────────────────────────────────────────────────────
FROM deps AS development
COPY . .
RUN python -m prisma generate
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
