# 🎾 PadelEngine - Deep Technical Analysis: WebSocket & Data Flow

**Analysis Date:** March 23, 2026  
**Analyst:** Computer Vision Expert System  
**Scope:** Real-time tracking data flow, WebSocket infrastructure, Redis pub/sub integration  
**Status:** 🔴 **CRITICAL ISSUES FOUND**

---

## Executive Summary

### Current State Assessment

| Component | Status | Data Flow | Issues |
|-----------|--------|-----------|--------|
| **CV Pipeline (Stages 1-9)** | ✅ Working | Batch processing | No real-time streaming |
| **Redis Publishing** | ⚠️ Partial | Batch after completion | Wrong format, no frame-by-frame |
| **WebSocket Endpoints** | ✅ Implemented | Redis → WS | Not connected to CV pipeline |
| **SSE Endpoint** | ✅ Rewritten | Redis → SSE | No CV pipeline integration |
| **Frontend Connection** | ❌ Broken | Direct video | No WebSocket/SSE usage |

### Critical Finding

**The CV pipeline and WebSocket/SSE infrastructure are COMPLETELY DISCONNECTED.**

- ✅ CV stages publish to Redis **AFTER batch completion** (not frame-by-frame)
- ✅ WebSocket endpoints subscribe to Redis channels  
- ❌ **BUT:** Data format mismatch prevents proper streaming
- ❌ **BUT:** Frontend doesn't use WebSocket endpoints at all
- ❌ **BUT:** No real-time frame data during CV processing

---

## 1. 🔴 CRITICAL - Data Flow Architecture Broken

### Current Data Flow (BATCH MODE)

```
┌─────────────────────────────────────────────────────────────┐
│                    CV PIPELINE (Batch)                       │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  Stage 3: Ball Tracking                                      │
│    ├─ Process ALL frames (e.g., 900 frames @ 30fps = 30s)   │
│    ├─ Store in memory: trajectories[]                        │
│    ├─ Apply InpaintNet imputation                            │
│    └─ AFTER COMPLETION:                                      │
│       ├─ Save to DB (BallTrajectory table)                  │
│       └─ Publish to Redis: live_tracking:{match_id}         │
│          (BATCH format: {type: "ball_tracking", frames[]})  │
│                                                              │
│  Stage 4: Player Tracking                                    │
│    ├─ Process ALL frames                                     │
│    └─ AFTER COMPLETION:                                      │
│       ├─ Save to DB (PlayerTracking table)                  │
│       └─ Publish to Redis: live_tracking:{match_id}         │
│          (BATCH format: {type: "player_tracking", frame{}}) │
│                                                              │
│  Stage 7: Event Recognition                                  │
│    └─ AFTER COMPLETION:                                      │
│       └─ Publish to Redis: match:{id}:events               │
│          (BATCH format: {type: "match_event", ...})         │
│                                                              │
└─────────────────────────────────────────────────────────────┘
                            ↓
                    Redis Pub/Sub
                            ↓
┌─────────────────────────────────────────────────────────────┐
│                  WebSocket/SSE Endpoints                     │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  /ws/matches/{id}/live-tracking                              │
│    ├─ Subscribes to: live_tracking:{match_id}               │
│    ├─ Receives: BATCH data {type: "ball_tracking", ...}     │
│    └─ Sends to client: MessagePack binary                   │
│                                                              │
│  /ws/matches/{id}/events                                     │
│    ├─ Subscribes to: match:{id}:events                      │
│    └─ Sends to client: JSON events                          │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

### Problem Analysis

**Issue 1: Batch vs. Frame-by-Frame**

Current Redis publish (Stage 3):
```python
# stage3_ball_tracking.py - Line 273
# AFTER processing ALL frames:
await redis_manager.publish(
    f"live_tracking:{self.match_id}",
    {
        "type": "ball_tracking",
        "match_id": self.match_id,
        "frames": chunk,  # ← BATCH of 10 frames at once
    }
)
```

Expected for real-time:
```python
# SHOULD publish EVERY frame during processing:
for idx, frame_path in enumerate(frame_files):
    # ... process frame ...
    await redis_manager.publish(
        f"live_tracking:{self.match_id}",
        {
            "type": "frame",
            "frame_number": idx,
            "timestamp": timestamp_ms,
            "ball": detection,
            "players": [],  # From stage 4
        }
    )
```

**Impact:**
- Frontend receives **one burst** of data after 30-90 seconds
- No real-time tracking during video playback
- WebSocket connection sits idle during CV processing

---

**Issue 2: Data Format Mismatch**

WebSocket expects (per frame):
```json
{
  "match_id": "xxx",
  "frame_number": 123,
  "timestamp": 1710876543210,
  "ball": {"x": 45.2, "y": 38.7, "speed": 42.5, "visible": true},
  "players": [
    {"id": 0, "bbox": [12.5, 25.3, 18.2, 45.6], "tracking_id": "p0"}
  ],
  "events": [{"type": "shot", "shot_type": "forehand"}]
}
```

But receives (batch):
```json
{
  "type": "ball_tracking",
  "match_id": "xxx",
  "frames": [
    {"frameNumber": 1, "x": 45.2, "y": 38.7, ...},
    {"frameNumber": 2, "x": 45.5, "y": 38.9, ...},
    ... 10 frames total
  ]
}
```

**Impact:**
- `ws_live_tracking` handler tries to send batch as-is
- Frontend can't render - format doesn't match overlay expectations
- Ball/player positions never appear on screen

---

**Issue 3: No Frame Synchronization**

Stage 3 publishes ball data, Stage 4 publishes player data **separately**:

```python
# Stage 3 (line 273):
await redis_manager.publish(f"live_tracking:{match_id}", {
    "type": "ball_tracking",
    "frames": chunk,  # Ball positions only
})

# Stage 4 (line 171):
await redis_manager.publish(f"live_tracking:{match_id}", {
    "type": "player_tracking", 
    "frame": frame_data,  # Player positions only
})
```

**Impact:**
- WebSocket receives ball and player data in **separate messages**
- No way to synchronize ball+players for same frame
- Overlay renders ball and players at different times

---

## 2. 🔴 CRITICAL - Frontend Not Using WebSocket

### Current Frontend Code

**File:** `frontend/src/components/LiveDashboard.tsx`

```typescript
// Line 314 - ONLY uses EventSource (SSE)
const openSSE = useCallback((src: string, cards: PlayerCardData[], matchId?: string) => {
  const url = matchId 
    ? `${SSE_URL}?match_id=${matchId}`
    : `${SSE_URL}?url=${encodeURIComponent(src)}`;
  
  const es = new EventSource(url);  // ← SSE, NOT WebSocket
  esRef.current = es;
  
  es.onmessage = (ev) => {
    // Process SSE messages
  };
};
```

**Missing WebSocket Code:**

```typescript
// ❌ NOWHERE in LiveDashboard.tsx:
const ws = new WebSocket(`ws://localhost:8000/api/v1/ws/matches/${matchId}/live-tracking`);
```

### Why This Matters

| Feature | SSE (Current) | WebSocket (Missing) |
|---------|---------------|---------------------|
| Bi-directional | ❌ No | ✅ Yes |
| Binary data | ❌ Text only | ✅ MessagePack |
| Latency | ~100ms | ~20ms |
| Frame sync | ❌ Separate messages | ✅ Single payload |
| Multi-client sync | ❌ No | ✅ Yes |

---

## 3. 🔴 CRITICAL - Redis Publishing Issues

### Issue: Wrong Channel Names

**CV Pipeline publishes to:**
```python
# stage3_ball_tracking.py line 274
f"live_tracking:{self.match_id}"

# stage4_player_tracking.py line 168
f"live_tracking:{self.match_id}"

# stage7_event_recognition.py line 152
f"match:{self.match_id}:events"
```

**WebSocket subscribes to:**
```python
# websockets.py line 22
f"live_tracking:{match_id}"  # ✅ Matches

# websockets.py line 41
f"match:{match_id}:events"  # ✅ Matches
```

**BUT - Data format is wrong** (see Issue 2 above)

---

### Issue: No Ball+Player Fusion

**Current:** Separate publishes for ball and players

**Required:** Single fused message per frame:

```python
# SHOULD BE (in orchestrator, after each stage completes a frame):
fused_frame = {
    "type": "frame",
    "match_id": self.match_id,
    "frame_number": idx,
    "timestamp": timestamp_ms,
    "ball": ball_result,      # From stage 3
    "players": player_result, # From stage 4
    "events": event_result,   # From stage 7
}
await redis_manager.publish(f"live_tracking:{self.match_id}", fused_frame)
```

---

## 4. 🟡 HIGH - CV Pipeline Architecture Issues

### Issue: Batch Processing Prevents Real-Time

**Current Flow:**
```python
# stage3_ball_tracking.py
def _process_frames(self, frames_path: str) -> dict:
    trajectories = []
    
    # Process ALL frames first
    for idx, frame_path in enumerate(frame_files):
        # ... detect ball ...
        trajectories.append(detection)
    
    # Apply InpaintNet to ALL frames
    df = pd.DataFrame(trajectories)
    # ... batch imputation ...
    
    # THEN publish to Redis
    await redis_manager.publish(..., {"frames": trajectories})
    return {"trajectories": trajectories}
```

**Problem:** 
- 900 frames @ 30fps = **30 seconds of video**
- CV processing takes ~2-5 minutes (depending on GPU)
- **Zero data** sent to frontend during this time
- User sees nothing until entire pipeline completes

**Required: Stream Processing**

```python
async def run(self) -> dict:
    frames_path = self.ingestion_data.get("frames_path")
    
    # Connect to Redis at START
    await redis_manager.connect()
    
    # Process frame-by-frame with immediate publish
    for idx, frame_path in enumerate(frames):
        detection = self._process_single_frame(frame_path)
        
        # Publish IMMEDIATELY after each frame
        await redis_manager.publish(
            f"live_tracking:{self.match_id}",
            {
                "type": "frame",
                "frame_number": idx,
                "ball": detection,
            }
        )
        
        # Yield to allow other tasks (prevents blocking)
        if idx % 10 == 0:
            await asyncio.sleep(0)
```

---

### Issue: No Backpressure Handling

**Current:**
```python
# Publishes as fast as CPU/GPU allows
for i in range(0, len(batch), 10):
    await redis_manager.publish(...)  # No rate limit!
```

**Problem:**
- Redis pub/sub can overwhelm subscribers
- WebSocket clients may not keep up
- Memory buildup in Redis buffers

**Required: Rate Limiting**

```python
# Limit to 30fps (33ms per frame)
last_publish = 0
for idx, frame in enumerate(frames):
    now = time.monotonic()
    if now - last_publish < 0.033:  # 33ms
        continue  # Skip this frame - too fast
    
    await redis_manager.publish(...)
    last_publish = now
```

---

## 5. 🟡 HIGH - Data Analysis Issues

### Issue: Coordinate System Inconsistency

**Stage 3 (Ball Tracking):**
```python
# After homography transform (line 163-171):
detection["world_x"] = float(world_pt[0])  # Meters (0-10)
detection["world_y"] = float(world_pt[1])  # Meters (0-20)
detection["x"] = float(world_pt[0] / 10.0 * 100)  # Percentage (0-100)
detection["y"] = float(world_pt[1] / 20.0 * 100)  # Percentage (0-100)
```

**Stage 4 (Player Tracking):**
```python
# Line 90-97:
frame_people.append({
    "x": float(cx),  # ← PIXELS!
    "y": float(cy),  # ← PIXELS!
    "bounding_box": {"x1": float(x1), ...},  # ← PIXELS!
})
```

**Problem:**
- Ball coordinates: **Percentage (0-100)**
- Player coordinates: **Pixels (0-1920, 0-1080)**
- Frontend expects both in percentage

**Fix Required:**

```python
# stage4_player_tracking.py - Normalize to percentage
frame_people.append({
    "x": float(cx / img.shape[1] * 100),  # Percentage
    "y": float(cy / img.shape[0] * 100),  # Percentage
    "bbox": [
        float(x1 / img.shape[1] * 100),
        float(y1 / img.shape[0] * 100),
        float(x2 / img.shape[1] * 100),
        float(y2 / img.shape[0] * 100),
    ],
})
```

---

### Issue: Missing Speed Calculation

**Stage 3** calculates speed:
```python
# Line 189:
"speed": kalman.get_speed(fps),
```

**BUT** speed is in **pixels/frame**, not m/s:

```python
# kalman_filter.py - get_speed()
pixel_speed = np.sqrt(vx**2 + vy**2)
return round(pixel_speed * fps * 0.01, 2)  # ← Wrong constant!
```

**Problem:**
- `0.01` assumes 1 pixel = 1cm (wrong)
- Should use homography for real-world speed

**Fix:**
```python
# stage3_ball_tracking.py - After homography:
if prev_world_pos is not None:
    dist_m = np.linalg.norm(world_pt - prev_world_pos)  # Meters
    speed_ms = dist_m * fps  # m/s
    speed_kmh = speed_ms * 3.6  # km/h
    detection["speed"] = float(speed_kmh)
prev_world_pos = world_pt
```

---

### Issue: Event Detection Not Using Real Data

**Stage 7 Event Recognition:**

```python
# Line 60-68:
ctx = {
    "stroke": stroke_info["stroke_type"] if stroke_info else None,
    "ball_z": traj.get("z", 0),
    "ball_height": traj.get("z", 0),
    "is_bounce": self._is_bounce(trajectories, frame),
    "zone": self._get_court_zone(traj.get("x", 0), traj.get("y", 0)),
    "near_net": abs(traj.get("y", 0) - 10.0) < 1.5,
}
```

**Problem:**
- `zone` uses `traj.get("x", 0)` which is now **percentage (0-100)**
- But `_get_court_zone` expects **meters (0-10)**:

```python
# Line 101-109:
def _get_court_zone(self, x: float, y: float) -> str:
    if y < 3.0:  # ← Expects meters!
        return "service_box"
    if y > 17.0:  # ← Expects meters!
        return "back_wall"
```

**Impact:**
- Zone classification always wrong
- Event rules fire incorrectly
- Shot detection broken

**Fix:**
```python
# Use world coordinates (meters) for zone detection:
"zone": self._get_court_zone(
    traj.get("world_x", traj["x"] / 100 * 10),
    traj.get("world_y", traj["y"] / 100 * 20)
),
```

---

## 6. 🔴 CRITICAL - WebSocket Manager Issues

### Issue: Binary Format Mismatch

**WebSocket Manager sends MessagePack:**
```python
# websocket_manager.py line 66:
if binary and payload:
    await ws.send_bytes(msgpack.packb(data, use_bin_type=True))
```

**But data is already JSON:**
```python
# websockets.py line 27:
data = __import__("json").loads(message["data"])
await ws_manager.send_personal(websocket, data, binary=True)
```

**Problem:**
- Double encoding: JSON → MessagePack
- Frontend would need to: MessagePack decode → JSON parse
- Adds unnecessary CPU overhead

**Fix:**
```python
# Option A: Send JSON directly
await websocket.send_json(data)

# Option B: Keep MessagePack but encode raw Redis message
raw_data = message["data"]  # Already JSON string from Redis
await websocket.send_text(raw_data)
```

---

### Issue: No Connection Health Check

**Current:**
```python
# websocket_manager.py
async def connect(self, websocket, match_id, channel):
    await websocket.accept()
    self._rooms[match_id][channel].append(websocket)
    # ← No ping/pong, no heartbeat
```

**Problem:**
- Dead connections not detected
- Memory leak from zombie connections
- Broadcasts waste bandwidth on dead sockets

**Fix:**
```python
async def connect(self, websocket, match_id, channel):
    await websocket.accept()
    
    # Start heartbeat
    async def heartbeat():
        while True:
            try:
                await asyncio.wait_for(
                    websocket.send_json({"type": "ping"}),
                    timeout=10.0
                )
                await asyncio.sleep(30)  # Ping every 30s
            except Exception:
                await self.disconnect(websocket, match_id, channel)
                break
    
    asyncio.create_task(heartbeat())
```

---

## 7. 🟡 HIGH - SSE Endpoint Issues

### Issue: Legacy Mode Still Present

**File:** `backend/app/api/v1/routers/sse.py`

```python
# Line 54-59:
elif url:
    logger.warning("SSE legacy mode used...")
    return await _stream_legacy_local(request, url)
```

**Problem:**
- Legacy mode runs **separate CV processing**
- Duplicates work (SSE does its own detection)
- Bypasses main pipeline (stages 1-9)
- Data never persisted to DB

**Fix:**
- Remove legacy mode entirely
- Require `match_id` parameter
- Force use of main CV pipeline

---

### Issue: No Error Recovery

**Current:**
```python
# sse.py line 85-95:
async for message in pubsub.listen():
    if await request.is_disconnected():
        break
    # ... yield message ...
```

**Problem:**
- If Redis disconnects, SSE stream dies silently
- No reconnection logic
- Frontend shows "connecting..." forever

**Fix:**
```python
async def generate():
    while True:
        try:
            pubsub = await redis_manager.subscribe(channel)
            async for message in pubsub.listen():
                # ... yield ...
        except Exception as exc:
            logger.error(f"Redis error: {exc}")
            yield f"data: {json.dumps({'type': 'error', 'message': 'Reconnecting...'})}\n\n"
            await asyncio.sleep(5)  # Wait before reconnect
```

---

## 8. Summary & Recommendations

### Critical Fixes (P0 - Block Production)

| # | Issue | Impact | Fix Effort |
|---|-------|--------|------------|
| 1 | CV pipeline publishes batch, not frame-by-frame | No real-time tracking | 2 days |
| 2 | Data format mismatch (batch vs per-frame) | WebSocket can't render | 1 day |
| 3 | Ball+player data in separate messages | Overlay sync impossible | 1 day |
| 4 | Frontend doesn't use WebSocket | No real-time features | 1 day |
| 5 | Coordinate system mismatch (pixels vs %) | Wrong overlay positions | 0.5 days |

### High Priority (P1 - Data Quality)

| # | Issue | Impact | Fix Effort |
|---|-------|--------|------------|
| 6 | Speed calculation in pixels/frame | Wrong ball speed | 0.5 days |
| 7 | Event detection uses wrong coordinates | Broken shot detection | 0.5 days |
| 8 | No rate limiting on Redis publish | Potential overload | 0.5 days |
| 9 | WebSocket binary format double-encoding | CPU waste | 0.25 days |

### Medium Priority (P2 - Polish)

| # | Issue | Impact | Fix Effort |
|---|-------|--------|------------|
| 10 | No WebSocket heartbeat | Zombie connections | 0.5 days |
| 11 | SSE no error recovery | Silent failures | 0.5 days |
| 12 | Legacy SSE mode present | Code duplication | 0.25 days |

---

## Recommended Fix Order

### Week 1: Real-Time Data Flow
1. **FIX-1:** Change CV stages to publish frame-by-frame (not batch)
2. **FIX-2:** Fuse ball+player data into single message
3. **FIX-3:** Fix data format to match frontend expectations
4. **FIX-4:** Add WebSocket client to LiveDashboard

### Week 2: Data Quality
5. **FIX-5:** Normalize all coordinates to percentage
6. **FIX-6:** Fix speed calculation using world coordinates
7. **FIX-7:** Fix event detection zone classification
8. **FIX-8:** Add rate limiting to Redis publish

### Week 3: Polish
9. **FIX-9:** Remove legacy SSE mode
10. **FIX-10:** Add WebSocket heartbeat
11. **FIX-11:** Add SSE error recovery
12. **FIX-12:** Fix binary encoding

---

## Architecture Diagram (After Fixes)

```
┌─────────────────────────────────────────────────────────────┐
│                    CV PIPELINE (Streaming)                   │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  For each frame (real-time, 30fps):                         │
│    1. Stage 3 detects ball → detection                      │
│    2. Stage 4 detects players → players[]                   │
│    3. Stage 7 checks for events → events[]                  │
│    4. FUSE into single payload:                             │
│       {                                                     │
│         "type": "frame",                                    │
│         "frame_number": 123,                                │
│         "ball": {x: 45.2, y: 38.7, speed: 85.3},           │
│         "players": [{bbox: [...], id: "p0"}],              │
│         "events": [{type: "forehand"}]                      │
│       }                                                     │
│    5. Publish to Redis: live_tracking:{match_id}            │
│    6. Rate limit: max 30 messages/second                    │
│                                                              │
└─────────────────────────────────────────────────────────────┘
                            ↓
                    Redis Pub/Sub
                            ↓
┌─────────────────────────────────────────────────────────────┐
│              WebSocket + SSE Endpoints                       │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  /ws/matches/{id}/live-tracking                              │
│    ├─ Subscribes: live_tracking:{id}                        │
│    ├─ Receives: Per-frame fused data                        │
│    └─ Sends: MessagePack binary to client                   │
│                                                              │
│  /api/v1/stream-json?match_id={id}                          │
│    ├─ Subscribes: live_tracking:{id}                        │
│    └─ Sends: SSE text stream to client                      │
│                                                              │
└─────────────────────────────────────────────────────────────┘
                            ↓
┌─────────────────────────────────────────────────────────────┐
│                      Frontend                                │
├─────────────────────────────────────────────────────────────┤
│                                                              │
│  LiveDashboard.tsx                                           │
│    ├─ Connects WebSocket for ball/player tracking           │
│    ├─ Connects SSE for events/analytics                     │
│    ├─ Renders canvas overlay at 30fps                       │
│    └─ Syncs with video.currentTime                          │
│                                                              │
└─────────────────────────────────────────────────────────────┘
```

---

**Analysis Complete.**

**Expert Signature:**  
*Senior Computer Vision Engineer & Real-Time Systems Architect*  
*March 23, 2026*
