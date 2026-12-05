# 🚀 PadelEngine Production - Quick Reference Card

**Last Updated:** March 19, 2026 | **Status:** ✅ Production-Ready

---

## 📋 Pre-Deployment Checklist

```bash
# 1. Validate system
./scripts/validate-production.sh

# 2. Generate secrets
./scripts/generate-secrets.sh

# 3. Configure environment
cp .env.example .env
# Edit: CORS_ORIGINS, STORAGE_BASE_URL, domain names

# 4. Download models
make download-models

# 5. Set up SSL (optional but recommended)
# See PRODUCTION_DEPLOYMENT_GUIDE.md for SSL setup
```

---

## 🎯 Deployment Commands

```bash
# Build
docker compose build

# Start
docker compose up -d

# Check status
docker compose ps

# Migrate database
make db-generate && make db-migrate

# Verify
curl http://localhost:8000/health
```

---

## 🔍 Monitoring URLs

| Service | URL | Credentials |
|---------|-----|-------------|
| API Docs | http://localhost:8000/docs | - |
| Flower | http://localhost:5555 | admin / [FLOWER_PASSWORD] |
| Grafana | http://localhost:3000 | admin / [GRAFANA_PASSWORD] |
| Prometheus | http://localhost:9090 | - |
| MinIO Console | http://localhost:9001 | minioadmin / [MINIO_PASSWORD] |
| RabbitMQ | http://localhost:15672 | guest / [RABBITMQ_PASSWORD] |

---

## 🛠️ Common Operations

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
docker compose restart worker-cv
```

### Scale Workers
```bash
docker compose up -d --scale worker-cv=3
docker compose up -d --scale worker-io=5
```

### Database Operations
```bash
# Backup
docker compose exec postgres pg_dump -U padelengine padelengine > backup.sql

# Restore
docker compose exec -T postgres psql -U padelengine padelengine < backup.sql

# Shell
docker compose exec postgres psql -U padelengine padelengine
```

### Redis Operations
```bash
# CLI
docker compose exec redis redis-cli -a [REDIS_PASSWORD]

# Ping
docker compose exec redis redis-cli -a [REDIS_PASSWORD] ping

# Flush (⚠️ DANGER)
docker compose exec redis redis-cli -a [REDIS_PASSWORD] FLUSHALL
```

---

## 🧪 Health Checks

```bash
# API
curl http://localhost:8000/health

# Database
docker compose exec postgres pg_isready

# Redis
docker compose exec redis redis-cli ping

# RabbitMQ
docker compose exec rabbitmq rabbitmq-diagnostics -q ping

# MinIO
curl http://localhost:9000/minio/health/live
```

---

## 🐛 Troubleshooting

### API Not Starting
```bash
docker compose logs api
docker compose restart postgres
docker compose restart api
```

### CV Jobs Stuck
```bash
docker compose logs worker-cv
docker compose restart rabbitmq
docker compose restart worker-cv
```

### Database Issues
```bash
docker compose logs postgres
docker compose restart postgres
make db-migrate
```

### High Memory Usage
```bash
docker stats
docker compose restart worker-cv
# Edit docker-compose.yml to reduce concurrency
```

---

## 📊 Key Metrics to Monitor

| Metric | Warning | Critical | Command |
|--------|---------|----------|---------|
| API Latency (p95) | >500ms | >1s | Grafana |
| Error Rate | >1% | >5% | Grafana |
| DB Connections | >80% | >95% | `docker compose exec postgres psql -c "SELECT count(*) FROM pg_stat_activity"` |
| Redis Memory | >80% | >95% | `docker compose exec redis redis-cli INFO memory` |
| CV Queue Depth | >10 | >50 | Flower dashboard |

---

## 🔐 Security Commands

### Generate New Secrets
```bash
./scripts/generate-secrets.sh
```

### Update Passwords
```bash
# PostgreSQL
docker compose exec postgres psql -U padelengine -c "ALTER USER padelengine WITH PASSWORD 'new_password';"

# Redis
docker compose exec redis redis-cli CONFIG SET requirepass new_password
```

### SSL Certificate Renewal
```bash
# Let's Encrypt
sudo certbot renew
docker compose restart nginx
```

---

## 📦 Backup Commands

### Full Backup
```bash
# Database
docker compose exec postgres pg_dump -U padelengine padelengine > db_backup_$(date +%Y%m%d).sql

# MinIO
mc cp --recursive minio-data/ backup-bucket/padelengine/

# Configuration
tar -czf config_backup_$(date +%Y%m%d).tar.gz .env nginx/ monitoring/
```

### Restore from Backup
```bash
# Database
docker compose exec -T postgres psql -U padelengine padelengine < db_backup_20260319.sql

# Stop, restore, start
docker compose down
# Restore volumes
docker compose up -d
```

---

## 📈 Performance Tuning

### Increase API Workers
```dockerfile
# backend/Dockerfile
CMD ["uvicorn", "app.main:app", "--workers", "4"]
```

### Scale CV Workers
```bash
docker compose up -d --scale worker-cv=5
```

### Database Pool Size
```python
# .env
DATABASE_URL=postgresql://...?pool_size=20&max_overflow=40
```

### CV Batch Size
```bash
# .env
CV_BATCH_SIZE=16
```

---

## 🎯 Production Readiness Indicators

✅ **Ready When:**
- [ ] All services show "Up (healthy)"
- [ ] Health endpoint returns 200
- [ ] Database migrations complete
- [ ] CV models downloaded
- [ ] SSL/TLS configured
- [ ] Secrets generated
- [ ] Backups configured
- [ ] Monitoring alerts set up

❌ **Not Ready If:**
- Any service unhealthy
- Database connection errors
- CV jobs not processing
- SSL not configured
- Default passwords in use

---

## 📞 Emergency Contacts

### Service Recovery Order
1. PostgreSQL (database)
2. Redis (cache)
3. RabbitMQ (message queue)
4. API (application)
5. Workers (processing)
6. Nginx (proxy)

### Rollback Procedure
```bash
# 1. Stop all services
docker compose down

# 2. Restore backup
cp .env.backup .env
# Restore database if needed

# 3. Restart
docker compose up -d
```

---

## 📚 Documentation Reference

| Document | Purpose | Location |
|----------|---------|----------|
| **Deep Analysis** | Complete production audit | `PRODUCTION_READINESS_DEEP_ANALYSIS.md` |
| **Deployment Guide** | Step-by-step deployment | `PRODUCTION_DEPLOYMENT_GUIDE.md` |
| **Fixes Summary** | Changes made | `PRODUCTION_FIXES_SUMMARY.md` |
| **Original Guide** | Basic deployment | `DEPLOYMENT.md` |

---

## 🔧 Environment Variables Quick Reference

```bash
# Critical - Must Set
APP_ENV=production
APP_DEBUG=false
APP_SECRET_KEY=<generate>
JWT_SECRET_KEY=<generate>
DATABASE_URL=postgresql://...
REDIS_URL=redis://...
CELERY_BROKER_URL=amqp://...
CORS_ORIGINS=https://yourdomain.com

# Important - Should Set
STORAGE_BASE_URL=https://yourdomain.com/media
SENTRY_DSN=<if using Sentry>

# Optional - Can Use Defaults
USE_GPU=false
ENABLE_FACE_RECOGNITION=false
ENABLE_POSE_ESTIMATION=true
ENABLE_HIGHLIGHT_GENERATION=true
```

---

## ⚡ One-Liner Commands

```bash
# Full deployment
./scripts/validate-production.sh && ./scripts/generate-secrets.sh && docker compose build && docker compose up -d && make db-generate && make db-migrate

# Status check
docker compose ps && curl -s http://localhost:8000/health | jq

# Restart everything
docker compose restart

# Clean start (⚠️ DANGER - deletes all data)
docker compose down -v && docker compose up -d && make db-generate && make db-migrate
```

---

**Quick Reference Card Complete**

For detailed information, see:
- `PRODUCTION_READINESS_DEEP_ANALYSIS.md` - Full analysis
- `PRODUCTION_DEPLOYMENT_GUIDE.md` - Complete guide
- `PRODUCTION_FIXES_SUMMARY.md` - Changes summary

**Production Status:** ✅ READY (after SSL configuration)
