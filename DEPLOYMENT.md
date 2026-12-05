# PadelEngine Production Deployment Guide

## 🚀 Quick Start (Production)

### Prerequisites

1. **Docker & Docker Compose** (v2.0+)
2. **NVIDIA Container Toolkit** (optional, for GPU acceleration)
3. **Domain name** with DNS configured

### 1. Initial Setup

```bash
# Clone repository
git clone <repository-url>
cd PadelEngine

# Copy environment file
cp .env.example .env

# Generate secure secrets
make generate-secret  # Run 3 times for different secrets
```

### 2. Configure Environment

Edit `.env` and update:

```bash
# Required - Generate secure keys
APP_SECRET_KEY=<32+ chars>
JWT_SECRET_KEY=<64+ chars>
POSTGRES_PASSWORD=<secure password>
REDIS_PASSWORD=<secure password>

# Optional - For production domain
CORS_ORIGINS=https://yourdomain.com
STORAGE_BASE_URL=https://yourdomain.com/media

# Optional - Sentry for error tracking
SENTRY_DSN=https://xxx@xxx.ingest.sentry.io/xxx
```

### 3. Download CV Models

```bash
make download-models
```

### 4. Start All Services

```bash
# Build all images
docker compose build

# Start services
docker compose up -d

# Check status
docker compose ps
```

### 5. Run Database Migrations

```bash
make db-generate
make db-migrate
```

### 6. Verify Deployment

```bash
# Health check
curl http://localhost:8000/health

# API documentation
open http://localhost:8000/docs

# Flower (Celery monitoring)
open http://localhost:5555

# Grafana (Metrics dashboards)
open http://localhost:3000
# Default: admin / grafana_secret

# RabbitMQ Management
open http://localhost:15672
# Default: guest / guest
```

---

## 📋 Services Overview

| Service | Port | Description |
|---------|------|-------------|
| **API** | 8000 | FastAPI backend |
| **PostgreSQL** | 5432 | Primary database |
| **Redis** | 6379 | Cache & pub/sub |
| **RabbitMQ** | 5672 | Message broker |
| **MinIO** | 9000 | Object storage |
| **Flower** | 5555 | Celery monitoring |
| **Grafana** | 3000 | Metrics dashboards |
| **Prometheus** | 9090 | Metrics collection |
| **Nginx** | 80/443 | Reverse proxy |

---

## 🔧 Common Operations

### View Logs

```bash
# All services
docker compose logs -f

# Specific service
docker compose logs -f api
docker compose logs -f worker-cv
```

### Restart Services

```bash
# All services
docker compose restart

# Specific service
docker compose restart api
```

### Scale Workers

```bash
# Scale CV workers
docker compose up -d --scale worker-cv=3

# Scale IO workers
docker compose up -d --scale worker-io=5
```

### Database Operations

```bash
# Access PostgreSQL shell
make db-shell

# Backup database
docker compose exec postgres pg_dump -U padelengine padelengine > backup.sql

# Restore database
docker compose exec -T postgres psql -U padelengine padelengine < backup.sql
```

### Redis Operations

```bash
# Access Redis CLI
make redis-shell

# Clear cache
docker compose exec redis redis-cli -a $REDIS_PASSWORD FLUSHALL
```

---

## 🔐 Security Checklist

- [ ] Change all default passwords in `.env`
- [ ] Enable HTTPS (configure SSL in nginx)
- [ ] Set `APP_DEBUG=false`
- [ ] Configure firewall rules
- [ ] Enable automatic security updates
- [ ] Set up regular backups
- [ ] Configure log rotation
- [ ] Review CORS origins
- [ ] Enable rate limiting (default: 10 req/s)

---

## 📊 Monitoring

### Celery Task Monitoring

Access Flower at `http://localhost:5555`:
- View task queue status
- Monitor task success/failure rates
- Inspect task arguments and results

### System Metrics

Access Grafana at `http://localhost:3000`:
- API response times
- Database connection pool
- Redis memory usage
- RabbitMQ queue depths
- CV pipeline progress

### Key Metrics to Watch

| Metric | Warning | Critical |
|--------|---------|----------|
| API Latency (p95) | >500ms | >1s |
| Error Rate | >1% | >5% |
| Redis Memory | >80% | >95% |
| DB Connections | >80% | >95% |
| CV Queue Depth | >10 | >50 |

---

## 🎯 GPU Configuration

For GPU-accelerated CV processing:

1. **Install NVIDIA Container Toolkit**:
   ```bash
   distribution=$(. /etc/os-release;echo $ID$VERSION_ID)
   curl -s -L https://nvidia.github.io/libnvidia-container/gpgkey | sudo apt-key add -
   curl -s -L https://nvidia.github.io/libnvidia-container/$distribution/libnvidia-container.list | \
     sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list
   sudo apt-get update && sudo apt-get install -y nvidia-container-toolkit
   sudo systemctl restart docker
   ```

2. **Update `.env`**:
   ```bash
   USE_GPU=true
   CUDA_DEVICE_ID=0
   ```

3. **Uncomment GPU config** in `docker-compose.yml`:
   ```yaml
   deploy:
     resources:
       reservations:
         devices:
           - driver: nvidia
             count: 1
             capabilities: [gpu]
   ```

---

## 🔄 CI/CD Integration

### GitHub Actions Example

```yaml
name: Deploy

on:
  push:
    branches: [main]

jobs:
  deploy:
    runs-on: self-hosted
    steps:
      - uses: actions/checkout@v3
      
      - name: Build and deploy
        run: |
          docker compose pull
          docker compose up -d --build
          docker compose exec -T backend python -m prisma migrate deploy
```

---

## 🛠️ Troubleshooting

### API Not Starting

```bash
# Check logs
docker compose logs api

# Verify database connection
docker compose exec api python -c "from app.core.database import db_client; import asyncio; asyncio.run(db_client.connect())"
```

### Celery Tasks Not Processing

```bash
# Check RabbitMQ
docker compose logs rabbitmq

# Check worker status
docker compose logs worker-cv

# Restart workers
docker compose restart worker-cv worker-io
```

### High Memory Usage

```bash
# Check container stats
docker stats

# Restart memory-heavy containers
docker compose restart worker-cv
```

### Database Migration Errors

```bash
# Reset migrations (development only!)
docker compose down -v
docker compose up -d postgres
make db-generate
make db-migrate
```

---

## 📈 Performance Tuning

### API Workers

Edit `backend/Dockerfile`:
```dockerfile
CMD ["uvicorn", "app.main:app", "--workers", "4", ...]
```

### Celery Concurrency

Edit `docker-compose.yml`:
```yaml
worker-cv:
  command: celery -A app.workers.celery_app:celery_app worker \
    --concurrency=4  # Increase for CPU-bound tasks

worker-io:
  command: celery -A app.workers.celery_app:celery_app worker \
    --concurrency=8  # Increase for IO-bound tasks
```

### Database Connection Pool

Edit `.env`:
```bash
# Increase pool size for high traffic
DATABASE_URL=postgresql://...?pool_size=20&max_overflow=40
```

---

## 📝 License

MIT License - PadelEngine Team
