# ─── PadelEngine — Production Dockerfile ─────────────────────────────────────
# Multi-stage build: builder stage installs deps, final stage is slim
# Usage: docker build -t padelengine . && docker run -p 8001:8001 padelengine

# ──────────────────────────────────────────────────────────────────────────────
# Stage 1: Frontend builder
# ──────────────────────────────────────────────────────────────────────────────
FROM node:20-slim AS frontend-builder

WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci --cache /tmp/npm-cache
COPY frontend/ .
RUN npm run build


# ──────────────────────────────────────────────────────────────────────────────
# Stage 2: Backend
# ──────────────────────────────────────────────────────────────────────────────
FROM python:3.11-slim AS backend

# OS-level deps for OpenCV and numpy
RUN apt-get update && apt-get install -y --no-install-recommends \
    libglib2.0-0 libsm6 libxext6 libxrender-dev libgl1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# ── Python dependencies ───────────────────────────────────────────────────────
COPY backend/requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

# ── Application code ──────────────────────────────────────────────────────────
COPY backend/ .

# ── Frontend static build ─────────────────────────────────────────────────────
# Serve frontend from uvicorn as static files at /
COPY --from=frontend-builder /build/frontend/dist ./static/frontend

# ── Data directories ──────────────────────────────────────────────────────────
RUN mkdir -p /app/data/media /app/data/photos

# ── Non-root user for security ────────────────────────────────────────────────
RUN useradd -m padelengine && chown -R padelengine:padelengine /app
USER padelengine

EXPOSE 8001

HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
  CMD curl -f http://localhost:8001/health || exit 1

CMD ["python3", "-m", "uvicorn", "app.main:app", \
     "--host", "0.0.0.0", "--port", "8001", \
     "--workers", "2", "--log-level", "info"]
