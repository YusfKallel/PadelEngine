# 🎾 PadelEngine - Critical Fixes Implementation Plan

**Date:** March 23, 2026  
**Priority:** P0 (Critical - Blocks Production)  
**Estimated Effort:** 10-12 days  
**Status:** Ready to Start  

---

## Executive Summary

The CV pipeline stages (5-9) are **working correctly** ✅, but the **integration layer is broken** ❌. 

**Core Problem:** Live dashboard uses a self-contained SSE simulation instead of the real CV pipeline, causing:
- No data persistence
- No analytics/highlights generation
- No player statistics attribution
- Orphaned data in Redis

---

## 🔴 P0 CRITICAL FIXES (Week 1)

### FIX-001: Create Match Before CV Processing

**Issue:** MATCH-001 - Live match not created until after CV processing  
**File:** `frontend/src/components/LiveDashboard.tsx`  
**Effort:** 0.5 days  
**Priority:** P0  

**Current Flow (BROKEN):**
```
Upload → Calibrate → Position → SSE (temp ID) → Save → Create Match
                                                ❌ CV data orphaned
```

**Target Flow:**
```
Upload → Calibrate → Position → Create Match → Trigger CV → SSE (real ID)
                                                ✅ Data linked
```

**Changes Required:**

1. **Frontend - LiveDashboard.tsx** (line ~430)
```typescript
const handlePositioningConfirm = async (playerMap: Record<string, string>) => {
  // CREATE MATCH FIRST (before SSE)
  const matchId = await addMatch({
    title: matchDetails?.title || "Live Match",
    status: "processing",  // ← Not "live" yet
    courtId: courtId,
    team1: [players?.p1, players?.p2],
    team2: [players?.p3, players?.p4],
    videoSource: rtmpUrl || filename || youtubeUrl,
  });
  
  setLiveMatchId(matchId);  // ← Use REAL database ID
  
  // SAVE PLAYER-TO-TRACKING-ID MAPPING
  await api.assignPlayersToMatch(matchId, playerMap);
  
  // TRIGGER CV PIPELINE
  const job = await api.processMatch(matchId, {
    stages: ["ingestion", "court_detection", "ball_tracking", 
             "player_tracking", "pose_estimation", "event_recognition", 
             "analytics", "highlights"],
  });
  
  // CONNECT SSE with REAL match ID
  const vidParam = rtmpUrl || youtubeUrl || 
                   (filename ? `${MEDIA_URL}/media/uploads/${filename}` : "");
  openSSE(`${vidParam}`, matchId);  // ← Pass real ID
};
```

2. **Backend - NEW API Endpoint** `matches.py`
```python
@router.post("/matches/{match_id}/assign-players")
async def assign_players_to_match(
    match_id: str, 
    payload: dict[str, str],  # {"p0": "member_id_1", "p1": "member_id_2"}
    db: DB
):
    """Save player-to-tracking-id mapping from frontend positioning step."""
    for tracking_slot, member_id in payload.items():
        tracking_id = int(tracking_slot.replace('p', ''))
        await db.playertracking.update_many(
            where={"matchId": match_id, "trackingId": tracking_id},
            data={"memberId": member_id}
        )
    return {"success": True}
```

---

### FIX-002: Rewrite SSE as Redis Subscriber

**Issue:** CV-001 - SSE endpoint runs independent CV simulation  
**File:** `backend/app/api/v1/routers/sse.py`  
**Effort:** 1.5 days  
**Priority:** P0  

**Current State:**
- 742 lines of self-contained CV processing
- Duplicates stages 2-7 logic
- Never persists data
- Uses temporary match ID

**Target State:**
- 100 lines - Redis subscriber only
- Streams data from main CV pipeline
- Uses real database match ID

**Complete Rewrite:**

```python
"""
sse.py - Real-time CV data streaming via Redis pub/sub.

This endpoint NO LONGER processes video. It subscribes to Redis channels
that the main CV pipeline publishes to, and streams results to frontend.

Flow:
  1. Client creates match via POST /matches
  2. Client triggers CV via POST /cv/process-match
  3. CV pipeline publishes to Redis: live_tracking:{match_id}
  4. This endpoint streams Redis messages to client via SSE
"""
from __future__ import annotations

import asyncio
import json
from typing import AsyncGenerator

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse
from loguru import logger

from app.core.redis_client import redis_manager

router = APIRouter()


@router.get("/stream-json")
async def stream_json_analysis(
    request: Request,
    match_id: str,  # ← Real database match ID, not temp ID
) -> StreamingResponse:
    """
    Stream real-time CV analysis results via SSE.
    
    Data comes from Redis pub/sub, published by CV pipeline stages 3-7.
    """
    logger.info(f"SSE connection requested: match_id={match_id}")
    
    # Verify match exists
    from app.core.database import db_client
    db = db_client.client
    match = await db.match.find_unique(where={"id": match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    
    async def generate() -> AsyncGenerator[str, None]:
        # Send connection confirmation
        yield f"data: {json.dumps({'type': 'connected', 'match_id': match_id})}\n\n"
        
        # Subscribe to Redis channel
        pubsub = await redis_manager.subscribe(f"live_tracking:{match_id}")
        
        try:
            async for message in pubsub.listen():
                if await request.is_disconnected():
                    logger.info(f"Client disconnected: match_id={match_id}")
                    break
                
                if message["type"] == "message":
                    data = json.loads(message["data"])
                    yield f"data: {json.dumps(data)}\n\n"
                    
        except Exception as exc:
            logger.error(f"SSE stream error: {exc}")
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
        finally:
            await pubsub.unsubscribe(f"live_tracking:{match_id}")
            await pubsub.aclose()
            logger.info(f"SSE connection closed: match_id={match_id}")
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


@router.get("/stream-events")
async def stream_match_events(
    request: Request,
    match_id: str,
) -> StreamingResponse:
    """Stream match events (shots, rallies, points) via SSE."""
    
    async def generate() -> AsyncGenerator[str, None]:
        pubsub = await redis_manager.subscribe(f"match:{match_id}:events")
        
        try:
            async for message in pubsub.listen():
                if await request.is_disconnected():
                    break
                if message["type"] == "message":
                    yield f"data: {message['data']}\n\n"
        finally:
            await pubsub.unsubscribe(f"match:{match_id}:events")
            await pubsub.aclose()
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )
```

**Testing:**
```bash
# 1. Create a test match
curl -X POST http://localhost:8000/api/v1/matches \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"courtId":"xxx","scheduledAt":"2026-03-23T10:00:00Z"}'

# 2. Trigger CV pipeline
curl -X POST http://localhost:8000/api/v1/cv/process-match \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"match_id":"MATCH_ID","stages":["ingestion","court_detection","ball_tracking"]}'

# 3. Connect SSE
curl -N http://localhost:8000/api/v1/stream-json?match_id=MATCH_ID
```

---

### FIX-003: Trigger CV Pipeline from Live Dashboard

**Issue:** CV-002 - Main CV pipeline never runs for live matches  
**File:** `frontend/src/components/LiveDashboard.tsx`, `backend/app/api/v1/routers/cv.py`  
**Effort:** 1 day  
**Priority:** P0  

**Current State:**
- Live dashboard never calls `POST /cv/process-match`
- CV pipeline only runs for uploaded videos (not live/YouTube)

**Changes Required:**

1. **Frontend - LiveDashboard.tsx** (add CV trigger)
```typescript
// Add to handlePositioningConfirm (from FIX-001)
const job = await api.processMatch(matchId, {
  stages: [
    "ingestion",
    "court_detection", 
    "ball_tracking",
    "player_tracking",
    "pose_estimation",
    "event_recognition",
    "analytics",
    "highlights"
  ],
  config: {
    target_fps: 30,
    enable_face_recognition: false,  // Can be enabled later
  }
});

// Poll for job completion
const pollJobStatus = async (jobId: string) => {
  const interval = setInterval(async () => {
    const status = await api.getJobStatus(jobId);
    
    if (status.status === "completed") {
      clearInterval(interval);
      // Show completion notification
      toast.success("Match analysis complete!");
    } else if (status.status === "failed") {
      clearInterval(interval);
      toast.error(`CV processing failed: ${status.error}`);
    }
    // Update progress UI
    setJobProgress(status.progress);
  }, 2000);
};

pollJobStatus(job.job_id);
```

2. **Backend - cv.py** (enable for all match types)
```python
@router.post("/process-match")
async def trigger_cv_pipeline(
    payload: CVProcessRequest, 
    current_user: CurrentUser, 
    db: DB
) -> dict:
    match = await db.match.find_unique(where={"id": payload.match_id})
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    
    # Check for existing job
    existing_job = await db.cvprocessingjob.find_first(
        where={"matchId": payload.match_id, "status": {"in": ["QUEUED", "RUNNING"]}}
    )
    if existing_job:
        raise HTTPException(status_code=409, detail="Job already running")
    
    # Create job record
    job = await db.cvprocessingjob.create(
        data={
            "matchId": payload.match_id,
            "status": "QUEUED",
            "config": payload.config,
        }
    )
    
    if CELERY_AVAILABLE:
        # Production: Use Celery
        from app.workers.tasks import process_cv_pipeline
        task = process_cv_pipeline.delay(
            match_id=payload.match_id,
            job_id=job.id,
            stages=payload.stages,
            config=payload.config,
        )
        await db.cvprocessingjob.update(
            where={"id": job.id},
            data={"celeryTaskId": task.id},
        )
        return {"job_id": job.id, "status": "queued", "task_id": task.id, "mode": "celery"}
    else:
        # Development: Use local runner
        from app.cv.local_runner import LocalCVRunner
        import asyncio
        asyncio.create_task(
            LocalCVRunner.process_match(
                match_id=payload.match_id,
                job_id=job.id,
                stages=payload.stages,
                config=payload.config,
            )
        )
        return {
            "job_id": job.id, 
            "status": "queued_locally", 
            "mode": "local",
        }
```

---

### FIX-004: Save Player-to-Tracking-ID Mapping

**Issue:** STATS-001 - Player statistics not attributed to members  
**File:** `backend/app/cv/stages/stage4_player_tracking.py`, `backend/app/api/v1/routers/matches.py`  
**Effort:** 1 day  
**Priority:** P0  

**Problem:**
- Stage 6 (Face Recognition) sets `memberId` on `PlayerTracking`
- Face recognition is disabled by default
- Player positioning step gives us the mapping, but it's never saved

**Solution:**

1. **Backend - NEW Endpoint** (already in FIX-001)
```python
# matches.py
@router.post("/matches/{match_id}/assign-players")
async def assign_players_to_match(
    match_id: str, 
    payload: dict[str, str],  # {"p0": "member_abc123", "p1": "member_def456"}
    db: DB
):
    """
    Save player-to-tracking-id mapping from frontend positioning step.
    
    This allows analytics to attribute statistics to specific members
    even when face recognition is disabled.
    """
    for tracking_slot, member_id in payload.items():
        tracking_id = int(tracking_slot.replace('p', ''))
        
        # Update ALL PlayerTracking rows for this tracking ID
        await db.playertracking.update_many(
            where={
                "matchId": match_id, 
                "trackingId": tracking_id
            },
            data={"memberId": member_id}
        )
        
        # Also create MatchPlayer record for relationship
        await db.matchplayer.create(
            data={
                "matchId": match_id,
                "memberId": member_id,
                "teamNumber": 1 if tracking_id < 2 else 2,
                "position": f"p{tracking_id}",
            }
        )
    
    return {"success": True, "assigned": len(payload)}
```

2. **Frontend - API Client** `padelApi.ts`
```typescript
export const assignPlayersToMatch = async (
  matchId: string, 
  mapping: Record<string, string>  // {"p0": "member_id", ...}
) => {
  const response = await apiFetch(
    `/matches/${matchId}/assign-players`,
    {
      method: 'POST',
      body: JSON.stringify(mapping),
    }
  );
  return response;
};
```

3. **Stage 8 Analytics** - Use the mapping
```python
# stage8_analytics.py - _save_statistics()
async def _save_statistics(self, player_stats):
    for track_id, stats in player_stats.items():
        # Try to resolve via PlayerTracking.memberId
        tracking_row = await db.playertracking.find_first(
            where={
                "matchId": self.match_id, 
                "trackingId": track_id,
                "memberId": {"not": None}
            }
        )
        
        if not tracking_row or not tracking_row.memberId:
            # FALLBACK: Try MatchPlayer table
            match_player = await db.matchplayer.find_first(
                where={
                    "matchId": self.match_id,
                    "position": f"p{track_id}"
                }
            )
            if match_player:
                member_id = match_player.memberId
            else:
                continue  # Skip - no member association
        
        # Create PlayerStatistics record
        await db.playerstatistics.create(
            data={
                "memberId": member_id,
                "matchId": self.match_id,
                "shotCount": stats.get("shot_count", 0),
                "maxSpeed": stats.get("max_speed", 0),
                "distance": stats.get("distance", 0),
                # ... other stats
            }
        )
```

---

### FIX-005: Normalize Ball Coordinates for Frontend

**Issue:** COORD-001 - Ball overlay appears in wrong position  
**File:** `backend/app/cv/stages/stage3_ball_tracking.py`, `backend/app/cv/stages/stage4_player_tracking.py`  
**Effort:** 0.5 days  
**Priority:** P0  

**Problem:**
- Stage 3 converts ball coordinates to world meters (0-10, 0-20)
- Frontend assumes percentage (0-100)
- Ball renders at 5% instead of 50%

**Solution:**

1. **Stage 3 - Normalize before publishing**
```python
# stage3_ball_tracking.py - After homography transform
if H is not None:
    pt = np.array([[[detection["x"], detection["y"]]]], dtype=np.float32)
    world_pt = cv2.perspectiveTransform(pt, H)[0][0]
    
    # Convert meters to percentage for frontend
    detection["x"] = float(world_pt[0] / 10.0 * 100)  # Meters → Percentage
    detection["y"] = float(world_pt[1] / 20.0 * 100)
    detection["world_x"] = float(world_pt[0])  # Keep meters for analytics
    detection["world_y"] = float(world_pt[1])
```

2. **Stage 4 - Same for players**
```python
# stage4_player_tracking.py - Before publishing
for p in frame_people:
    cx_pct = p["x"] / img.shape[1] * 100
    cy_pct = p["y"] / img.shape[0] * 100
    
    if H is not None:
        world_pt = cv2.perspectiveTransform(
            np.array([[[p["x"], p["y"]]]], dtype=np.float32), 
            H
        )[0][0]
        p["court_pos"] = [float(world_pt[0]), float(world_pt[1])]  # Meters
    else:
        p["court_pos"] = [cx_pct / 100 * 10, cy_pct / 100 * 20]  # Estimate
    
    # Normalize bbox to percentage
    p["bbox"] = [
        p["bbox"]["x1"] / img.shape[1] * 100,
        p["bbox"]["y1"] / img.shape[0] * 100,
        p["bbox"]["x2"] / img.shape[1] * 100,
        p["bbox"]["y2"] / img.shape[0] * 100,
    ]
```

---

## 🟡 P1 HIGH PRIORITY FIXES (Week 2)

### FIX-006: Connect Redis Pub/Sub to CV Pipeline

**Issue:** WS-002 - CV pipeline publishes to Redis but SSE doesn't subscribe  
**File:** `backend/app/cv/stages/stage3_ball_tracking.py`, `stage4_player_tracking.py`  
**Effort:** 1 day  
**Priority:** P1  

**Add Redis publishing to CV stages:**

```python
# stage3_ball_tracking.py - In _process_frames()
from app.core.redis_client import redis_manager
await redis_manager.connect()

# For each frame processed:
frame_data = {
    "type": "frame",
    "match_id": self.match_id,
    "frame_number": idx,
    "timestamp": timestamp_ms,
    "ball": detection,  # Already normalized to percentage
    "players": [],  # Will be filled by stage4
    "events": [],
}

# Publish to Redis for SSE streaming
await redis_manager.publish(
    f"live_tracking:{self.match_id}",
    frame_data
)
```

```python
# stage4_player_tracking.py - In _process_frames()
# After player detection:
frame_data = {
    "type": "frame",
    "match_id": self.match_id,
    "frame_number": idx,
    "players": frame_people,  # With normalized bbox
}

await redis_manager.publish(
    f"live_tracking:{self.match_id}",
    frame_data
)
```

```python
# stage7_event_recognition.py - When event detected
event_data = {
    "type": "event",
    "match_id": self.match_id,
    "event": event,  # Shot, rally, point
}

await redis_manager.publish(
    f"match:{self.match_id}:events",
    event_data
)
```

---

### FIX-007: Deep Merge for Metadata Updates

**Issue:** MATCH-002 - Metadata merge overwrites critical data  
**File:** `backend/app/api/v1/routers/matches.py`  
**Effort:** 0.5 days  
**Priority:** P1  

```python
# matches.py - Add helper function
def deep_merge(base: dict, override: dict) -> dict:
    """
    Deep merge two dictionaries.
    - Nested dicts are merged recursively
    - None values in override don't overwrite base
    - Lists are replaced, not merged
    """
    result = base.copy()
    for key, value in override.items():
        if value is None:
            continue  # Skip None values
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result

# In update_match():
if "metadata" in data and isinstance(data["metadata"], dict):
    existing = await db.match.find_unique(where={"id": match_id})
    if existing:
        raw = dict(existing).get("metadata", "{}")
        existing_meta = json.loads(raw) if isinstance(raw, str) else raw
        merged = deep_merge(existing_meta, data["metadata"])
        data["metadata"] = json.dumps(merged)
    else:
        data["metadata"] = json.dumps(data["metadata"])
```

---

### FIX-008: Call Career Stats API

**Issue:** STATS-002 - Frontend hardcodes zero statistics  
**File:** `frontend/src/api/padelApi.ts`  
**Effort:** 0.5 days  
**Priority:** P1  

```typescript
// padelApi.ts
export const getPlayer = async (id: string) => {
  const [member, stats] = await Promise.all([
    apiFetch<any>(`/members/${id}`),
    apiFetch<any>(`/members/${id}/career-stats`).catch(() => ({})),
  ]);
  
  return {
    ...transformMemberToPlayer(member),
    matchesPlayed: stats.matches_played || 0,
    wins: stats.wins || 0,
    losses: stats.losses || 0,
    totalShots: stats.total_shots || 0,
    groundstrokes: stats.groundstrokes || 0,
    lobs: stats.lobs || 0,
    smashes: stats.smashes || 0,
    volleys: stats.volleys || 0,
    maxSpeed: stats.max_speed || 0,
    avgDistance: stats.avg_distance || 0,
    winRate: stats.win_rate || 0,
  };
};

// Also update getPlayers() to fetch stats in batch
export const getPlayers = async (clubId: string) => {
  const members = await apiFetch<any>(`/clubs/${clubId}/members`);
  
  // Fetch stats for all players in parallel
  const statsPromises = members.data.map((m: any) =>
    apiFetch<any>(`/members/${m.id}/career-stats`).catch(() => ({}))
  );
  const statsArray = await Promise.all(statsPromises);
  
  return members.data.map((member: any, i: number) => ({
    ...transformMemberToPlayer(member),
    matchesPlayed: statsArray[i].matches_played || 0,
    // ... map other stats
  }));
};
```

---

## 🟣 P2 MEDIUM PRIORITY FIXES (Week 3)

### FIX-009: Add WebSocket Client for Real-Time Features

**Issue:** WS-001 - WebSocket endpoints exist but unused  
**File:** `frontend/src/components/LiveDashboard.tsx`  
**Effort:** 1.5 days  
**Priority:** P2  

```typescript
// LiveDashboard.tsx - Add WebSocket connection
const wsRef = useRef<WebSocket | null>(null);

useEffect(() => {
  if (liveMatchId && !liveMatchId.startsWith('local_')) {
    // Connect to WebSocket for binary tracking data
    wsRef.current = new WebSocket(
      `ws://localhost:8000/api/v1/ws/matches/${liveMatchId}/live-tracking`
    );
    wsRef.current.binaryType = 'arraybuffer';
    
    wsRef.current.onopen = () => {
      console.log('WebSocket connected');
    };
    
    wsRef.current.onmessage = (event) => {
      // Decode MessagePack binary data
      const data = msgpack.decode(new Uint8Array(event.data));
      
      // Update ball/player positions (high-frequency, no React state)
      if (data.ball) {
        currentBallPos.current = data.ball;
      }
      if (data.players) {
        currentPlayerPos.current = data.players;
      }
    };
    
    wsRef.current.onerror = (error) => {
      console.error('WebSocket error:', error);
    };
    
    wsRef.current.onclose = () => {
      console.log('WebSocket closed');
    };
  }
  
  return () => {
    wsRef.current?.close();
  };
}, [liveMatchId]);

// Also add video sync
const sendVideoSync = (action: 'play' | 'pause' | 'seek', positionMs?: number) => {
  const ws = wsRef.current;
  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({
      action,
      position_ms: positionMs,
      timestamp: Date.now(),
    }));
  }
};
```

---

### FIX-010: Enhanced Progress UI

**Issue:** UX-001 - No feedback during CV processing  
**File:** `frontend/src/components/LiveDashboard.tsx`  
**Effort:** 1 day  
**Priority:** P2  

```typescript
// LiveDashboard.tsx - Enhanced buffering UI
if (phase === "buffering") {
  const stages = [
    "Video Ingestion",
    "Court Detection", 
    "Ball Tracking",
    "Player Tracking",
    "Pose Estimation",
    "Event Recognition",
    "Analytics",
    "Highlights"
  ];
  
  const currentStageIndex = Math.floor((bufferProgress / 100) * stages.length);
  const etaSeconds = bufferTarget > 0 
    ? Math.round((bufferTarget - bufferFrames) / (videoFPS.current || 30))
    : null;
  
  return (
    <div className="min-h-screen bg-[#0d0d0d] text-white flex flex-col items-center justify-center p-8">
      <div className="w-full max-w-xl space-y-6">
        <h1 className="text-xl font-bold text-center">{matchDetails?.title || "Processing"}</h1>
        
        {/* Current Stage */}
        <div className="bg-[#161616] border border-[#393939] p-6 space-y-4">
          <div className="flex justify-between items-center">
            <span className="text-sm text-gray-400">Current Stage</span>
            <span className="text-sm font-bold text-[#0f62fe]">
              {stages[currentStageIndex] || "Initializing"}
            </span>
          </div>
          
          {/* Progress Bar */}
          <div className="space-y-2">
            <div className="flex justify-between text-xs text-gray-500">
              <span>Progress</span>
              <span className="text-[#0f62fe] font-bold">{bufferProgress}%</span>
            </div>
            <div className="h-3 bg-[#262626] rounded-full overflow-hidden">
              <div 
                className="h-full bg-gradient-to-r from-[#0f62fe] to-[#4589ff] transition-all duration-300"
                style={{ width: `${bufferProgress}%` }}
              />
            </div>
          </div>
          
          {/* Frame Counter */}
          {bufferTarget > 0 && (
            <div className="text-center text-xs text-gray-500">
              {bufferFrames} / {bufferTarget} frames
              {etaSeconds !== null && (
                <span className="ml-2 text-[#0f62fe]">
                  · ~{etaSeconds}s remaining
                </span>
              )}
            </div>
          )}
          
          {/* Stage Progress Indicators */}
          <div className="grid grid-cols-4 gap-2 pt-4">
            {stages.map((stage, i) => (
              <div 
                key={stage}
                className={`text-[10px] text-center p-2 rounded ${
                  i < currentStageIndex 
                    ? 'bg-green-600/20 text-green-400' 
                    : i === currentStageIndex
                    ? 'bg-[#0f62fe]/20 text-[#0f62fe] animate-pulse'
                    : 'bg-[#262626] text-gray-600'
                }`}
              >
                {stage}
              </div>
            ))}
          </div>
        </div>
        
        {/* Info */}
        <p className="text-xs text-gray-500 text-center">
          🎯 Analyzing ball trajectories, player positions, and shot events.
          This ensures accurate tracking synchronized with your video.
        </p>
      </div>
    </div>
  );
}
```

---

### FIX-011: Memory Cleanup for Frame Store

**Issue:** PERF-001 - Frame store memory leak  
**File:** `frontend/src/components/LiveDashboard.tsx`  
**Effort:** 0.5 days  
**Priority:** P2  

```typescript
// LiveDashboard.tsx - Add cleanup to SSE handler
const MAX_FRAMES = 300;  // Keep last 10 seconds at 30fps
const MAX_AGE_MS = 10000;

// In SSE onmessage handler:
if (d.frame_number !== undefined) {
  const payload: FramePayload = {
    frame_number: d.frame_number,
    timestamp: Date.now(),
    ball: d.ball ?? null,
    players: d.players ?? [],
    events: d.events ?? [],
  };
  
  // Store frame
  frameStore.current.set(payload.frame_number, payload);
  
  // Cleanup old frames (sliding window)
  const now = Date.now();
  const frameNumbers = Array.from(frameStore.current.keys());
  for (const frameNo of frameNumbers) {
    const frame = frameStore.current.get(frameNo)!;
    if (now - frame.timestamp > MAX_AGE_MS) {
      frameStore.current.delete(frameNo);
    }
  }
  
  // Also enforce max count
  if (frameStore.current.size > MAX_FRAMES) {
    const oldest = Array.from(frameStore.current.entries())
      .sort((a, b) => a[1].timestamp - b[1].timestamp)[0][0];
    frameStore.current.delete(oldest);
  }
  
  updateAnalytics(payload);
}
```

---

### FIX-012: Throttle React State Updates

**Issue:** PERF-002 - React state updates at 30fps causing jank  
**File:** `frontend/src/components/LiveDashboard.tsx`  
**Effort:** 0.5 days  
**Priority:** P2  

```typescript
// LiveDashboard.tsx - Throttle analytics updates
const lastAnalyticsUpdate = useRef<number>(0);
const analyticsRef = useRef({
  maxSpeed: 0,
  totalDist: 0,
  playerCards: [],
  shotLog: [],
});

const updateAnalytics = useCallback((payload: FramePayload) => {
  const now = Date.now();
  
  // Throttle to 5fps for React state (every 200ms)
  if (now - lastAnalyticsUpdate.current < 200) {
    // Update ref immediately (for render loop)
    if (payload.ball?.visible) {
      analyticsRef.current.maxSpeed = Math.max(
        analyticsRef.current.maxSpeed, 
        payload.ball.speed || 0
      );
    }
    return;
  }
  
  lastAnalyticsUpdate.current = now;
  
  // Batch React state updates
  setMaxSpeed(analyticsRef.current.maxSpeed);
  setTotalDist(analyticsRef.current.totalDist);
  
  // Update shot log
  payload.events?.forEach(evt => {
    if (evt.shot_type) {
      const playerIds = [players?.p1, players?.p2, players?.p3, players?.p4];
      const name = playerList?.find(pl => pl.id === playerIds[evt.player_id])?.name || `P${evt.player_id+1}`;
      
      analyticsRef.current.shotLog = [
        { type: evt.shot_type, player: name, ts: Date.now(), speed: evt.speed },
        ...analyticsRef.current.shotLog
      ].slice(0, 30);
    }
  });
  setShotLog(analyticsRef.current.shotLog);
}, [players, playerList]);

// Separate interval for slow updates (1fps)
useEffect(() => {
  const interval = setInterval(() => {
    // Update player cards at 1fps
    setPlayerCards(prev => prev.map((card, idx) => {
      // ... update logic
    }));
  }, 1000);
  return () => clearInterval(interval);
}, []);
```

---

## Testing Strategy

### Unit Tests
```bash
# Test CV stages
pytest backend/tests/test_cv_pipeline.py -v

# Test new endpoints
pytest backend/tests/test_matches_api.py -v
pytest backend/tests/test_sse.py -v
```

### Integration Tests
```bash
# Test full flow
python backend/tests/integration/test_live_match_flow.py

# Test Redis pub/sub
python backend/tests/integration/test_redis_streaming.py
```

### Manual Testing Checklist

**FIX-001 to FIX-005 (Week 1):**
- [ ] Create match before CV processing
- [ ] Player mapping saved to database
- [ ] CV pipeline triggered from dashboard
- [ ] SSE uses real match ID
- [ ] Ball overlay in correct position
- [ ] Player boxes aligned with video

**FIX-006 to FIX-008 (Week 2):**
- [ ] Redis pub/sub working
- [ ] CV data flows to SSE
- [ ] Metadata updates don't overwrite stats
- [ ] Player stats show real values
- [ ] Career stats loaded from API

**FIX-009 to FIX-012 (Week 3):**
- [ ] WebSocket connection established
- [ ] Progress UI shows stages
- [ ] No memory leak (long matches)
- [ ] UI smooth (no jank)

---

## Success Criteria

### Week 1 (P0 - Critical)
- ✅ Match created before CV processing
- ✅ CV pipeline runs for live matches
- ✅ SSE streams real data (not simulation)
- ✅ Player statistics attributed correctly
- ✅ Ball/player overlays in correct position

### Week 2 (P1 - High)
- ✅ Redis pub/sub connected
- ✅ Metadata merge works correctly
- ✅ Player stats show real values

### Week 3 (P2 - Medium)
- ✅ WebSocket client connected
- ✅ Enhanced progress UI
- ✅ No memory leaks
- ✅ Smooth UI performance

---

## Risk Mitigation

| Risk | Impact | Mitigation |
|------|--------|------------|
| Breaking existing CV pipeline | High | Test with sample video before deploying |
| Database migration issues | Medium | Backup database before schema changes |
| Frontend regression | Medium | Test all dashboard flows |
| Performance degradation | Low | Profile SSE endpoint under load |

---

**Ready to start implementation. Let's begin with FIX-001.**
