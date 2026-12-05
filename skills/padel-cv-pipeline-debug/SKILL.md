---
name: padel-cv-pipeline-debug
description: Debugging playbook for multi-stage padel (and padel-like racket-sport) computer-vision pipelines — YOLO person detection + ByteTrack + TrackNet-style ball tracking + homography-based court calibration + Redis/SSE live streaming + React dashboard rendering. Use this skill whenever the user reports wrong speeds (too high, too low, 0 km/h), wrong distances, drifting or offset player boxes in the overlay, pipeline crashes mid-match, shot-detection miscategorization (bandeja vs smash vs volley), missing or "live forever" match-complete phase transitions, or coordinate-system confusion between pixels / image-percent / world metres. Also activate when the user mentions RANSAC homography, court keypoints, calibration points, frame rate jitter, `object-cover` vs `object-contain` letterbox math, Redis channels `live_tracking` / `live_players`, Server-Sent Events for match telemetry, or saving `PlayerStatistics` rows via a `playerMapping` metadata field. Even if the user only says "ball speed is stuck at 0" or "why is the box floating next to the player", reach for this skill.
---

# Padel CV pipeline debugging playbook

This skill captures the failure modes and fixes discovered while hardening a production padel-tennis CV pipeline. It covers the full path from camera ingestion → court calibration → ball + player tracking → shot detection → analytics → real-time dashboard → match-save. Each section names the symptom the user sees first, then the root cause, then the fix pattern.

Why a skill: these bugs recur in any multi-stage sports-CV system because three things are easy to get wrong and hard to debug in isolation — coordinate systems (pixels vs image-% vs world metres), frame timing (wall-clock vs frame-derived), and failure propagation (a silent exception in a background consumer looks identical to "nothing happened"). The playbook below short-circuits the usual week-long triage.

## Mental model before you touch code

A padel (or tennis / pickleball / squash) pipeline has three tightly coupled coordinate frames. Mixing them is the #1 source of wrong numbers.

- **Pixel space** (integers, 0..W, 0..H) — raw detector output from YOLO / TrackNet bounding boxes.
- **Image-percent** (floats, 0..100) — resolution-independent position used for Redis payloads, so the frontend can scale to any canvas size.
- **World metres** — obtained by applying the homography `H` (a 3×3 matrix from `cv2.findHomography`) to pixel coordinates. Court is 10 m wide × 20 m long for standard padel.

The approximation `pct/100 * court_dim = metres` is **only** valid when the camera sees the full court edge-to-edge with no perspective distortion. On a real broadcast angle it is wrong by 20–60%. Never use it for final stats; use it only as a last-resort live estimate and label it as such in logs.

Second key idea: the pipeline runs across process boundaries — a producer coroutine decodes frames, workers run inference, a consumer publishes to Redis, the frontend subscribes via SSE. Any exception inside the consumer silently ends the stream unless you wrap it. The dashboard has no way to tell "crashed" from "idle" without an explicit error event.

## Stage-by-stage symptom dictionary

Use this as a lookup. Each entry follows the same shape: **Symptom → Where it lives → Why it happens → Fix.**

### Stage 2 — Court detection / homography

**Symptom: homography confidence high but players render in impossible court positions.**
Where: `cv2.findHomography(..., cv2.RANSAC, thresh)`.
Why: a fixed 5 px RANSAC threshold is too strict on 720p and too loose on 4K — the inlier set is dominated by near-colinear points and returns a degenerate H that technically "works" but warps the centre of the image outside the court.
Fix: scale the threshold to `img_diag / 300`, clamped to `[2.0, 8.0]`. After solving, apply a sanity transform of the image centre — reject any H that maps `(W/2, H/2)` outside `[-2, W_court+2] × [-2, L_court+2]`.

**Symptom: detection fails on glass-walled courts, dark floors, or reflective surfaces.**
Why: Hough line detection assumes high-contrast straight court lines against a uniform background. Padel glass walls create dozens of spurious edges.
Fix: prefer user-supplied calibration (12 labelled keypoints → direct `findHomography` with all 12 world correspondences) over Hough. Fall back to Hough only when calibration absent. See the user-calibration path in `stage2_court_detection.py`.

### Stage 3 — Ball tracking

**Symptom: ball speed oscillates wildly frame-to-frame, then randomly spikes to 300+ km/h.**
Why: two independent bugs. (1) Speed is computed by diffing pixel positions, and a single dropped frame + tracker reacquisition across the court looks like a 15 m jump in 33 ms. (2) The cap of 180 km/h clipped legitimate smashes down to a flat ceiling.
Fix: reject any single-frame distance > 15 m (physically impossible). Median-filter the speed series with a window of 5 frames. Raise the cap to 220 km/h (real world-record smash is ~205 km/h).

**Symptom: ball speed shows 0 km/h until calibration, then jumps.**
This is correct behaviour. Do not compute speed from image-percent when no homography is available — the result is geometrically meaningless. Display "—" or 0 and wait.

**Symptom: `cv2.perspectiveTransform` crashes with a cryptic shape error.**
Why: `H` sometimes comes back as `None` from RANSAC, and downstream code assumes it's a `(3, 3)` ndarray.
Fix: guard with `if H is not None and np.asarray(H).shape == (3, 3)` before calling `perspectiveTransform`.

### Stage 4 — Player tracking / ByteTrack

**Symptom: player speed jitters between 10 and 60 km/h while the player is visibly standing still.**
Why: `dt` was computed with `time.monotonic()` — which includes OS scheduling and inference latency jitter. Variable `dt` on a constant position produces fake speed.
Fix: use `frame_t = timestamp_ms / 1000.0`, derived from the ingestion frame number and declared FPS. `dt = frame_t - prev_frame_t`. Deterministic. This is the single highest-value fix in this playbook.

**Symptom: cumulative distance grows forever even when a player is off-court.**
Why: the `positions` list is unbounded and stale positions are re-summed on replays.
Fix: cap the list to the last ~600 entries (≈2 min at 5 Hz) and separate `last_pos` (for per-frame rendering) from `last_world_pos` (only used when homography available).

**Symptom: the publish rate-limit also throttled the tracker state.**
Why: putting the rate-limit `continue` before `byte_tracker.update_with_detections(...)` starved the tracker of temporal context and IDs flickered.
Fix: always run the tracker, only gate the Redis publish at target FPS.

### Stage 7 — Shot / event recognition

**Symptom: `math.acos` raises `ValueError: math domain error`.**
Why: `cos_angle = dot / (mag1 * mag2)` on near-collinear vectors produces `-1.0000001` due to float rounding.
Fix: clamp with `max(-1.0, min(1.0, cos_angle))` and require both magnitudes > `1e-6`.

**Symptom: bandeja and smash classifications swap; volleys labelled as lobs.**
Why: classifier used `ball_x/100 * 10` as a metres proxy. That is not a metre — it's an image-percentage. The zone thresholds ("back_court = y < 4 m") were being evaluated against percentages, not metres.
Fix: require `world_x` and `world_y` before emitting a shot event. Skip classification when homography is absent — it is better to report nothing than to report wrong shot types.

**Symptom: downstream frontend crashes with "player_id undefined" on some events.**
Why: `_classify_shot` returns `(shot_type, None)` if no player has a `pos_3d` in that frame, and the event is emitted anyway.
Fix: early-return if `players_here` is empty; skip emit if `nearest_player_id is None`.

### Stage 8 — Analytics

**Symptom: every player's max speed is 43 km/h in the post-match report.**
Why: a hard cap of 12 m/s (≈43 km/h) was applied to valid speeds instead of being used as a rejection threshold.
Fix: drop samples above 14 m/s as tracker noise, don't clip them. Do not aggregate over clipped values.

**Symptom: distance and calorie numbers are 100× too small or too large.**
Why: positions stored as pixels were multiplied by a fixed `0.01` "1 px = 1 cm" scale. That is wildly wrong at any real resolution.
Fix: prefer `world_x` / `world_y` on each position when present. Fall back to image-percent × court dimensions only as a clearly-labelled approximation. Validate percentages are in `[0, 100]` before approximating.

### Live pipeline — crash recovery

**Symptom: pipeline runs for 30–90 s then the live dashboard freezes with no error.**
Why: an unhandled exception in the consumer coroutine silently terminates the task. The frontend keeps its SSE connection open, waiting for frames that will never arrive.
Fix pattern:

```python
try:
    await self._consumer(...)
except asyncio.CancelledError:
    raise
except Exception as exc:
    consumer_error = f"{type(exc).__name__}: {exc}"
    logger.exception(f"consumer crashed: {exc}")
finally:
    if consumer_error is not None:
        await redis_manager.publish(
            f"live_tracking:{self.match_id}",
            {"type": "error", "error": consumer_error,
             "match_id": self.match_id},
        )
    # cleanup queues, unregister from registry, etc.
```

The explicit `error` event lets the frontend distinguish "crashed" from "complete".

## Frontend — React dashboard rendering

**Symptom: player bounding boxes are visibly offset (10–50 px) from the actual player.**
Why: the video tag uses `object-cover` (crop) but the overlay canvas assumes `object-contain` (letterbox). The renderer drew at canvas coordinates while the video was scaled and shifted.
Fix: pass the `<video>` element into the renderer and compute the true draw area:

```typescript
const videoAspect = video.videoWidth / video.videoHeight;
const canvasAspect = cw / ch;
let offX = 0, offY = 0, drawW = cw, drawH = ch;
if (videoAspect > canvasAspect) {
  drawW = ch * videoAspect; drawH = ch;
  offX = (cw - drawW) / 2; offY = 0;
} else {
  drawW = cw; drawH = cw / videoAspect;
  offX = 0; offY = (ch - drawH) / 2;
}
// map bbox in [0..100]% to pixel coords
const x = offX + (bx1 / 100) * drawW;
```

**Symptom: random canvas crash — `Cannot read properties of undefined (reading '0')`.**
Why: bbox payloads occasionally arrive as `null`, length-3, or with `NaN`.
Fix: validate before drawing — `Array.isArray(bbox) && bbox.length === 4 && bbox.every(n => Number.isFinite(n) && n >= 0 && n <= 100) && bbox[2] > bbox[0] && bbox[3] > bbox[1]`.

**Symptom: player cards show 0 m / 0 km/h all match even though the backend publishes valid numbers.**
Why: a state setter like `setPlayerCards(prev => prev.map(...))` was accidentally reduced to a bare arrow expression `(prev => prev.map(...))` during an edit. The inner function is created and immediately garbage-collected; no state update fires. The lint/compiler does not flag it because the expression is syntactically valid.
Fix: audit every `prev => prev.map((card, idx) => { ... })` pattern in the file and confirm it is the first argument of a `setState(` call. This one is invisible to the naked eye — grep for the pattern.

**Symptom: "Match complete" fires but the UI stays in "live" phase forever.**
Why: the complete event updated `pipelineStatus` text but never called `setPipelineActive(false)`, and the phase state machine only exits `"live"` on an explicit toggle.
Fix: on `type === "complete"` and `type === "error"`, set `pipelineActive` to `false` and transition the phase out of `starting` / `buffering`.

## Match-save / completion flow

When the frontend Stop button posts to `/matches/{id}/stop-live` the backend must:

1. Find the in-process `LiveCVPipeline` via a module-level registry and call `await pipeline.stop()`.
2. Merge the returned summary into `Match.metadata.liveSummary` (capped at the last 100 events).
3. Set `status = "COMPLETED"` and `endedAt = now_utc`.
4. For each tracked `tid`, resolve `member_id` in this order: (a) `summary.players[tid].member_id`, (b) `metadata.playerMapping["p{tid}"]`, (c) `MatchPlayer.position = "p{tid}"`.
5. Upsert `PlayerStatistics` rows using the composite unique key `matchId_memberId` (Prisma is order-sensitive here).
6. Publish `{"type": "match_ended", "stats_written": N}` on the match events channel so any still-connected SSE reader can close cleanly.

Failure mode to watch for: if `pipeline.stop()` raises, do **not** block status-finalization. Catch and record the error in the summary; the match should always reach `COMPLETED` so the user can move on.

## Scenario gating — RTMP vs YouTube vs playback

Three ingestion paths and they fail differently. Before debugging, identify which one you're on:

- **RTMP live**: `ffmpeg -i rtmp://...` subprocess feeds a frame queue. Failure mode: stream drops silently; detect with a watchdog on "no frames for 5 s → publish heartbeat, after 15 s → publish error".
- **YouTube live**: `yt-dlp -g <url>` resolves an HLS/DASH URL, which is then fed to cv2.VideoCapture. Failure mode: HLS manifest expires every few minutes; re-resolve on EOF rather than terminating.
- **Playback / uploaded video**: cv2.VideoCapture on a local file. Failure mode: if the file's container reports wrong FPS, all timing-dependent stats are wrong. Always sanity-check `cap.get(cv2.CAP_PROP_FPS)` against frame-count / duration.

The scenario should be carried as a metadata string on the Match record (`metadata.source = "rtmp" | "youtube" | "upload"`). Gate features accordingly — for example, "live shot feed" makes sense for rtmp/youtube but not for post-hoc playback of a pre-processed file.

## Debugging recipes

When a user says "it's broken", triage in this order; each step takes under 2 minutes and eliminates whole classes of bug.

1. **Redis sanity**: `redis-cli SUBSCRIBE live_tracking:<match_id>`. If nothing arrives, the problem is upstream (ingestion/consumer). If payloads arrive but the dashboard is blank, it's frontend.
2. **Homography present?** Check the ball payload for `world_x`. If absent, speed/distance should be 0 — that's expected, not a bug.
3. **FPS reality check**: in the pipeline logs look for "frames_seen / elapsed_sec". If that ratio doesn't match the configured `target_fps`, either ingestion is throttled or the consumer is falling behind — check queue depth.
4. **Frontend console**: open DevTools and filter on "SSE" / "EventSource". Stalled connections are the single most common cause of "stuck" dashboards.
5. **Grep for the bare-arrow pattern** (see frontend section) before trusting any React state update.

## Invariants worth asserting in tests

- Every trajectory point with `world_x` also has `world_y` and vice versa.
- `visible_pct` in ball analytics is in `[0, 100]`.
- Every emitted shot event has a non-null `tracking_id` AND `event_type`.
- `PlayerStatistics.totalDistance` is never decreasing across a match (monotonic).
- On pipeline stop, exactly one of `match_ended` or `error` is published on `match:{id}:events`.

## What this skill intentionally does not cover

- Model training and weight tuning — treat the YOLO/TrackNet weights as fixed inputs.
- GPU / CUDA diagnostics — if inference itself is broken, this playbook can't help.
- Deep Prisma schema migrations — only the read/write shape at the pipeline boundary.

If the user asks about any of those, say so, and offer to focus on the pipeline-level issue instead.
