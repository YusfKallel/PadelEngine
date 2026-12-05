# PadelEngine - Production Deployment Plan

## Current Issues
1. ❌ No Docker containers running
2. ❌ No PostgreSQL database (using SQLite)
3. ❌ No Redis for CV tracking pubsub
4. ❌ CV pipeline not running
5. ❌ Frontend showing "CONNECTING..." forever
6. ❌ No real tracking data

## Production Architecture

```
┌─────────────────────────────────────────────────────────────┐
│                    Docker Compose Stack                      │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │   PostgreSQL │  │    Redis     │  │   RabbitMQ   │      │
│  │   (Port 5432)│  │   (Port 6379)│  │  (Port 5672) │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
│                                                              │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │  FastAPI API │  │  CV Worker   │  │    Flower    │      │
│  │  (Port 8000) │  │   (Celery)   │  │  (Port 5555) │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
│                                                              │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐      │
│  │    MinIO     │  │  Prometheus  │  │   Grafana    │      │
│  │  (Port 9000) │  │  (Port 9090) │  │  (Port 3000) │      │
│  └──────────────┘  └──────────────┘  └──────────────┘      │
│                                                              │
└─────────────────────────────────────────────────────────────┘
                              │
                              ▼
                    ┌──────────────────┐
                    │   Nginx Proxy    │
                    │   (Port 80/443)  │
                    └──────────────────┘
                              │
                              ▼
                    ┌──────────────────┐
                    │   React Frontend │
                    │   (Port 5173)    │
                    └──────────────────┘
```

## Implementation Steps

### Phase 1: Docker Infrastructure (30 min)
- [ ] Update docker-compose.yml
- [ ] Configure PostgreSQL with TimescaleDB
- [ ] Setup Redis with persistence
- [ ] Configure RabbitMQ for Celery
- [ ] Setup MinIO for video storage
- [ ] Add monitoring (Prometheus + Grafana)

### Phase 2: Database & Migrations (15 min)
- [ ] Generate Prisma client for PostgreSQL
- [ ] Run database migrations
- [ ] Seed demo data (users, clubs, players)
- [ ] Test database connections

### Phase 3: CV Pipeline (30 min)
- [ ] Download CV model weights
- [ ] Start Celery CV worker
- [ ] Configure Redis pubsub for tracking
- [ ] Test CV pipeline end-to-end
- [ ] Verify SSE streaming works

### Phase 4: Frontend Integration (15 min)
- [ ] Connect to real CV SSE stream
- [ ] Display actual tracking data
- [ ] Show connection status properly
- [ ] Add error handling & reconnection
- [ ] Polish UI to match theme

### Phase 5: Testing & Verification (15 min)
- [ ] Test complete user flow
- [ ] Verify live tracking shows real data
- [ ] Test video upload & processing
- [ ] Verify all analytics work
- [ ] Check monitoring dashboards

## Expected Results

### After Completion:
✅ All Docker containers running (12 services)
✅ PostgreSQL database with demo data
✅ Redis working for CV tracking pubsub
✅ CV pipeline processing video in real-time
✅ Frontend showing LIVE tracking (red ball, blue player boxes)
✅ Real shot events appearing
✅ Player analytics updating
✅ Monitoring dashboards accessible

### Access Points:
- **Frontend:** http://localhost:5173
- **API Docs:** http://localhost:8000/docs
- **Grafana:** http://localhost:3000 (admin/grafana_secret)
- **RabbitMQ:** http://localhost:15672 (guest/guest)
- **MinIO:** http://localhost:9001 (minioadmin/minioadmin_secret)
- **Flower (Celery):** http://localhost:5555 (admin/flower_secret)

### Demo Credentials:
- Email: demo@padelengine.com
- Password: demo123

## Files to Create/Modify

### Create:
1. `docker-compose.prod.yml` - Production stack
2. `backend/.env.docker` - Docker environment
3. `scripts/setup-prod.sh` - Production setup script
4. `scripts/download-models.sh` - CV model downloader
5. `monitoring/prometheus.yml` - Prometheus config
6. `monitoring/grafana/dashboards/` - Grafana dashboards

### Modify:
1. `backend/app/api/v1/routers/sse.py` - Connect to Redis pubsub
2. `backend/app/core/config.py` - Add production settings
3. `backend/Dockerfile.worker` - GPU-enabled worker
4. `frontend/src/components/LiveDashboard.tsx` - Real CV connection
5. `Makefile` - Add production commands

## Timeline
- **Total Time:** ~2 hours
- **Immediate:** Docker stack setup (30 min)
- **Short-term:** CV pipeline working (1 hour)
- **Complete:** Full production ready (2 hours)

## Next Steps
Execute Phase 1 now - Create production Docker setup.
