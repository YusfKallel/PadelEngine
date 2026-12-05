# PadelEngine — Final Fix Plan

## Current State (from Screenshot)
- ✅ Video playing (00:02, 51s elapsed)
- ✅ Trackers visible (ball + 3 player boxes)
- ✅ Player stats showing (18m, 20m, 16m, 19m)
- ✅ Heatmap showing activity
- ❌ Trackers in WRONG positions (offset ~30-40% up)
- ❌ Ball speed "0 km/h" (should show real speed)
- ❌ Max Speed "14 km/h" (too low)
- ❌ Distance "0 m" (should show cumulative)
- ❌ Shot feed empty
- ❌ Pipeline crashes after ~51s

## Root Causes

### 1. Tracker position offset
The letterbox calculation in `renderTrackers` is correct BUT the video element uses `object-contain` which adds black bars. The canvas is `inset-0` (fills container) but the video content doesn't fill the canvas — there's a mismatch.

**Diagnosis needed**: Check if the video aspect ratio calculation is correct. The screenshot shows a wide view (likely 16:9 source in a wider container) — pillarbox bars should appear on sides, not top/bottom. But the trackers are offset VERTICALLY, suggesting letterbox bars (top/bottom).

**Fix**: The video container aspect ratio might not be 16:9. Check the actual rendered video dimensions and adjust VIDEO_ASPECT dynamically.

### 2. Ball speed always "0 km/h"
The live pipeline computes `ball_speed_kmh` from consecutive Kalman positions. On the first frame, `last_ball_pos = None` so speed = 0. On subsequent frames, speed should be computed. But the screenshot shows "0 km/h" at 51s elapsed (frame ~40 at 5fps) — speed should have been computed by now.

**Diagnosis needed**: Check if `ball_speed_kmh` is being set correctly in the live pipeline and if the frontend is reading `payload.ball.speed`.

**Fix**: Add fallback — if `ball.speed === 0` but ball is visible and moving, compute speed from consecutive frameStore entries.

### 3. Distance "0 m"
The `totalDist` KPI should show cumulative distance. The fix I applied reads `maxBackendDist` from `payload.players.map(pl => pl.distance_m)`. But the live pipeline sends `distance_m` as a per-player cumulative value (e.g. 114m for player 1). The KPI should show the SUM of all players, not the max.

**Fix**: Change `Math.max(...distances)` to `distances.reduce((a,b) => a+b, 0)`.

### 4. Shot feed empty
Stage 7 publishes shot events to `match:{id}:events` Redis channel. The SSE merge loop subscribes to it and forwards as `shot_event` type. The frontend handles `shot_event` in the SSE onmessage handler.

**Diagnosis needed**: Check if stage 7 is actually running (it's in the stages list) and if events are being published to Redis.

**Fix**: Add console.log in the frontend shot_event handler to verify events are arriving.

### 5. Pipeline crashes after 51s
The backend log shows "pipeline complete" but the frontend stays stuck. This suggests the `complete` event is not being handled correctly, or the SSE connection closes without the frontend detecting it.

**Diagnosis needed**: Check backend logs for errors around the 51s mark.

**Fix**: Ensure the `complete` event transitions the phase to a terminal state (not stuck in "live").

## Implementation Order

1. **Fix tracker positions** — highest priority, makes the app unusable
2. **Fix KPIs (distance, speed)** — user-facing metrics
3. **Fix shot feed** — requires stage 7 to run correctly
4. **Fix pipeline crash** — stability issue

## Next Steps

Run the app with the current fixes and capture:
1. Backend logs around the crash time
2. Browser console logs showing what coordinates are received
3. A frame payload sample from the SSE stream

Then apply targeted fixes based on the actual data.
