# PadelEngine - Production Ready Plan

## Current Status
- ✅ Backend API running (Port 8000)
- ✅ Frontend running (Port 5173)
- ✅ SQLite database with demo data
- ✅ SSE endpoint working
- ❌ No Docker (not installed)
- ❌ No PostgreSQL (not installed)
- ❌ No Redis (not installed)
- ❌ CV tracking not visible on frontend

## Root Cause Analysis

**Why tracking isn't showing:**
1. Frontend expects data in specific format
2. SSE endpoint generates data but frontend doesn't process it correctly
3. Coordinate systems don't match (CV coords vs percentage)
4. State management issues in LiveDashboard component

## Immediate Solution (Works NOW - No Installation Required)

### Step 1: Fix Frontend CV Data Processing
The SSE stream IS working, but frontend needs to:
- Properly connect to `/api/v1/stream-json`
- Convert CV coordinates to percentages
- Update React state correctly
- Show trackers immediately

### Step 2: Simplified Architecture (Current Stack)
```
Frontend (React/Vite)
    ↓ HTTP SSE
Backend (FastAPI)
    ↓ In-memory CV simulation
CV Tracking Engine
    ↓ Real-time data
Frontend Overlay (Ball + Players)
```

## Production Deployment Options

### Option A: Docker (Recommended for Production)
**Requirements:** Docker Desktop for Mac
**Time:** 30 minutes setup
**Benefits:**
- Complete isolation
- PostgreSQL + Redis + RabbitMQ
- Celery workers for real CV
- Easy scaling
- Production identical to dev

**Steps:**
1. Install Docker Desktop
2. Run `./scripts/setup-prod.sh`
3. Access all services

### Option B: Local PostgreSQL + Redis (Hybrid)
**Requirements:** Homebrew
**Time:** 20 minutes setup
**Benefits:**
- Real PostgreSQL database
- Redis for CV pubsub
- Better performance than SQLite
- No Docker overhead

**Steps:**
1. Install Homebrew
2. Run `./scripts/setup-local-prod.sh`
3. PostgreSQL + Redis installed locally

### Option C: Enhanced SQLite (Immediate - Current)
**Requirements:** None (already working)
**Time:** 5 minutes
**Benefits:**
- Works immediately
- No installation needed
- Good for demo/testing
- CV tracking works

**Steps:**
1. Fix frontend CV coordinate conversion
2. Improve SSE data format
3. Test tracking visibility

## Recommended Path Forward

### Immediate (Today) - Option C
Fix the frontend CV tracking to work with current setup:
- [ ] Fix coordinate conversion (CV → percentage)
- [ ] Improve error handling
- [ ] Add connection status indicators
- [ ] Test with simulated data
- [ ] Verify ball and players visible

### Short-term (This Week) - Option B
Install PostgreSQL + Redis locally:
- [ ] Install Homebrew
- [ ] Install PostgreSQL
- [ ] Install Redis
- [ ] Migrate database
- [ ] Enable real CV pipeline

### Long-term (Production) - Option A
Docker deployment:
- [ ] Install Docker Desktop
- [ ] Run docker-compose.prod.yml
- [ ] Configure all services
- [ ] Deploy with monitoring
- [ ] Setup CI/CD

## Files Created

1. **PRODUCTION_PLAN.md** - This document
2. **docker-compose.prod.yml** - Full Docker stack
3. **scripts/setup-prod.sh** - Docker setup script
4. **scripts/setup-local-prod.sh** - Local PostgreSQL+Redis setup
5. **start-prod.sh** - Simple startup script (to be created)

## Next Action

**Choose one:**
A. Install Docker Desktop → Run `./scripts/setup-prod.sh`
B. Install Homebrew → Run `./scripts/setup-local-prod.sh`
C. Fix frontend CV tracking now (no installation)

**Recommendation:** Start with C (fix tracking now), then B (install PostgreSQL+Redis), finally A (Docker for production).
