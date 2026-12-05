# PadelEngine — Full Bug & Issue Report
**Deep-dive re-analysis · Computer Vision · Backend API · Frontend UI/UX · State Management**
*March 2026 — Confidential*

---

## Severity Key

| Level | Meaning |
|---|---|
| 🔴 **CRITICAL** | Feature completely broken, silent data loss, or system unusable |
| 🟡 **HIGH** | Feature partially broken, wrong data shown, bad UX with no fallback |
| 🟣 **MEDIUM** | Cosmetic, edge-case, or UX-polish issue with a reasonable workaround |

---

## Summary

| Area | 🔴 Critical | 🟡 High | 🟣 Medium | Total |
|---|:---:|:---:|:---:|:---:|
| CV / Ball Tracking | 2 | 1 | 2 | **5** |
| CV / Player Tracking | 2 | 1 | 1 | **4** |
| Live Dashboard (SSE + Overlay) | 2 | 1 | 1 | **4** |
| Player Management (Add / Photo) | 2 | 2 | 1 | **5** |
| Court Management (Add / List) | 2 | 1 | 1 | **4** |
| Match Data (Persistence) | 2 | 1 | 1 | **4** |
| Upload Flow | 0 | 1 | 1 | **2** |
| **TOTAL** | **12** | **8** | **8** | **28** |

---

## 1. CV — Ball Tracking

---

### BUG-01 🔴 CRITICAL — `/stream-json` is a pure **simulation** — no real CV model is ever invoked

| | |
|---|---|
| **File** | `backend/app/api/v1/routers/sse.py` → `stream_json_analysis()` |
| **Router** | Mounted at prefix `""`, so final route is `GET /api/v1/stream-json` |

**Symptom**
The live dashboard connects successfully (no 404, no fallback warning), `isConnected` turns green, and ball/player overlays animate. But everything the frontend displays is completely fabricated — there is no model inference happening at all.

**Root Cause**
`sse.py` was supposed to connect to the CV pipeline and relay real frame data. Instead the entire `generate_frames()` coroutine is a NumPy math loop that produces sinusoidal ball positions and random shot events at 30 fps:

```python
ball_x = 50 + np.sin(t * 2) * 30 + np.cos(t * 3) * 15   # pure trig, no model
ball_y = 40 + np.cos(t * 2.5) * 25
if np.random.random() > 0.97:
    shot_types = ['forehand', 'backhand', 'lob', 'smash', 'volley']
    frame_data["events"] = [{"shot_type": np.random.choice(shot_types), ...}]
```

There is no call to `model_manager`, no frame reading, no `PipelineOrchestrator`. The CV pipeline (stages 1–9) only runs via `POST /api/v1/cv/process-match`, which is never triggered from the live dashboard.

**Fix**
Two valid approaches:

*Option A — Async pipeline relay:* After uploading the video, trigger `POST /api/v1/cv/process-match` and have `stream-json` subscribe to the Redis `live_tracking:{match_id}` channel that stages 3 and 4 already publish to:
```python
async for message in redis_manager.subscribe(f"live_tracking:{match_id}"):
    yield f"data: {json.dumps(message)}\n\n"
```

*Option B — In-process streaming:* Run the pipeline orchestrator inside `generate_frames()` and yield each frame result in real time. This is simpler for single-server deployments without Redis.

---

### BUG-02 🔴 CRITICAL — TrackNet model silently falls through to zero-state Kalman — 0 ball detections

| | |
|---|---|
| **File** | `backend/app/cv/stages/stage3_ball_tracking.py` → `_process_frames()` |
| **Related** | `backend/app/cv/models/model_manager.py` → `_load_model("tracknet_ball_detector")` |

**Symptom**
When the CV pipeline is triggered via `POST /cv/process-match`, `stage3` completes in milliseconds with `total_detections: 0`. The ball trajectory table is filled with `(x=0.0, y=0.0, visible=False)` for every frame.

**Root Cause**
`model_manager._load_model("tracknet_ball_detector")` loads from `settings.TRACKNET_WEIGHTS` which defaults to `"app/cv/models/weights/ball_detection/TrackNet_best.pt"` — a relative path that only resolves if the process is started from the project root. On most installs the path does not exist. `_load_model` catches the exception and returns `None`.

Back in `stage3._process_frames()`:
```python
model = model_manager.get_model("tracknet_ball_detector")
# If model is None, the `if model is not None and len(frame_buffer) == seq_len:` block
# is never entered. The else branch fires the Kalman predict() from zero state:
predicted = kalman.predict()  # returns [[0.0], [0.0]] — initial state
detection = {"x": float(predicted[0]), "y": float(predicted[1]), "visible": False}
```

Every single frame gets `x=0, y=0, visible=False`. The pandas interpolation later fills those zeros in, making it look like there is data.

**Fix**
```python
# In Settings / startup validation:
from pathlib import Path
weights = Path(settings.TRACKNET_WEIGHTS)
if not weights.is_absolute():
    weights = Path(__file__).parent.parent.parent / weights
assert weights.exists(), f"TRACKNET_WEIGHTS not found: {weights}"
```
Also add a `logger.error` + early return in `_process_frames` when `model is None` so CI logs make the failure obvious.

---

### BUG-03 🟡 HIGH — `BallKalmanFilter.predict()` called **before** `update()` ever runs — velocity state is always zero

| | |
|---|---|
| **File** | `backend/app/cv/utils/kalman_filter.py` + `stage3_ball_tracking.py` |

**Symptom**
Even when the model detects a ball, the speed values shown on the live dashboard are always near-zero (< 0.1 m/s) for the first several seconds of a match.

**Root Cause**
`BallKalmanFilter.__init__` sets `self._initialized = False`. In stage3, when the frame buffer is not yet full (`len(frame_buffer) < seq_len = 9`), the code falls into the `else` branch and calls `kalman.predict()` without ever calling `kalman.update()` first. Because `kf.x` starts at `np.zeros((4,1))`, `vx=0` and `vy=0`, so `get_speed()` returns 0 for the first 9 frames. The Kalman filter then diverges because `predict()` without a prior `update()` is meaningless — it just integrates zero velocity.

**Fix**
```python
# stage3_ball_tracking.py — guard the predict path:
if not kalman._initialized:
    detection = {"x": 0.0, "y": 0.0, "z": 0.0, "confidence": 0.0, "visible": False}
else:
    predicted = kalman.predict()
    detection = {"x": float(predicted[0]), "y": float(predicted[1]), ...}
```

---

### BUG-04 🟣 MEDIUM — Ball speed is in **pixels/frame** × 0.01 — not calibrated to real-world m/s

| | |
|---|---|
| **File** | `backend/app/cv/utils/kalman_filter.py` → `get_speed()` |

**Symptom**
Ball speed reads as 1–3 m/s in the UI (3.6–10.8 km/h) even for hard smashes that should show 100–200 km/h.

**Root Cause**
```python
return round(pixel_speed * fps * 0.01, 2)   # "1 pixel ≈ 0.01m"
```
This constant assumes 1 pixel = 1 cm, which is wrong. For a 1920-wide frame of a 10 m wide court, 1 pixel ≈ 0.0052 m. But more importantly, `stage3` already applies a homography transform to convert ball positions to world coordinates when `H is not None`. The velocity state `[vx, vy]` in the Kalman filter is still in pixel space. Once the homography is applied to position, the Kalman velocity becomes meaningless and the speed from `get_speed()` is inconsistent with the displayed position.

**Fix**
Compute speed from consecutive world-coordinate positions rather than from the Kalman velocity state:
```python
# In stage3, after homography transform:
if prev_world_pos is not None:
    dist = np.linalg.norm(world_pt - prev_world_pos)  # meters
    speed_ms = dist * fps  # m/s
prev_world_pos = world_pt
```

---

### BUG-05 🟣 MEDIUM — `court_data` is not passed to `AnalyticsStage` — world-coordinate distance is always in pixel units

| | |
|---|---|
| **File** | `backend/app/cv/pipeline_orchestrator.py` → `_run_stage("analytics")` |

**Symptom**
Player distance covered shows implausibly large values (e.g. 14 000 m in a 90-minute match) or implausibly small values depending on resolution. Calorie estimates are proportionally wrong.

**Root Cause**
`AnalyticsStage.__init__` accepts a `court_data` kwarg and uses it to convert pixel positions to world metres via the homography matrix. However `pipeline_orchestrator._run_stage("analytics")` does not pass `court_data`:

```python
stage = AnalyticsStage(
    self.match_id,
    ball_data=previous_results.get("ball_tracking", {}),
    player_data=previous_results.get("player_tracking", {}),
    event_data=previous_results.get("event_recognition", {}),
    config=self.config,
    # ← court_data is MISSING
)
```

So `self.court_data = {}`, `H = None`, and distance is computed as `pixel_distance * 0.01` — the same broken constant from BUG-04.

**Fix**
```python
stage = AnalyticsStage(
    self.match_id,
    ball_data=previous_results.get("ball_tracking", {}),
    player_data=previous_results.get("player_tracking", {}),
    event_data=previous_results.get("event_recognition", {}),
    court_data=previous_results.get("court_detection", {}),   # ← ADD THIS
    config=self.config,
)
```

---

## 2. CV — Player Tracking

---

### BUG-06 🔴 CRITICAL — DeepSORT is in `requirements.txt` but a nearest-neighbour stub runs instead — player IDs swap constantly

| | |
|---|---|
| **File** | `backend/app/cv/stages/stage4_player_tracking.py` → `_match_track()` |

**Symptom**
Player bounding box labels swap identities mid-rally. Heatmaps accumulate positions from multiple different players. Per-player shot counts in the analytics stage are mixed across players.

**Root Cause**
The comment in `_process_frames` says _"Simple nearest-neighbour matching (DeepSORT replacement stub)"_. The implementation:
1. Stores only the last known centroid per track ID — no velocity, no appearance embedding.
2. Has no track lifecycle (birth/death) — `active_tracks` grows indefinitely and is never pruned, so deleted tracks re-associate with new detections.
3. When two players are within `max_dist=80px` of each other's previous position (which happens constantly during rallies), IDs permanently swap.

`deep_sort_realtime` is listed in `requirements.txt` and exists in the venv, but is never imported or called.

**Fix**
```python
from deep_sort_realtime.deepsort_tracker import DeepSort
self.tracker = DeepSort(max_age=30, n_init=3, embedder="mobilenet")

# In _process_frames, replace the inner loop:
bbs = [[x1, y1, x2-x1, y2-y1, conf] for box in filtered_boxes for x1,y1,x2,y2 in [box.xyxy[0].tolist()] for conf in [float(box.conf[0])]]
tracks = self.tracker.update_tracks(bbs, frame=img)
for track in tracks:
    if not track.is_confirmed(): continue
    x1,y1,x2,y2 = track.to_ltrb()
    # use track.track_id as the stable ID
```

---

### BUG-07 🔴 CRITICAL — `PlayerStatistics` are never written for players whose `trackingId` has no `memberId` — all post-match stats are blank

| | |
|---|---|
| **File** | `backend/app/cv/stages/stage8_analytics.py` → `_save_statistics()` |

**Symptom**
After processing a match, the `/members/:id/career-stats` endpoint returns `matches_played: 0` for every player. The player profile page shows zero for every stat even when real CV data was processed.

**Root Cause**
`_save_statistics` iterates `player_stats` (keyed by `tracking_id` integer) and tries to resolve the `memberId` via:
```python
tracking_row = await db.playertracking.find_first(
    where={"matchId": self.match_id, "trackingId": track_id, "memberId": {"not": None}}
)
if not tracking_row or not tracking_row.memberId:
    continue   # ← silently skips
```

`memberId` is only set by Stage 6 (face recognition). Stage 6 is disabled by default (`ENABLE_FACE_RECOGNITION: bool = False` in `config.py`). So `memberId` is `None` for every row, every `continue` fires, and **zero** `PlayerStatistics` records are ever written for normal matches where face recognition is off.

**Fix**
The live dashboard's player assignment step (`PlayerPositioningStep`) gives us the mapping `{trackingId → memberId}` explicitly before the match starts. This mapping must be saved to `PlayerTracking` rows during or immediately after Stage 4. Add a pre-seeding step:

```python
# In stage4 _save_tracking, accept a player_map dict {track_position: member_id}
# and write memberId for the first confirmed track per position.
```

Alternatively, add an endpoint `POST /matches/{id}/assign-players` and call it from the dashboard after the positioning step.

---

### BUG-08 🟡 HIGH — Player `pos_3d` coordinates in the SSE stream are in metres but overlaid as percentages — positions appear wrong

| | |
|---|---|
| **File** | `backend/app/api/v1/routers/sse.py` (simulation) and `frontend/src/components/LiveDashboard.tsx` |

**Symptom**
Player bounding boxes drift to positions unrelated to actual player locations on screen (even with the simulated data). The frontend treats `pos_3d[0]` (which ranges from ~3 to ~12 metres in world coords) as a percentage, placing all players in the upper-left area.

**Root Cause**
`sse.py` generates `pos_3d` in approximate metre coordinates (5–15 m). The `bbox` values are also percentages (0–100). `LiveDashboard.tsx` uses `bbox` for the visible box overlay correctly, but then passes `pos_3d` directly to `PlayerHeatmap` and uses it as `[number, number]` without normalising to court dimensions.

In `PlayerHeatmap`, positions are rendered directly without mapping to the `[0,10] × [0,20]` court grid.

**Fix**
Normalise `pos_3d` to the court grid before storing in `positionHistory`:
```ts
const courtX = (player.pos_3d[0] / 10) * 100;  // 10m wide court → %
const courtY = (player.pos_3d[1] / 20) * 100;  // 20m long court → %
```

---

### BUG-09 🟣 MEDIUM — `active_tracks` in the stub is never cleared between matches — ghost tracks from previous matches interfere

| | |
|---|---|
| **File** | `backend/app/cv/stages/stage4_player_tracking.py` |

**Symptom**
When two matches are processed back-to-back in the same worker process, the second match's players get IDs starting from where the first match left off (e.g. ID 5, 6, 7, 8 instead of 1, 2, 3, 4). Early frames of the second match may associate to ghost tracks from the first.

**Root Cause**
`track_id_counter` and `active_tracks` are local to `_process_frames()` so they reset per call. However when DeepSORT is integrated (BUG-06 fix), `self.tracker` will be shared across calls if the stage is instantiated once and reused. Document this as a must-fix when integrating DeepSORT.

**Fix**
Instantiate `DeepSort` inside `_process_frames()`, not in `__init__`. This ensures a fresh tracker per match.

---

## 3. Live Dashboard — SSE & Overlay

---

### BUG-10 🔴 CRITICAL — Ball overlay coordinates are raw pixels from CV but treated as CSS percentages — ball appears off-screen

| | |
|---|---|
| **File** | `frontend/src/components/LiveDashboard.tsx` → CV overlay section |

**Symptom**
When real CV data eventually flows (after BUG-01 is fixed), the red ball dot and player bounding boxes appear either in the top-left corner or completely outside the `16:9` video container.

**Root Cause**
The overlay div positions the ball as:
```tsx
style={{ left: `${ballPosition.x}%`, top: `${ballPosition.y}%` }}
```
The CV pipeline outputs pixel coordinates (`x=342, y=219` in a 1920×1080 frame), not percentages. `342%` renders far to the right of the container. The simulated SSE data happens to use values in the 15–85 range (already percentage-like), which is why this bug is invisible with the current fake data.

**Fix**
```tsx
// In the onmessage handler, normalise immediately:
const videoEl = videoRef.current;
const W = videoEl?.videoWidth || 1920;
const H = videoEl?.videoHeight || 1080;
setBallPosition({
  x: (data.ball.x / W) * 100,
  y: (data.ball.y / H) * 100,
  speed: data.ball.speed,
});
```
For player bboxes, apply the same normalisation to all four `bbox` coordinates.

---

### BUG-11 🔴 CRITICAL — `handlePositioningConfirm` starts a fake buffer timer, not the real CV tracking — player map is discarded

| | |
|---|---|
| **File** | `frontend/src/components/LiveDashboard.tsx` → `handlePositioningConfirm()` |

**Symptom**
The player positioning step asks the user to place team markers on the court, but the resulting mapping is never used. The `map` parameter passed to `handlePositioningConfirm` is accepted and immediately ignored. The CV pipeline has no knowledge of which track ID maps to which registered player.

**Root Cause**
```ts
const handlePositioningConfirm = useCallback((map: any) => {
    console.log('✓ Player positioning confirmed');
    setShowPositioning(false);
    setIsBuffering(true);
    // ← map is never stored, never sent to backend
    // Fake 5-second buffer begins here
    const bufferInterval = setInterval(() => { ... }, 100);
}, []);
```
The player-to-position mapping is the critical input for Stage 6 to resolve `tracking_id → member_id`. Since it is discarded, statistics are never attributed to specific members (BUG-07 root cause).

**Fix**
Store the map and send it to the backend when the match is created:
```ts
const playerPositionMap = useRef<Record<string,string>>({});
const handlePositioningConfirm = useCallback((map: Record<string,string>) => {
    playerPositionMap.current = map;
    // POST to /matches/{matchId}/assign-players
    await api.assignPlayersToMatch(matchId, map);
    ...
}, []);
```

---

### BUG-12 🟡 HIGH — Video upload in ClubDashboard posts to `/api/v1/upload` which does not exist — correct route is `/upload-and-extract`

| | |
|---|---|
| **File** | `frontend/src/components/dashboard/ClubDashboard.tsx` → `uploadFile()` |
| **Backend** | `backend/app/api/v1/routers/uploads.py` — registered at `POST /upload-and-extract` |

**Symptom**
Uploading a video file shows progress to 100%, then `uploadState` becomes `'error'` with "Server rejected the upload." The match cannot be started with an uploaded file.

**Root Cause**
```ts
xhr.open('POST', `${CV_SERVER}/upload`);  // → /api/v1/upload — 404
```
The uploads router defines `POST /upload-and-extract`, not `POST /upload`. The route is mounted under prefix `""` in `router.py`, so the full path is `/api/v1/upload-and-extract`.

Also, `uploadFile()` uses a raw `XHR` without an `Authorization` header. When auth is enforced, this will return 401 silently.

**Fix**
```ts
xhr.open('POST', `${CV_SERVER}/upload-and-extract`);
xhr.setRequestHeader('Authorization', `Bearer ${getAuthToken()}`);
```
The response also contains `{ video: { filename }, calibration_frame: { base64 } }` — the handler should extract `data.video.filename` not `data.filename`.

---

### BUG-13 🟣 MEDIUM — Calibration points are collected in `CourtCalibration` but the homography is never computed on the frontend — points sent as empty array to backend

| | |
|---|---|
| **File** | `frontend/src/components/LiveDashboard.tsx` → `handleCalibrationComplete()` |
| **Related** | `frontend/src/components/CourtCalibration.tsx` |

**Symptom**
Court calibration asks the user to click 12 points. The `onComplete(newPoints)` callback fires with 12 `{x, y}` relative coordinate pairs. But `handleCalibrationComplete` logs them and discards them:
```ts
const handleCalibrationComplete = useCallback((points: any) => {
    console.log('✓ Court calibration complete');
    setCalibrated(true);
    setShowPositioning(true);
    // ← points are never sent anywhere
}, []);
```
The backend CV pipeline's homography comes from its own Stage 2 detection (which runs on extracted frames, not on click positions). However the `ClubManagement` calibration-save flow expects the frontend to POST these click points to `/calibrations`. In the current flow, this never happens.

**Fix**
After `handleCalibrationComplete`, save the calibration points:
```ts
await api.saveCalibration(`Match ${matchTitle}`, courtId, points);
```
This gives the CV pipeline a user-provided homography fallback for when its own detection fails.

---

## 4. Player Management

---

### BUG-14 🔴 CRITICAL — Photo upload URL is double-prefixed — always 404

| | |
|---|---|
| **File** | `frontend/src/api/padelApi.ts` → `uploadPlayerPhoto()` |

**Symptom**
Selecting a photo in the Add Player panel or on the Player Profile shows a preview but the upload fails. The player card shows a letter avatar. Console: `net::ERR_NAME_NOT_RESOLVED` or `404`.

**Root Cause**
```ts
const BASE       = 'http://localhost:8000/api/v1';
const MEDIA_BASE = 'http://localhost:8000';

// Resulting URL:
fetch(`${MEDIA_BASE}${BASE}/members/${id}/upload-face-photo`, ...)
//  = "http://localhost:8000http://localhost:8000/api/v1/members/…"  ← invalid
```

**Fix**
```ts
// Remove MEDIA_BASE from the upload URL entirely:
const res = await fetch(`${BASE}/members/${id}/upload-face-photo`, {
    method: 'POST', body: form, headers,
});
```

---

### BUG-15 🔴 CRITICAL — `createPlayer()` sends `clubId: 'default'` — Prisma FK constraint rejects every new player silently

| | |
|---|---|
| **File** | `frontend/src/api/padelApi.ts` → `createPlayer()` |

**Symptom**
Clicking "Register Player" shows the spinner, then the panel closes with no player added. No error is displayed (BUG-22). Console: `API POST /members failed (400)` or Prisma FK violation.

**Root Cause**
```ts
clubId: data.clubId || 'default',
```
`'default'` is not a UUID. `PlayersPage.handleAdd()` calls `addPlayer(draft)` where `draft` has no `clubId` field, so `data.clubId` is always `undefined` and `'default'` is always sent.

**Fix**
```ts
// PlayersPage.handleAdd():
const created = await addPlayer({ ...draft, clubId: club?.id ?? '' });

// padelApi.createPlayer():
if (!data.clubId) throw new Error('clubId required');
```

---

### BUG-16 🟡 HIGH — `uploadPlayerPhoto()` reads `data.photoUrl` — backend returns `data.url` — photo URL never stored after upload

| | |
|---|---|
| **File** | `frontend/src/api/padelApi.ts` → `uploadPlayerPhoto()` |

**Symptom**
Even after BUG-14 is fixed, the player card still shows a letter avatar. The upload succeeds (200) but the returned URL is not applied.

**Root Cause**
```ts
// Backend returns: { "url": "...", "member_id": "..." }
return data.photoUrl as string;   // undefined — wrong field name
```
Also, the return value in `PlayersPage.handleAdd()` is never captured:
```ts
await api.uploadPlayerPhoto(created.id, photoFile);
await refreshPlayers();  // full re-fetch instead of targeted update
```

**Fix**
```ts
// padelApi.ts:
return data.url as string;

// PlayersPage.handleAdd():
const photoUrl = await api.uploadPlayerPhoto(created.id, photoFile);
setPlayers(prev => prev.map(p => p.id === created.id ? { ...p, photoUrl } : p));
```

---

### BUG-17 🟡 HIGH — Player statistics are permanently zero — `transformMemberToPlayer` hardcodes all stats

| | |
|---|---|
| **File** | `frontend/src/api/padelApi.ts` → `transformMemberToPlayer()` |

**Symptom**
Every player card shows `0 Matches / 0 Shots / 0 Max km/h`. The radar chart in `PlayerProfile` shows all-zero axes. The win-rate ring always shows `0%`.

**Root Cause**
```ts
matchesPlayed: 0, wins: 0, totalShots: 0,
groundstrokes: 0, lobs: 0, smashes: 0,
maxSpeed: 0, avgDistance: 0,
```
These are hardcoded constants. The backend has a fully working `/members/:id/career-stats` endpoint that aggregates real `PlayerStatistics` rows, but it is never called by `getPlayers()` or `getPlayer()`.

**Fix**
```ts
export const getPlayer = async (id: string) => {
    const [member, stats] = await Promise.all([
        apiFetch<any>(`/members/${id}`),
        apiFetch<any>(`/members/${id}/career-stats`).catch(() => ({})),
    ]);
    return { ...transformMemberToPlayer(member), ...mapCareerStats(stats) };
};
```

---

### BUG-18 🟣 MEDIUM — Avatar colour is `Math.random()` on every API call — player colours flicker on each refresh

| | |
|---|---|
| **File** | `frontend/src/api/padelApi.ts` → `transformMemberToPlayer()` |

**Symptom**
Player card accent colours are different every time the page reloads or data refreshes. A player may have a blue accent in one view and red in another.

**Root Cause**
```ts
avatarColor: AVATAR_COLORS[Math.floor(Math.random() * AVATAR_COLORS.length)],
```
Called on every `transformMemberToPlayer` invocation. The colour is not persisted.

**Fix**
Derive a deterministic colour from the member ID:
```ts
avatarColor: AVATAR_COLORS[parseInt(member.id.slice(-2), 16) % AVATAR_COLORS.length],
```

---

## 5. Court Management

---

### BUG-19 🔴 CRITICAL — `addCourt()` calls `/api/v1/club/courts` — route does not exist, always 404

| | |
|---|---|
| **File** | `frontend/src/api/padelApi.ts` → `addCourt()` / `deleteCourt()` |
| **Backend** | `backend/app/api/v1/routers/courts.py` |

**Symptom**
Opening the Add Court modal, filling details, and clicking save produces a silent failure. No new court appears. Delete button also silently fails.

**Root Cause**
```ts
// Frontend calls:
POST  /api/v1/club/courts
DELETE /api/v1/club/courts/:id

// Backend defines (courts.py):
POST   /clubs/{club_id}/courts
DELETE /courts/{court_id}
```
`/club/courts` (singular, no ID) matches nothing. Additionally in `router.py`, `courts.router` is mounted with prefix `""` — meaning `courts.py`'s own `/clubs/{club_id}/courts` strings become the full path correctly, but the frontend never passes the `club_id` segment.

**Fix**
```ts
export const addCourt = (clubId: string, data: any) =>
    apiFetch<any>(`/clubs/${clubId}/courts`, { method: 'POST', body: JSON.stringify(data) });

export const deleteCourt = (courtId: string) =>
    apiFetch<void>(`/courts/${courtId}`, { method: 'DELETE' });

// In ClubManagement, pass club.id:
await api.addCourt(club.id, draft);
```

---

### BUG-20 🔴 CRITICAL — `getClub()` hardcodes `courts: []` — the court list is never fetched

| | |
|---|---|
| **File** | `frontend/src/api/padelApi.ts` → `getClub()` |

**Symptom**
The Court Setup section always says "No courts yet." even after courts are successfully added (when BUG-19 is fixed). Courts added in previous sessions never reappear.

**Root Cause**
```ts
return {
    id: club.id, name: club.name, ...
    courts: [],   // ← hardcoded, never fetched
    memberCount: 0,
};
```
The endpoint `GET /clubs/{club_id}/courts` exists and works but is never called from `getClub()`.

**Fix**
```ts
export const getClub = async () => {
    const clubs = await apiFetch<any[]>('/clubs');
    if (!clubs?.length) return null;
    const c = clubs[0];
    const courts = await apiFetch<any[]>(`/clubs/${c.id}/courts`).catch(() => []);
    return { ...mapClub(c), courts: courts.map(mapCourt) };
};
```

---

### BUG-21 🟡 HIGH — `handleSaveCalibration()` uses raw `fetch` to `localhost:8000/calibrations` — no `/api/v1` prefix, no auth header, fails silently

| | |
|---|---|
| **File** | `frontend/src/components/clubs/ClubManagement.tsx` → `handleSaveCalibration()` |

**Symptom**
Entering a calibration name and clicking "Save Current" clears the input field but adds nothing to the calibration table. No error is shown.

**Root Cause**
```ts
const res = await fetch(`${CV_SERVER}/calibrations`, {  // CV_SERVER = 'http://localhost:8000'
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    // ← no Authorization header
    // ← missing /api/v1 prefix
    body: JSON.stringify({ name: calibName, courtId: ..., points: [] }),
});
```
The correct path is `http://localhost:8000/api/v1/calibrations`. The missing `/api/v1` prefix means FastAPI returns a 404 from the root (there is no `/calibrations` route at root level).

**Fix**
```ts
const entry = await api.saveCalibration(calibName, calibCourtId || null, []);
setCalibrations(prev => [entry, ...prev]);
```

---

### BUG-22 🟣 MEDIUM — All `catch` blocks in modals are empty — every API failure is invisible to the user

| | |
|---|---|
| **File** | `ClubManagement.tsx` → `CourtModal.handleSave()`, `PlayersPage.tsx` → `handleAdd()`, `PlayerProfile.tsx` → `handleSave()` |

**Symptom**
When any API call fails (wrong path, auth error, network issue), the loading spinner stops and the UI silently returns to its previous state. Users click Save multiple times believing it is still loading.

**Root Cause**
```ts
// CourtModal:
catch (e) { console.error(e); }   // nothing shown to user

// PlayersPage:
catch (e) { console.error(e); }

// PlayerProfile:
catch (e) { console.error(e); }
```

**Fix**
Add a local `error` state to each interactive panel:
```tsx
const [error, setError] = useState<string | null>(null);
// In catch:
setError(e instanceof Error ? e.message : 'Unexpected error — please try again.');
// Render:
{error && <p className="text-red-400 text-sm mt-2 flex items-center gap-1"><AlertCircle className="w-4 h-4"/>{error}</p>}
```

---

## 6. Match Data Persistence

---

### BUG-23 🔴 CRITICAL — All matches are stored in `localStorage` with seed data — no backend sync

| | |
|---|---|
| **File** | `frontend/src/context/AppDataContext.tsx` |

**Symptom**
Match history always starts with the same hardcoded seed matches (`m1`, `m2`…). New matches vanish on browser refresh. The `MatchesPage` and `MatchDetail` display data that never came from a real game.

**Root Cause**
```ts
const INITIAL_MATCHES: Match[] = [
    { id: 'm1', date: '2026-03-08', ... }   // hardcoded seed
];
function loadMatches(): Match[] {
    try { const r = localStorage.getItem(MATCH_KEY); if (r) return JSON.parse(r); }
    catch { }
    return INITIAL_MATCHES;
}
```
`addMatch()` only writes to `localStorage`. The backend has a full matches API (`GET /clubs/{club_id}/matches`, `POST /clubs/{club_id}/matches`) but it is never called.

**Fix**
```ts
// Replace loadMatches() with:
const refreshMatches = useCallback(async () => {
    if (!club?.id) return;
    const res = await apiFetch<any>(`/clubs/${club.id}/matches`);
    setMatches((res.data || []).map(transformMatch));
}, [club]);

// Replace addMatch() with:
const addMatch = async (m: Omit<Match,'id'>): Promise<string> => {
    const created = await apiFetch<any>(`/clubs/${club!.id}/matches`, {
        method: 'POST', body: JSON.stringify(mapToBackendMatch(m))
    });
    setMatches(prev => [transformMatch(created), ...prev]);
    return created.id;
};
```

---

### BUG-24 🔴 CRITICAL — `MatchDetail` Shot Timeline uses `Math.random()` — timeline is fabricated every render

| | |
|---|---|
| **File** | `frontend/src/components/matches/MatchDetail.tsx` |

**Symptom**
The Shot Timeline section in a match detail shows different events each time you navigate to the page. The event types and timestamps are random, not from the match's `shotLog`.

**Root Cause**
```ts
const timeline = Array.from({ length: 12 }, (_, i) => ({
    ts: Math.round((i + 1) * (match.duration / 12)),
    type: ['Groundstroke', 'Lob (Globo)', 'Smash / Bandeja'][Math.floor(Math.random() * 3)],
    player: `P${Math.ceil(Math.random() * 4)}`,
}));
```
`match.shotLog` exists on the `Match` type and is populated by `LiveDashboard.handleSaveAndCleanup()`, but it is never used in `MatchDetail`.

**Fix**
```ts
const timeline = (match.shotLog || []).map(s => ({
    ts: Math.round(s.ts / 60000),  // ms → minutes
    type: s.type,
    player: s.player,
}));
```

---

### BUG-25 🟡 HIGH — `MatchCreate` schema requires `courtId` and `scheduledAt` — `addMatch()` sends neither — backend rejects all match creation

| | |
|---|---|
| **File** | `backend/app/api/v1/routers/matches.py` → `MatchCreate` schema |
| **Related** | `frontend/src/context/AppDataContext.tsx` → `addMatch()` |

**Symptom**
When BUG-23 is fixed and `addMatch()` calls the real API, every `POST /clubs/{club_id}/matches` will return `422 Unprocessable Entity` because `courtId` and `scheduledAt` are required fields that the frontend never provides.

**Root Cause**
```python
class MatchCreate(BaseModel):
    courtId: str          # required
    scheduledAt: datetime # required
    title: str | None = None
    ...
```
The frontend's `Match` type has no `courtId` (it stores `location: string` as a freeform text) and no `scheduledAt` (it uses `date: string` as a date-only string). The schemas are completely misaligned.

**Fix**
Either make `courtId` optional in the backend schema (with a fallback to first available court), or add court selection to the match setup flow in `ClubDashboard` (a court selector already exists there via `courtOptions` but the value is stored in `matchLocation` as display text, not as an ID).

---

### BUG-26 🟣 MEDIUM — `updateMatchScore` is local-only — score changes are never sent to the backend

| | |
|---|---|
| **File** | `frontend/src/context/AppDataContext.tsx` → `updateMatchScore()` |

**Symptom**
Live score updates made in `ScoreManager` during a match are reflected in the UI and saved to `localStorage`, but disappear after a refresh and are never reflected in backend analytics or match records.

**Root Cause**
```ts
const updateMatchScore = (id, s1, s2, sets) => {
    setMatches(prev => { const next = prev.map(...); saveMatches(next); return next; });
    // ← no API call
};
```

**Fix**
```ts
await apiFetch(`/matches/${id}`, { method: 'PUT', body: JSON.stringify({ score1: s1, score2: s2, sets }) });
```

---

## 7. Upload Flow

---

### BUG-27 🟡 HIGH — Video metadata is extracted **after** `cap.release()` — always returns 0 for duration, width, height

| | |
|---|---|
| **File** | `backend/app/api/v1/routers/uploads.py` → `upload_video_and_extract()` |

**Symptom**
The upload response contains `"duration": 0, "width": 0, "height": 0` for every uploaded video. The frontend cannot use these values to normalise overlay coordinates (BUG-10).

**Root Cause**
```python
cap = cv2.VideoCapture(str(file_path))
ret, frame = cap.read()
cap.release()   # ← released here

# Then tries to read properties from the released cap:
video_duration = cap.get(cv2.CAP_PROP_FRAME_COUNT) / cap.get(cv2.CAP_PROP_FPS) if cap.isOpened() else 0
video_width    = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) if cap.isOpened() else 0
```
After `cap.release()`, `cap.isOpened()` returns `False`, so all values fall to the `else 0` branch.

**Fix**
Read metadata **before** releasing:
```python
fps         = cap.get(cv2.CAP_PROP_FPS) or 30
frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
video_width  = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
video_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
video_duration = frame_count / fps if fps else 0

ret, frame = cap.read()
cap.release()
```

---

### BUG-28 🟣 MEDIUM — `ClubDashboard` reads `data.filename` from upload response — correct field is `data.video.filename`

| | |
|---|---|
| **File** | `frontend/src/components/dashboard/ClubDashboard.tsx` → `uploadFile()` XHR `onload` |

**Symptom**
Even if BUG-12 (wrong endpoint path) is fixed, `uploadedFilename` is set to `undefined`. The "Upload complete" message shows, but `canStartMatch` remains false and the Launch button stays disabled.

**Root Cause**
```ts
const data = JSON.parse(xhr.responseText);
setUploadedFilename(data.filename);   // undefined — response structure is { video: { filename } }
```
The `/upload-and-extract` endpoint returns `{ video: { filename, url, ... }, calibration_frame: { ... } }`.

**Fix**
```ts
setUploadedFilename(data.video.filename);
// Also use the calibration frame:
setCalibrationFrame(data.calibration_frame.base64);
```

---

## 8. Remediation Roadmap

| Phase | Severity | Issues | Est. Effort |
|---|---|---|---|
| **1 — Core CRUD** | 🔴 | BUG-14, BUG-15, BUG-19, BUG-20 — Fix photo URL, player creation, court API paths and court list fetch | 1–2 days |
| **2 — Real Data** | 🔴 | BUG-17, BUG-23, BUG-24 — Wire career-stats to profiles, move matches to API, fix timeline | 2–3 days |
| **3 — CV Pipeline** | 🔴 | BUG-01, BUG-02 — Connect SSE to real pipeline via Redis relay; fix TrackNet weights path | 2–3 days |
| **4 — Tracking Quality** | 🔴 | BUG-06, BUG-07, BUG-11 — Integrate DeepSORT, fix player stat attribution, save positioning map | 3–4 days |
| **5 — Upload & Overlay** | 🟡 | BUG-10, BUG-12, BUG-27, BUG-28 — Fix coordinate normalisation, upload route, metadata extraction | 1–2 days |
| **6 — High-priority UX** | 🟡 | BUG-03, BUG-05, BUG-08, BUG-16, BUG-21, BUG-22, BUG-25 — Kalman guard, court_data missing arg, pos_3d scale, photo URL field, auth calibration save, error states, schema alignment | 2–3 days |
| **7 — Polish** | 🟣 | BUG-04, BUG-09, BUG-13, BUG-18, BUG-26 — Speed units, tracker reset, calibration points, avatar colour, score sync | 1–2 days |

**Total estimated effort: 12–19 engineering days**

---

*End of Report · PadelEngine Full Bug & Issue Report · 28 issues across 7 areas · March 2026*