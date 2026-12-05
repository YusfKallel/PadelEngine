# PadelEngine — Full Production Readiness Implementation Plan

## Goal

Fix all 18 confirmed bugs, implement the 10 highest-priority CV pipeline improvements from the CV analysis, and upgrade the UI to be production-quality. The result will be a fully connected, end-to-end working application where: real data comes from the backend, CV pipeline output drives the live dashboard, player statistics are populated from actual match processing, and all CRUD operations persist correctly.

---

> [!IMPORTANT]
> **Execution order matters.** Phase 1–2 fix the data layer. Phase 3–4 fix the live UI. Phase 5 fixes the CV pipeline. Each phase should be fully completed and tested before moving to the next.

---

## Proposed Changes

### Phase 1 — Critical CRUD & API Fixes

---

#### [MODIFY] [padelApi.ts](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/api/padelApi.ts)

**BUG-09 + BUG-11 — Photo upload double URL + wrong field**
```diff
- const res = await fetch(`${MEDIA_BASE}${BASE}/members/${id}/upload-face-photo`, {
+ const res = await fetch(`${BASE}/members/${id}/upload-face-photo`, {
...
- return data.photoUrl as string;
+ return data.url as string;
```

**BUG-10 — [createPlayer()](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/api/padelApi.ts#113-131) sends `'default'` as `clubId`**
```diff
- clubId: data.clubId || 'default',
+ clubId: data.clubId,
```
Add guard: throw `Error('clubId is required')` if `!data.clubId`.

**BUG-12 — Deterministic avatar color**
```diff
- avatarColor: AVATAR_COLORS[Math.floor(Math.random() * AVATAR_COLORS.length)],
+ avatarColor: AVATAR_COLORS[parseInt(member.id.slice(-2), 16) % AVATAR_COLORS.length],
```

**BUG-13 — Court API paths**
```diff
- export const addCourt = (data) => apiFetch('/club/courts', ...)
+ export const addCourt = (clubId: string, data) => apiFetch(`/clubs/${clubId}/courts`, ...)
- export const deleteCourt = (id) => apiFetch(`/club/courts/${id}`, ...)
+ export const deleteCourt = (id: string) => apiFetch(`/courts/${id}`, ...)
- export const updateCourt = (id, data) => apiFetch(`/club/courts/${id}`, ...)
+ export const updateCourt = (id: string, data) => apiFetch(`/courts/${id}`, ...)
```

**BUG-14 — [getClub()](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/api/padelApi.ts#58-77) never fetches courts**
```diff
- courts: [],
+ const courts = await apiFetch<any[]>(`/clubs/${club.id}/courts`).catch(() => []);
+ courts: courts.map(transformCourt),
```
Add `transformCourt(c)` helper that maps backend [Court](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#28-36) fields to frontend [Court](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#28-36) type.

**BUG-16 — [putClub()](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/api/padelApi.ts#78-80) sends without ID**
```diff
- export const putClub = (data) => apiFetch('/clubs', { method: 'PUT', ... })
+ export const putClub = (clubId: string, data) => apiFetch(`/clubs/${clubId}`, { method: 'PUT', ... })
```

**BUG-06 — Wire career stats into [getPlayers()](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/api/padelApi.ts#107-112)**
```diff
- return Array.isArray(members) ? members.map(transformMemberToPlayer) : [];
+ return Promise.all(
+   members.map(async (m: any) => {
+     const stats = await apiFetch<any>(`/members/${m.id}/career-stats`).catch(() => ({}));
+     return { ...transformMemberToPlayer(m), ...mapCareerStats(stats) };
+   })
+ );
```
Add `mapCareerStats(s)` helper to map `matches_played`, `total_shots_hit`, `total_winners`, `avg_performance_score` → PlayerProfile fields.

**BUG-18 — Calibration save uses raw fetch**
```diff
- fetch('http://localhost:8000/calibrations', ...)
+ api.saveCalibration(calibName, calibCourtId || null, [])
```

**Add match API functions**
```ts
export const getMatches = (clubId: string) => apiFetch<any[]>(`/clubs/${clubId}/matches`);
export const createMatch = (clubId: string, data: any) =>
  apiFetch<any>(`/clubs/${clubId}/matches`, { method: 'POST', body: JSON.stringify(data) });
export const updateMatch = (matchId: string, data: any) =>
  apiFetch<any>(`/matches/${matchId}`, { method: 'PUT', body: JSON.stringify(data) });
```

---

### Phase 2 — State Layer: AppDataContext

#### [MODIFY] [AppDataContext.tsx](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx)

**BUG-07 — Remove INITIAL_MATCHES / localStorage, wire to backend**
- Remove `INITIAL_MATCHES`, `MATCH_KEY`, [loadMatches()](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#114-118), [saveMatches()](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#118-121).
- Add `matchesLoading: boolean` state.
- Add `refreshMatches` that calls `api.getMatches(club.id)`.
- Make [addMatch](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#190-199) async: calls `api.createMatch()`, returns backend-generated ID.
- Make [updateMatchScore](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#200-207) async: calls `api.updateMatch()`.
- Update [AppDataContextType](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#81-96) accordingly.

**BUG-10 — Forward `clubId` to [addPlayer](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#174-179)**
- [addPlayer](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#174-179) receives `club?.id` and passes it to `api.createPlayer()`.

**BUG-13 — Forward `clubId` to [addCourt](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/api/padelApi.ts#83-85)**
- [addCourt](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/api/padelApi.ts#83-85) in context receives `club?.id` and passes it to `api.addCourt()`.

**BUG-16 — Forward `club.id` to [setClub](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#169-173)**
- [setClub(partial)](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#169-173) calls `api.putClub(club!.id, partial)`.

**BUG-17 — Context-level error propagation**
- Let all context methods throw (no silent swallowing). Let component-level catch/display.

---

### Phase 3 — LiveDashboard / SSE

#### [MODIFY] [LiveDashboard.tsx](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/LiveDashboard.tsx)

**BUG-01 — Fallback fires immediately**
```diff
+ let cvLive = false;
  
  eventSource.onmessage = (event) => {
+   cvLive = true;
    ...
  };
  
  eventSource.onerror = () => {
-   startFallbackTracking();
+   setTimeout(() => { if (!cvLive) startFallbackTracking(); }, 5000);
  };
```
Also: inside [startFallbackTracking()](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/LiveDashboard.tsx#283-327), add `if (cvLive) return;` guard.

**BUG-04 — SSE URL mismatch**
```diff
- const sseUrl = `${API_URL}/stream-json?url=${encodeURIComponent(videoSource)}`;
+ const sseUrl = `${API_URL}/sse/stream-json?url=${encodeURIComponent(videoSource)}`;
```

**BUG-05 — Ball/player coordinates are pixels, not percentages**  
In [onmessage](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/LiveDashboard.tsx#219-274), normalize before setting state:
```ts
const vidEl = videoRef.current;
const W = vidEl?.videoWidth || 1920;
const H = vidEl?.videoHeight || 1080;

// Ball: normalize from pixel coords to %
setBallPosition({
  x: (data.ball.x / W) * 100,
  y: (data.ball.y / H) * 100,
  speed: data.ball.speed,
});

// Players: normalize bbox from pixel to %
const boxes = data.players.map((p) => ({
  id: p.id,
  x: (p.bbox[0] / W) * 100,
  y: (p.bbox[1] / H) * 100,
  w: ((p.bbox[2] - p.bbox[0]) / W) * 100,
  h: ((p.bbox[3] - p.bbox[1]) / H) * 100,
  label: getPlayerName(p.id),
  team: p.id < 2 ? 1 : 2,
}));
```
Note: SSE backend already sends `x,y` as **percentages** (0-100), not pixels. So normalization needs a check — if backend sends percentages, skip. If it sends raw pixels, divide by resolution. **Confirmed by reading [sse.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/api/v1/routers/sse.py)**: the backend SSE sim already sends `ball_x = 50 + sin(t*2)*30` (0–100 percentage space). The frontend's fallback tracker also uses 0–100. So the bug only manifests with real CV pipeline output (which sends pixel coords). The fix should only apply when `isConnected === true` (real CV data).

**BUG-07 downstream — [addMatch](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#190-199) / [updateMatchScore](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#200-207) are now async in context**
```diff
- const matchId = addMatch(matchData);
+ const matchId = await addMatch(matchData);
```
Update [handleSaveAndCleanup](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/LiveDashboard.tsx#345-388) to use async match save via context.

---

### Phase 4 — Error Handling (BUG-17)

#### [MODIFY] Multiple frontend components

Add `const [error, setError] = useState<string | null>(null)` to:
- `ClubManagement.tsx` — court add/edit/delete handlers + calibration save
- `PlayersPage.tsx` — add/delete player handlers
- `PlayerProfile.tsx` — edit/save/photo upload handlers

In each `catch` block:
```ts
catch (e: any) {
  setError(e.message || 'An unexpected error occurred. Please try again.');
}
```
Render error message above the submit button:
```tsx
{error && (
  <p className="text-red-400 text-sm mt-2 flex items-center gap-1">
    <AlertCircle className="w-4 h-4" /> {error}
  </p>
)}
```
Clear error on retry (`setError(null)` at start of handlers).

---

### Phase 5 — CV Pipeline Fixes

#### [MODIFY] Multiple backend CV stage files

**CV-CRIT-1 — UTC indentation bug (stages 3, 4, 7, 9)**
Fix `UTC = timezone.utc` orphaned at wrong indentation level inside `_save_*` methods:
```diff
- async def _save_trajectories(self, trajectories):
-     from datetime import datetime, timezone
- UTC = timezone.utc     # ← This is at class level, not inside the function!
+ async def _save_trajectories(self, trajectories):
+     from datetime import datetime, timezone
+     UTC = timezone.utc  # ← Properly indented inside function
```
Apply same fix to `stage4_player_tracking._save_tracking`, `stage7_event_recognition._save_events/_save_rallies`, and `stage9_highlights._generate_clip`.

**CV-CRIT-2 — [settings](file:///Users/oguntayo/Documents/PadelEngine/backend/app/core/config.py#88-94) NameError in model_manager**

#### [MODIFY] [model_manager.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/models/model_manager.py)
```diff
  async def reload_model(self, name: str, weights_url: str) -> None:
+     from app.core.config import get_settings
+     settings = get_settings()
      import httpx
```

**CV-CRIT-3 — Wire InpaintNet into Stage 3**

#### [MODIFY] [stage3_ball_tracking.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage3_ball_tracking.py)

Replace the pandas `fillna(0.0)` interpolation block with InpaintNet inference:
```python
# Build sequence tensor from trajectories for InpaintNet imputation
inpaint_model = model_manager.get_model("inpaintnet")
if inpaint_model is not None:
    # Build (1, L, 2) tensor of xy positions, (1, L, 1) visibility mask
    xy = torch.tensor([[t['x'], t['y']] for t in trajectories], dtype=torch.float32).unsqueeze(0)
    mask = torch.tensor([[1.0 if t['visible'] else 0.0] for t in trajectories]).unsqueeze(0)
    with torch.no_grad():
        imputed = inpaint_model(xy, mask)  # (1, L, 2)
    imputed_np = imputed[0].cpu().numpy()
    for i, t in enumerate(trajectories):
        if not t['visible']:
            trajectories[i]['x'] = float(imputed_np[i, 0])
            trajectories[i]['y'] = float(imputed_np[i, 1])
else:
    # Fall back to pandas forward-fill (no zero-filling)
    df['x'] = df['x'].interpolate('linear', limit=5).ffill().bfill()
    df['y'] = df['y'].interpolate('linear', limit=5).ffill().bfill()
    # Do NOT fillna(0) — leave NaN as-is or drop rows
```

**CV-CRIT-4 — Fix `fillna(0.0)` for gaps > 5 frames**
```diff
- df.fillna({'x': 0.0, 'y': 0.0}, inplace=True)
+ # Leave NaN for frames where InpaintNet also failed; don't corrupt with (0,0)
+ df['x'] = df['x'].ffill().bfill().fillna(0.0)
+ df['y'] = df['y'].ffill().bfill().fillna(0.0)
```

**CV-CRIT-5 — Court detection fallback: return confidence=0, skip homography**

#### [MODIFY] [stage2_court_detection.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage2_court_detection.py)
```diff
  # Approximate: outer boundary as image-relative corners
- return np.array([
-     [w * 0.1, h * 0.2],
-     ...
- ], dtype=np.float32)
+ return None   # Signal failure; caller treats None as no detection

  # In _detect_court():
- if not all_corners:
-     return self._default_result()
+ if not all_corners:
+     return self._default_result()   # confidence=0, homography=None → downstream stages skip projection
```
In all downstream stages: add a guard before `cv2.perspectiveTransform`:
```python
if H is not None and detection["visible"]:
    ...  # (already done in stage 3 — verify same guard in stages 4, 8)
```

**CV-CRIT-6 — Handedness-aware stroke classification in Stage 5**

#### [MODIFY] [stage5_pose_estimation.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage5_pose_estimation.py)

Add `left_handed` parameter to [_classify_stroke](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage5_pose_estimation.py#112-122) and swap shoulder/wrist indices:
```python
# COCO: 5=left_shoulder, 6=right_shoulder, 9=left_wrist, 10=right_wrist
def _classify_stroke(self, keypoints, left_handed: bool = False) -> str | None:
    shoulder_idx = 5 if left_handed else 6
    wrist_idx = 9 if left_handed else 10
    if len(keypoints) < 17: return None
    ...
```
Pass `left_handed` from `Member.handedness` field (fetched from DB at stage start or passed via `config`).

**CV-CRIT-7 — Remove dead dependencies**

#### [MODIFY] [requirements.txt](file:///Users/oguntayo/Documents/PadelEngine/backend/requirements.txt)
```diff
- mediapipe>=0.10.14
- onnxruntime-gpu>=1.18.0
```
Note: these are not referenced anywhere in the CV code. Removing shrinks Docker image by ~1.5 GB.

**CV-CRIT-8 — Fix face recognition frame path**

#### [MODIFY] [stage6_face_recognition.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage6_face_recognition.py)
```diff
- frames_path = Path(f"/app/media/matches/{self.match_id}/frames")
+ from app.core.config import get_settings
+ frames_path = Path(get_settings().LOCAL_STORAGE_DIR) / "matches" / self.match_id / "frames"
```

**CV-CRIT-9 — Integrate ByteTrack (supervision) into Stage 4**

#### [MODIFY] [stage4_player_tracking.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage4_player_tracking.py)

Replace the [_match_track](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage4_player_tracking.py#110-121) / nearest-neighbor stub with `supervision.ByteTracker`:
```python
import supervision as sv

byte_tracker = sv.ByteTracker(
    track_activation_threshold=0.25,
    lost_track_buffer=30,
    minimum_matching_threshold=0.8,
    frame_rate=int(fps),
)

# In frame loop, after YOLO detection:
detections = sv.Detections.from_ultralytics(results[0])
detections = detections[detections.class_id == 0]  # persons only
tracked = byte_tracker.update_with_detections(detections)

for i, (bbox, track_id, conf) in enumerate(zip(
    tracked.xyxy, tracked.tracker_id, tracked.confidence
)):
    x1, y1, x2, y2 = bbox
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    team = 1 if cy < (img.shape[0] / 2) else 2
    frame_people.append({
        "tracking_id": int(track_id),
        "x": float(cx), "y": float(cy),
        "bounding_box": {"x1": x1, "y1": y1, "x2": x2, "y2": y2},
        "team": team,
        "confidence": float(conf),
    })
```
Add `supervision>=0.21.0` is already in requirements — `ByteTracker` is available.
Remove [_match_track](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage4_player_tracking.py#110-121) method entirely.

**CV-CRIT-10 — World-coordinate speed for player analytics**

#### [MODIFY] [stage8_analytics.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage8_analytics.py)

The analytics stage receives `player_data` which only has pixel-space `x,y`. The homography from Stage 2 should be passed through to Stage 8 so pixel positions can be projected to world meters. The orchestrator already passes `court_data` to stages 3, 7 — add it to stage 8:

In [pipeline_orchestrator.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/pipeline_orchestrator.py):
```diff
  stage = AnalyticsStage(
      self.match_id,
      ball_data=previous_results.get("ball_tracking", {}),
      player_data=previous_results.get("player_tracking", {}),
      event_data=previous_results.get("event_recognition", {}),
+     court_data=previous_results.get("court_detection", {}),
      config=self.config,
  )
```
In `AnalyticsStage._compute_player_metrics()`:
```python
H = np.array(self.court_data["homography_matrix"]) if self.court_data.get("homography_matrix") else None

# Inside the distance loop:
if H is not None:
    pt1 = cv2.perspectiveTransform(np.array([[[p1['x'], p1['y']]]], np.float32), H)[0][0]
    pt2 = cv2.perspectiveTransform(np.array([[[p2['x'], p2['y']]]], np.float32), H)[0][0]
    dist = math.sqrt((pt2[0]-pt1[0])**2 + (pt2[1]-pt1[1])**2)  # now in meters
```

---

### Phase 6 — UI Polish

**Player Profile — real heatmap (BUG-08)**

#### [MODIFY] [frontend/src/components/players/PlayerProfile.tsx](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/players/PlayerProfile.tsx)

Replace the two static CSS `div`s with the existing `PlayerHeatmap` component and data from the analytics API:
```tsx
// Fetch on mount/player change:
const [heatmapData, setHeatmapData] = useState<[number,number][]>([]);
useEffect(() => {
  api.apiFetch<any>(`/analytics/player-heatmap?member_id=${player.id}`)
    .then(r => setHeatmapData(r.positionHistory || []))
    .catch(() => {});
}, [player.id]);

// Render:
<PlayerHeatmap playerId={player.id} playerNumber={1} positionHistory={heatmapData} />
```

**Error states in all modals (BUG-17)**

Specifically modify:
- [CourtCalibration.tsx](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/CourtCalibration.tsx) / `ClubManagement.tsx` → handleSaveCalibration error state
- `PlayersPage.tsx` → handleAdd, handleDelete error state  
- `PlayerProfile.tsx` → handleSave, handlePhotoUpload error state

---

## Verification Plan

### Automated Tests

Run the existing backend test suite:
```bash
cd /Users/oguntayo/Documents/PadelEngine/backend
source venv/bin/activate
pytest tests/ -v --tb=short 2>&1
```

This covers: health check, auth register/login/me, rate limiting, club create, match listing, CV job status (404), SSE endpoint existence, swagger/redoc/openapi docs.

> [!NOTE]
> The existing `test_api.py:TestSSE.test_stream_json_endpoint_exists` tests `/sse/stream-json` — this confirms the correct path and will pass after BUG-04 is fixed.

Run CV pipeline specific tests:
```bash
cd /Users/oguntayo/Documents/PadelEngine/backend
pytest tests/test_cv_pipeline.py -v --tb=short 2>&1
```

### Manual Verification Steps

After fixes are implemented:

**1. Photo Upload (BUG-09, BUG-11)**
1. Start backend: `cd backend && uvicorn app.main:app --port 8001 --reload`
2. Start frontend: `cd frontend && npm run dev`
3. Log in → go to Players → click "Register Player"
4. Fill in name, email, skill level → click photo icon → select any JPEG
5. **Expected**: No error toast; player appears in list with the photo icon

**2. Add Court (BUG-13, BUG-14)**
1. Go to Settings → Club → Courts tab
2. Click "Add Court" → fill in name + surface
3. **Expected**: Court appears immediately in the court grid (no page reload needed)
4. Click the delete button on the court
5. **Expected**: Court disappears from the grid

**3. Player Statistics (BUG-06)**
1. Go to Players → click any player
2. **Expected**: If the player has processed matches, their `Matches Played`, `Total Shots`, `Max km/h` show real values, not zeros
3. *(Note: for new installs with no CV-processed matches, all stats will legitimately be zero)*

**4. Live Dashboard SSE Connection (BUG-01, BUG-04)**
1. Start a new match analysis → upload a short video → complete court calibration → start analysis
2. **Expected**: The header shows `🔴 LIVE` within a few seconds (not `⚠️ FALLBACK`)
3. Wait 10 seconds — the overlay should show moving ball and player trackers
4. If the CV pipeline is not available: wait 5 full seconds before fallback appears (not immediate)

**5. Match Persistence (BUG-07)**
1. Start a match → stop it → save it
2. Refresh the page
3. **Expected**: The match appears in the match history list (was previously lost on refresh)

**6. Club Update (BUG-16)**
1. Go to Settings → Club → edit club name → save
2. **Expected**: No error; club name updates immediately

**7. CV Pipeline — UTC Bug (CV-CRIT-1)**
Start a CV processing job and check that it completes without a `NameError` in the backend logs:
```bash
curl -X POST http://localhost:8001/api/v1/cv/process-match \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"match_id": "<valid_match_id>"}'
# Check backend logs for any NameError/IndentationError
```

**8. InpaintNet Wiring (CV-CRIT-3)**  
After a CV pipeline run, check backend logs for:
- `✓ InpaintNet ball trajectory imputation applied` (new log line to add)
- Absence of pandas fallback warning

---

## Risk Notes

> [!WARNING]  
> **Match API migration (BUG-07)**: The `AppDataContext.addMatch` signature changes from synchronous [() => string](file:///Users/oguntayo/Documents/PadelEngine/backend/app/cv/stages/stage2_court_detection.py#32-46) to `async () => Promise<string>`. Every component calling [addMatch](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/context/AppDataContext.tsx#190-199) must `await` it. Check: [LiveDashboard.tsx](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/LiveDashboard.tsx) ([startCVTracking](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/LiveDashboard.tsx#156-200) + [handleSaveAndCleanup](file:///Users/oguntayo/Documents/PadelEngine/frontend/src/components/LiveDashboard.tsx#345-388)), any other callers via grep.

> [!WARNING]  
> **ByteTrack (CV-CRIT-9)**: `supervision.ByteTracker` API changed between versions. Verify the exact API against installed version with `python -c "import supervision as sv; help(sv.ByteTracker)"`.

> [!NOTE]  
> **BUG-04 path fix**: The SSE router in [sse.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/api/v1/routers/sse.py) already defines the route as `@router.get("/stream-json")` and the router is mounted at `/sse` in [router.py](file:///Users/oguntayo/Documents/PadelEngine/backend/app/api/v1/router.py). So the full path is `/api/v1/sse/stream-json`. The frontend just needs `${API_URL}/sse/stream-json`.
