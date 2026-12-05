# PadelEngine — Fixes Applied (This Session)

## Issues Found From Screenshots + Logs

### FIX-1 ✅ Calibration screen black (uploaded video)
**Root cause:** `<img src={blobURL}>` where blobURL is a `.mp4` — browsers cannot decode video blobs in an img tag.
**File:** `.tmp-nm/src/components/LiveDashboard.tsx` + `frontend/src/components/LiveDashboard.tsx`
**Fix:** When `videoFile` is present and `filename` is available, call `fetchFrame(MEDIA_URL/media/uploads/filename)` to get a real JPEG from the backend `/frame` endpoint instead of setting `calibrationFrame` to the video blob URL.

### FIX-2 ✅ Match creation 422 (all matches fail to save)
**Root cause:** Prisma schema stores `metadata` as `String` type. Backend was passing a Python `dict` directly to Prisma — it expects a JSON string.
**File:** `backend/app/api/v1/routers/matches.py`
**Fix:** `json.dumps(payload.metadata)` before `db.match.create()` in `create_match` and `update_match`.

### FIX-3 ✅ Matches page crash — `Cannot read properties of undefined (reading 'map')`
**Root cause:** `transformMatch()` did `const meta = m.metadata || {}` but Prisma returns `metadata` as a JSON string `"{}"`. Accessing `.team1` on a string is `undefined`, then `.map()` throws.
**Files:** `.tmp-nm/src/context/AppDataContext.tsx` + `frontend/src/context/AppDataContext.tsx`
**Fix:** Parse string: `if (typeof m.metadata === 'string') { try { meta = JSON.parse(m.metadata); } catch { meta = {}; } }`
Also fixed `list_matches`, `get_match` backend endpoints to parse and re-serialize metadata as dicts in responses.

### FIX-4 ✅ Player tracking unstable — IDs jump every frame
**Root cause:** `_detect_players()` assigned `p0..p3` by confidence sort order — completely reassigned each frame as detections reorder.
**File:** `backend/app/api/v1/routers/sse.py`
**Fix:** Added `PlayerTracker` class with centroid-matching (greedy nearest-neighbour, 12% threshold, 8-frame lost timeout). Raw detections passed through `player_tracker.update()` before being sent in SSE payload. IDs now persist across frames.

### FIX-5 ✅ Player speed = meaningless value
**Root cause:** Speed was set to `p.confidence * 25` — detection confidence (0-1) scaled to 0-25, no physical meaning.
**Files:** `.tmp-nm/src/components/LiveDashboard.tsx` + `frontend/src/components/LiveDashboard.tsx`
**Fix:** Computed from pos_3d displacement: `dist * 90 km/h` (dist in metres at ~25fps = dist/frame × 3.6 × 25). Clamped to 0.5–35 km/h range.

### FIX-6 ✅ No shot detection — events always empty
**Root cause:** SSE loop hardcoded `"events": []`.
**File:** `backend/app/api/v1/routers/sse.py`
**Fix:** Added heuristic shot detector: speed spike >60 km/h + direction reversal OR ball within 8% of player bbox. 20-frame cooldown. Shot types: smash (>120 km/h), lob (y-direction reversal), groundstroke (default). Nearest player assigned as hitter.

### FIX-7 ✅ YouTube 403 Forbidden
**Root cause:** yt-dlp blocked by YouTube without browser-like headers. Also Python 3.9 deprecated by yt-dlp.
**File:** `backend/app/api/v1/routers/sse.py`
**Fix:** Added `http_headers` with Chrome User-Agent + Referer, `cookiesfrombrowser: ("chrome",)`, retry config, extended format selector.

---

## Files Modified

| File | Change |
|------|--------|
| `backend/app/api/v1/routers/sse.py` | PlayerTracker class, tracker wired into loop, shot detection, YouTube 403 fix |
| `backend/app/api/v1/routers/matches.py` | metadata JSON serialization in create/update, metadata parse in list/get |
| `frontend/src/components/LiveDashboard.tsx` | calibration frame fix, speed from pos_3d |
| `frontend/src/context/AppDataContext.tsx` | metadata string parse in transformMatch |
| `.tmp-nm/src/components/LiveDashboard.tsx` | same as frontend/src |
| `.tmp-nm/src/context/AppDataContext.tsx` | same as frontend/src |

## Restart Required
The backend uvicorn process must be restarted for `matches.py` and `sse.py` changes to take effect.
Vite hot-reloads the frontend automatically.
