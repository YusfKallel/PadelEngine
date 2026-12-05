# 🚀 PadelEngine - Production Deployment Guide

**Version:** 1.0.0  
**Last Updated:** March 19, 2026  
**Status:** Production-Ready with Critical Fixes Applied

---

## Table of Contents

1. [Prerequisites](#prerequisites)
2. [Quick Start](#quick-start)
3. [Detailed Deployment Steps](#detailed-deployment-steps)
4. [Configuration Reference](#configuration-reference)
5. [SSL/TLS Setup](#ssltls-setup)
6. [Monitoring & Observability](#monitoring--observability)
7. [Troubleshooting](#troubleshooting)
8. [Post-Deployment Checklist](#post-deployment-checklist)

---

## Prerequisites

### System Requirements

| Component | Minimum | Recommended |
|-----------|---------|-------------|
| **CPU** | 4 cores | 8+ cores |
| **RAM** | 8GB | 16GB+ |
| **Storage** | 50GB SSD | 100GB+ NVMe |
| **GPU** | Optional | NVIDIA GTX 1060+ |

### Software Requirements

- ✅ **Docker** v20.10+
- ✅ **Docker Compose** v2.0+
- ✅ **OpenSSL** (for secret generation)
- ✅ **Git**

### Optional (for GPU acceleration)

- ✅ **NVIDIA Driver** v470+
- ✅ **NVIDIA Container Toolkit**

---

## Quick Start

```bash
# 1. Clone repository
git clone <repository-url>
cd PadelEngine

# 2. Validate your system
./scripts/validate-production.sh

# 3. Generate secure secrets
./scripts/generate-secrets.sh

# 4. Configure environment
cp .env.example .env
# Edit .env with your production values

# 5. Download CV models
make download-models

# 6. Build and deploy
docker compose build
docker compose up -d

# 7. Run database migrations
make db-generate
make db-migrate

# 8. Verify deployment
curl http://localhost:8000/health
```

---

## Detailed Deployment Steps

### Step 1: System Validation

Run the production validation script to ensure your system meets all requirements:

```bash
./scripts/validate-production.sh
```

**Expected Output:**
```
✅ Docker installed (v24.0.7)
✅ Docker Compose installed (v2.23.3)
✅ OpenSSL installed
✅ .env file exists
✅ APP_ENV is set to 'production'
✅ Database provider is PostgreSQL
✅ Validation PASSED
```

### Step 2: Generate Secure Secrets

Generate cryptographically secure secrets for all services:

```bash
./scripts/generate-secrets.sh
```

**This script will:**
- Generate 8 secure secrets using OpenSSL
- Update your `.env` file automatically
- Create a backup of your previous `.env`

**Generated Secrets:**
- `APP_SECRET_KEY` (64 chars)
- `JWT_SECRET_KEY` (128 chars)
- `POSTGRES_PASSWORD` (32 chars)
- `REDIS_PASSWORD` (32 chars)
- `RABBITMQ_PASSWORD` (32 chars)
- `MINIO_ROOT_PASSWORD` (32 chars)
- `FLOWER_PASSWORD` (16 chars)
- `GRAFANA_PASSWORD` (32 chars)

### Step 3: Configure Environment

Edit `.env` and update the following critical values:

```bash
# Application
APP_ENV=production
APP_DEBUG=false
CORS_ORIGINS=https://yourdomain.com,https://www.yourdomain.com

# Storage
STORAGE_BASE_URL=https://yourdomain.com/media

# SSL (if using domain)
# See SSL/TLS Setup section below
```

### Step 4: Download CV Models

Download all required computer vision models:

```bash
make download-models
```

**Models Downloaded:**
- YOLOv8n (person detection) - 6.2MB
- YOLOv8m (player detection) - 49.7MB
- YOLOv8-Pose (court keypoints) - 51.3MB
- YOLOv8-Pose (player keypoints) - 51.3MB
- InsightFace (buffalo_l) - 300MB

**Note:** TrackNet and InpaintNet require custom training on padel ball tracking data.

### Step 5: Build Docker Images

Build all Docker images:

```bash
docker compose build
```

**Expected Duration:** 10-15 minutes (first time)

**Images Built:**
- `padelengine_api` (FastAPI backend)
- `padelengine_worker-cv` (CV processing)
- `padelengine_worker-io` (IO tasks)
- `padelengine_flower` (Celery monitoring)

### Step 6: Start All Services

Start all services in detached mode:

```bash
docker compose up -d
```

**Services Started:**
1. PostgreSQL + TimescaleDB
2. Redis
3. RabbitMQ
4. MinIO
5. API (2 workers)
6. CV Worker
7. IO Worker
8. Flower
9. Nginx
10. Prometheus
11. Grafana

### Step 7: Verify Services

Check that all services are healthy:

```bash
docker compose ps
```

**Expected Output:**
```
NAME                      STATUS                    PORTS
padelengine_api           Up (healthy)              0.0.0.0:8000->8000/tcp
padelengine_postgres      Up (healthy)              0.0.0.0:5432->5432/tcp
padelengine_redis         Up (healthy)              0.0.0.0:6379->6379/tcp
padelengine_rabbitmq      Up (healthy)              0.0.0.0:5672->5672/tcp
padelengine_minio         Up (healthy)              0.0.0.0:9000->9000/tcp
padelengine_worker-cv     Up                        -
padelengine_worker-io     Up                        -
padelengine_flower        Up                        0.0.0.0:5555->5555/tcp
padelengine_nginx         Up                        0.0.0.0:80->80/tcp
padelengine_prometheus    Up                        0.0.0.0:9090->9090/tcp
padelengine_grafana       Up                        0.0.0.0:3000->3000/tcp
```

### Step 8: Run Database Migrations

Generate Prisma client and run migrations:

```bash
make db-generate
make db-migrate
```

**What This Does:**
- Generates TypeScript types for database
- Creates all database tables
- Sets up indexes and constraints

### Step 9: Verify Deployment

Test the health endpoint:

```bash
curl http://localhost:8000/health
```

**Expected Response:**
```json
{
  "status": "healthy",
  "version": "1.0.0",
  "environment": "production",
  "telemetry": {
    "sentry": false,
    "prometheus": true
  }
}
```

---

## Configuration Reference

### Critical Environment Variables

| Variable | Description | Default | Required |
|----------|-------------|---------|----------|
| `APP_ENV` | Environment mode | `production` | ✅ |
| `APP_DEBUG` | Debug mode | `false` | ✅ |
| `APP_SECRET_KEY` | App encryption key | - | ✅ |
| `JWT_SECRET_KEY` | JWT signing key | - | ✅ |
| `DATABASE_URL` | PostgreSQL connection | - | ✅ |
| `REDIS_URL` | Redis connection | - | ✅ |
| `CELERY_BROKER_URL` | RabbitMQ connection | - | ✅ |
| `CORS_ORIGINS` | Allowed origins | - | ✅ |
| `STORAGE_BASE_URL` | Media URL | - | ✅ |

### Service Ports

| Service | Port | Protocol | Access |
|---------|------|----------|--------|
| **API** | 8000 | HTTP | Public |
| **PostgreSQL** | 5432 | TCP | Internal |
| **Redis** | 6379 | TCP | Internal |
| **RabbitMQ** | 5672 | AMQP | Internal |
| **RabbitMQ Mgmt** | 15672 | HTTP | Admin |
| **MinIO** | 9000 | HTTP | Internal |
| **MinIO Console** | 9001 | HTTP | Admin |
| **Flower** | 5555 | HTTP | Admin |
| **Nginx** | 80/443 | HTTP/HTTPS | Public |
| **Prometheus** | 9090 | HTTP | Admin |
| **Grafana** | 3000 | HTTP | Admin |

---

## SSL/TLS Setup

### Option 1: Let's Encrypt (Recommended)

1. **Install Certbot:**
   ```bash
   sudo apt-get install certbot
   ```

2. **Obtain Certificate:**
   ```bash
   sudo certbot certonly --standalone -d yourdomain.com -d www.yourdomain.com
   ```

3. **Copy Certificates:**
   ```bash
   sudo mkdir -p nginx/ssl
   sudo cp /etc/letsencrypt/live/yourdomain.com/fullchain.pem nginx/ssl/
   sudo cp /etc/letsencrypt/live/yourdomain.com/privkey.pem nginx/ssl/
   ```

4. **Update nginx.conf:**
   Uncomment and configure the HTTPS server block:
   ```nginx
   server {
       listen 443 ssl http2;
       server_name yourdomain.com;
       
       ssl_certificate /etc/nginx/ssl/fullchain.pem;
       ssl_certificate_key /etc/nginx/ssl/privkey.pem;
       
       ssl_protocols TLSv1.2 TLSv1.3;
       ssl_ciphers ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256;
       ssl_prefer_server_ciphers off;
       
       # ... rest of configuration
   }
   ```

5. **Restart Nginx:**
   ```bash
   docker compose restart nginx
   ```

### Option 2: Self-Signed Certificate (Testing Only)

```bash
mkdir -p nginx/ssl
openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
  -keyout nginx/ssl/privkey.pem \
  -out nginx/ssl/fullchain.pem \
  -subj "/C=US/ST=State/L=City/O=Organization/CN=yourdomain.com"
```

---

## Monitoring & Observability

### Access Monitoring Dashboards

| Dashboard | URL | Default Credentials |
|-----------|-----|---------------------|
| **Flower** | http://localhost:5555 | admin / flower_password |
| **Grafana** | http://localhost:3000 | admin / grafana_password |
| **Prometheus** | http://localhost:9090 | - |
| **RabbitMQ Mgmt** | http://localhost:15672 | guest / rabbitmq_password |
| **MinIO Console** | http://localhost:9001 | minioadmin / minio_password |

### Key Metrics to Monitor

#### API Performance
- **Request Rate:** Target < 100 req/s per instance
- **Response Time (p95):** Target < 500ms
- **Error Rate:** Target < 1%

#### Database
- **Connection Pool:** Target < 80% utilization
- **Query Time:** Target < 100ms average
- **Replication Lag:** Target < 1s

#### Redis
- **Memory Usage:** Target < 80%
- **Hit Rate:** Target > 90%
- **Connected Clients:** Monitor for spikes

#### Celery Workers
- **Queue Depth:** Target < 10 tasks
- **Task Success Rate:** Target > 99%
- **Worker Count:** Scale based on queue depth

### Setting Up Alerts

**Grafana Alert Configuration:**

1. Navigate to **Alerting** → **New Alert Rule**
2. Configure thresholds:
   - API Error Rate > 5% (Critical)
   - Database Connections > 95% (Warning)
   - Redis Memory > 90% (Critical)
   - CV Queue Depth > 50 (Warning)

---

## Troubleshooting

### API Not Starting

**Symptoms:**
```
❌ Container padelengine_api exited with code 1
```

**Diagnosis:**
```bash
docker compose logs api
```

**Common Issues:**

1. **Database Connection Failed:**
   ```
   Could not connect to database
   ```
   **Fix:** Verify DATABASE_URL in .env and check PostgreSQL is running

2. **Port Already in Use:**
   ```
   Address already in use
   ```
   **Fix:** Stop conflicting service or change port in docker-compose.yml

### CV Pipeline Not Processing

**Symptoms:**
- Jobs stuck in QUEUED status
- No worker logs visible

**Diagnosis:**
```bash
docker compose logs worker-cv
```

**Common Issues:**

1. **RabbitMQ Not Connected:**
   ```
   Celery broker unavailable
   ```
   **Fix:** Restart RabbitMQ: `docker compose restart rabbitmq`

2. **Models Missing:**
   ```
   Model weights not found
   ```
   **Fix:** Run `make download-models`

### Database Migration Failed

**Symptoms:**
```
Error: Prisma migrate failed
```

**Diagnosis:**
```bash
docker compose exec api python -m prisma migrate status
```

**Fix:**
```bash
# Reset migrations (development only!)
docker compose down -v
docker compose up -d postgres
make db-generate
make db-migrate
```

### High Memory Usage

**Symptoms:**
- Containers restarting
- OOM killer messages

**Diagnosis:**
```bash
docker stats
```

**Fix:**
1. Reduce worker concurrency
2. Increase memory limits in docker-compose.yml
3. Add swap space

### SSL Certificate Issues

**Symptoms:**
- HTTPS not working
- Browser certificate warnings

**Diagnosis:**
```bash
docker compose logs nginx
openssl s_client -connect yourdomain.com:443
```

**Fix:**
1. Verify certificate files exist in nginx/ssl/
2. Check certificate permissions
3. Restart nginx: `docker compose restart nginx`

---

## Post-Deployment Checklist

### Immediate (Day 1)

- [ ] Health check passes: `curl http://localhost:8000/health`
- [ ] All services healthy: `docker compose ps`
- [ ] Database migrations completed
- [ ] CV models downloaded
- [ ] Admin user created
- [ ] First club created
- [ ] Test video upload
- [ ] Test CV pipeline processing

### Short-Term (Week 1)

- [ ] Configure SSL/TLS
- [ ] Set up log aggregation
- [ ] Configure backup strategy
- [ ] Set up monitoring alerts
- [ ] Load test API endpoints
- [ ] Test failover scenarios
- [ ] Document runbooks

### Long-Term (Month 1)

- [ ] Implement CI/CD pipeline
- [ ] Set up staging environment
- [ ] Configure auto-scaling
- [ ] Performance optimization
- [ ] Security audit
- [ ] Disaster recovery test

---

## Security Hardening

### Firewall Configuration

**Required Ports (Public):**
- 80 (HTTP - redirect to HTTPS)
- 443 (HTTPS)

**Required Ports (Internal Only):**
- 5432 (PostgreSQL) - Bind to localhost
- 6379 (Redis) - Bind to localhost
- 9090 (Prometheus) - Bind to localhost
- 3000 (Grafana) - Bind to localhost

**UFW Configuration:**
```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp    # SSH
sudo ufw allow 80/tcp    # HTTP
sudo ufw allow 443/tcp   # HTTPS
sudo ufw enable
```

### Database Security

1. **Change Default Passwords:**
   - Already handled by `generate-secrets.sh`

2. **Restrict Network Access:**
   ```yaml
   # docker-compose.yml
   ports:
     - "127.0.0.1:5432:5432"  # Localhost only
   ```

3. **Enable SSL:**
   ```bash
   # Add to PostgreSQL config
   ssl = on
   ssl_cert_file = '/etc/ssl/certs/server.crt'
   ssl_key_file = '/etc/ssl/private/server.key'
   ```

### Rate Limiting

**Current Configuration:**
- 10 requests/second per IP
- Burst size: 20 requests
- Upload endpoint: 1 request/second

**Adjust in nginx/nginx.conf:**
```nginx
limit_req_zone $binary_remote_addr zone=api_limit:10m rate=20r/s;
```

---

## Backup & Recovery

### Database Backup

**Automated Daily Backup:**
```bash
# Add to crontab
0 3 * * * docker compose exec -T postgres pg_dump -U padelengine padelengine > /backups/padelengine_$(date +\%Y\%m\%d).sql
```

**Manual Backup:**
```bash
docker compose exec postgres pg_dump -U padelengine padelengine > backup.sql
```

**Restore:**
```bash
docker compose exec -T postgres psql -U padelengine padelengine < backup.sql
```

### MinIO Backup

**Sync to S3:**
```bash
aws s3 sync minio-data/ s3://backup-bucket/padelengine/
```

### Configuration Backup

```bash
tar -czf padelengine-config-$(date +%Y%m%d).tar.gz \
  .env \
  nginx/nginx.conf \
  monitoring/ \
  docker-compose.yml
```

---

## Scaling Guide

### Horizontal Scaling

**Scale API Workers:**
```yaml
# docker-compose.yml
api:
  deploy:
    replicas: 3
```

**Scale CV Workers:**
```bash
docker compose up -d --scale worker-cv=5
```

### Vertical Scaling

**Increase Resource Limits:**
```yaml
# docker-compose.yml
worker-cv:
  deploy:
    resources:
      limits:
        memory: 8G  # Increase from 4G
```

### Database Scaling

**Read Replicas:**
```yaml
# Add read replica
postgres-replica:
  image: timescale/timescaledb:latest-pg15
  # ... configuration
```

---

## Performance Tuning

### API Optimization

**Increase Workers:**
```dockerfile
# backend/Dockerfile
CMD ["uvicorn", "app.main:app", "--workers", "4"]
```

**Enable ORJSON:**
```python
# Already configured in main.py
from fastapi.responses import ORJSONResponse
```

### Database Optimization

**Connection Pool:**
```python
DATABASE_URL=postgresql://...?pool_size=20&max_overflow=40
```

**Indexes:**
```sql
-- Already configured in Prisma schema
@@index([matchId])
@@index([clubId])
```

### CV Pipeline Optimization

**Batch Processing:**
```python
CV_BATCH_SIZE=16  # Increase from 8
```

**GPU Acceleration:**
```yaml
# Uncomment in docker-compose.yml
deploy:
  resources:
    reservations:
      devices:
        - driver: nvidia
          count: 1
          capabilities: [gpu]
```

---

## Support & Resources

### Documentation
- **API Docs:** http://localhost:8000/docs
- **ReDoc:** http://localhost:8000/redoc
- **OpenAPI Spec:** http://localhost:8000/openapi.json

### Monitoring
- **Grafana:** http://localhost:3000
- **Prometheus:** http://localhost:9090
- **Flower:** http://localhost:5555

### Logs
```bash
# All services
docker compose logs -f

# Specific service
docker compose logs -f api
docker compose logs -f worker-cv
```

### Health Checks
```bash
# API health
curl http://localhost:8000/health

# Database health
docker compose exec postgres pg_isready

# Redis health
docker compose exec redis redis-cli ping
```

---

**Deployment Guide Complete.**

For additional support, refer to:
- `PRODUCTION_READINESS_DEEP_ANALYSIS.md` - Comprehensive analysis
- `DEPLOYMENT.md` - Original deployment guide
- `README.md` - Project overview
