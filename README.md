# PadelEngine 🎾

**Enterprise-grade, real-time AI-powered padel tennis analytics platform.**

## Architecture Overview

```
PadelEngine/
├── backend/                    # FastAPI backend + CV pipeline
│   ├── app/
│   │   ├── main.py             # App factory, lifespan, middleware
│   │   ├── core/               # Config, security, DB, Redis, exceptions
│   │   ├── api/v1/routers/     # 12 API router modules
│   │   ├── services/           # Business logic services
│   │   ├── workers/            # Celery tasks (CV + IO)
│   │   └── cv/                 # 9-stage CV pipeline
│   │       ├── stages/         # Ingestion → Highlights
│   │       ├── models/         # Model manager + hot-reload
│   │       └── utils/          # Kalman filter, homography
│   ├── prisma/                 # Schema + migrations
│   ├── Dockerfile              # API image (multi-stage)
│   └── Dockerfile.worker       # Worker image (GPU-ready)
├── nginx/                      # Reverse proxy config
├── monitoring/                 # Prometheus + Grafana
├── kubernetes/                 # K8s manifests + HPA
├── docker-compose.yml          # Full stack (12+ services)
└── Makefile                    # Dev shortcuts
```

## Tech Stack

| Layer | Technology |
|-------|-----------|
| API | FastAPI + Uvicorn (uvloop) |
| Auth | JWT (RS256) + RBAC + API keys |
| Database | PostgreSQL 15 + TimescaleDB |
| ORM | Prisma Python client |
| Cache | Redis 7 (pub/sub + caching) |
| Queue | RabbitMQ + Celery |
| Storage | MinIO (S3-compatible) |
| CV | YOLOv8, MediaPipe, InsightFace |
| Video | FFmpeg (NVENC) + yt-dlp |
| WebSocket | Native FastAPI WS + MessagePack |
| Monitoring | Prometheus + Grafana |
| Proxy | Nginx with WebSocket + rate limiting |

## Quick Start

### 1. Setup
```bash
make setup         # Copy .env.example → .env
# Edit .env and update all CHANGE_ME values
```

### 2. Start all services
```bash
make up            # Start Docker Compose (PostgreSQL, Redis, RabbitMQ, MinIO, ...)
make db-generate   # Generate Prisma client
make db-migrate    # Run database migrations
```

### 3. Access
| Service | URL |
|---------|-----|
| API Docs (Swagger) | http://localhost:8000/docs |
| API Docs (ReDoc) | http://localhost:8000/redoc |
| RabbitMQ Dashboard | http://localhost:15672 |
| MinIO Console | http://localhost:9001 |
| Grafana | http://localhost:3000 |
| Prometheus | http://localhost:9090 |
| Celery Flower | http://localhost:5555 |

## CV Pipeline Stages

| Stage | Description | Models |
|-------|-------------|--------|
| 1 | Video Ingestion | FFmpeg, yt-dlp |
| 2 | Court Detection | OpenCV Hough + Homography |
| 3 | Ball Tracking | YOLOv8 + Kalman Filter |
| 4 | Player Tracking | YOLOv8 + DeepSORT |
| 5 | Pose Estimation | MediaPipe Pose (33 kp) |
| 6 | Face Recognition | InsightFace |
| 7 | Event Recognition | Multi-modal fusion |
| 8 | Performance Analytics | NumPy/Pandas |
| 9 | Highlight Generation | FFmpeg clip extraction |

## WebSocket Channels

| Endpoint | Protocol | Rate |
|----------|----------|------|
| `/ws/matches/{id}/live-tracking` | MessagePack binary | 30fps |
| `/ws/matches/{id}/events` | JSON | Real-time |
| `/ws/matches/{id}/stats` | JSON | 5s updates |
| `/ws/matches/{id}/video-sync` | JSON | On-demand |

## Development

```bash
make dev           # Start services + API with hot-reload
make test          # Run pytest
make lint          # Run ruff + mypy
make worker-cv     # Start CV Celery worker locally
make worker-io     # Start IO Celery worker locally
make flower        # Start Celery Flower UI
```

## API Keys

Clubs can authenticate with `X-API-Key` header using the key from their Club record in addition to JWT Bearer tokens.

## GPU Support

CPU fallback is automatic. For GPU processing:
1. Install [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/install-guide.html)
2. Set `USE_GPU=true` in `.env`
3. Workers will use `CUDAExecutionProvider` automatically

## License

MIT
