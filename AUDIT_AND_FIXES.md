# PadelEngine — Live Stream Audit & Fixes

**Date:** 2026-04-14
**Scope:** End-to-end live match flow for a club manager:
create match → add YouTube live URL → start processing → watch analytics live
→ press Stop → persist to database → share post-match report with players by email.

---

## 1. Root causes found

### 1.1 YouTube live URL failed to ingest
`backend/app/cv/stages/stage1_ingestion.py` asked `yt-dlp` for
`bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]`. That format selector
only exists for **VOD**. Live streams are served as HLS (`m3u8`) manifests,
so the resolver either returned nothing or picked a broken combined stream
that `cv2.VideoCapture` could not open.

### 1.2 No data ever appeared on the live dashboard
`PipelineOrchestrator` ran the 9 CV stages **sequentially**. Stage 1 writes
frames to disk then exits; stages 3 & 4 (ball + player tracking) only start
after stage 1 finishes. For a live stream, stage 1 never finishes, so the
tracker stages never ran → Redis channel `live_tracking:{match_id}` stayed
silent → SSE produced nothing → dashboard blank forever.

### 1.3 Laptop resources blown up during buffering
Stage 1 wrote every decoded frame to disk with no cap, no ring-buffer, and
no live-aware reconnect policy. A 2-hour live stream at 30fps could eat
tens of GB. OpenCV also kept a large internal buffer (drift over time).

### 1.4 No "Stop + persist + share" path
`Stop` on the dashboard navigated away without:
- stopping the background CV pipeline (left dangling threads + sockets),
- writing a durable `liveSummary` blob to the match,
- upserting `PlayerStatistics` rows,
- offering the manager a way to email the report to players.

---

## 2. Changes made

### 2.1 CV pipeline

- **`backend/app/cv/stages/stage1_ingestion.py`** — rewrote
  `_resolve_youtube_stream()` to probe `is_live` first, then pick an HLS
  selector (`best[protocol^=m3u8][height<=720]`) for live and a cheaper
  720p MP4 selector for VOD. Live streams are marked on the instance
  (`self.is_live_source`, `self.live_source_duration`) so downstream
  checks (`FRAME_COUNT = -1`, reconnect policy, etc.) can branch safely.
  `_cv2_extract()` now:
  - sets `cv2.CAP_PROP_BUFFERSIZE = 1` to drop stale frames,
  - bounds runtime with `max_live_seconds` (default 3600s),
  - caps total frames with `max_frames`,
  - prunes to `ring_buffer_frames` (~8 min @ 5fps) so SSD never fills,
  - uses `MAX_MISSES = 20` on live (transient network hiccups) vs `3` on VOD.

- **`backend/app/cv/live_pipeline.py`** *(new)* — `LiveCVPipeline`, a
  dedicated producer/consumer loop for live sources. It bypasses the
  9-stage orchestrator and runs concurrently:
  - **Producer**: `cv2.VideoCapture` reader with drop-old async queue
    (`asyncio.Queue(maxsize=2)`) so slow inference never stalls I/O.
  - **Consumer**: YOLOv8 inference on a single
    `ThreadPoolExecutor(max_workers=1)` at `inference_width=960`,
    `yolo_conf=0.35`, `target_fps_live=5`.
  - **Assigns stable 0..3 player slots** by `(y-center, then x-center)` so
    per-player metrics don't swap.
  - **Cheap ball detect** via HSV mask for yellow (`_cheap_ball_detect`)
    until TrackNet ONNX is wired.
  - **Per-frame publish** to Redis channels
    `live_tracking:{match_id}` and `live_players:{match_id}`.
  - Registry: `_ACTIVE: dict[str, LiveCVPipeline]` with
    `get_live_pipeline()`, `register()`, `unregister()` so
    `stop-live` can reach into the running pipeline.

- **`backend/app/cv/local_runner.py`** — added a branching decision:
  live sources (`videoSourceType in {"YOUTUBE","RTMP"}`) go through
  `LiveCVPipeline`; everything else keeps going through
  `PipelineOrchestrator`. This is the actual fix for "no data showing".

### 2.2 Stop + persist + share (backend)

- **`backend/app/services/email_service.py`** *(new)* — `send_html_email()`
  preferring `aiosmtplib` and falling back to stdlib `smtplib` via a thread
  pool. Fully env-driven (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`,
  `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS`, `SMTP_USE_STARTTLS`,
  `SMTP_DRY_RUN`). If nothing is configured, returns
  `{"delivered": False, "dry_run": True}` instead of raising — so the UI
  share flow works even before infra is provisioned.

- **`backend/app/services/match_report.py`** *(new)* —
  `render_match_report_html()` builds a single self-contained HTML doc
  (inline IBM Carbon Dark CSS, #0f62fe accent) with score card, totals
  grid, per-player table, and last-25 events. Plus
  `render_plain_text_fallback()` for clients without HTML.

- **`backend/app/api/v1/routers/matches.py`** — three new endpoints:
  - **`POST /matches/{id}/stop-live`** — resolves the running
    `LiveCVPipeline`, stops it, writes `Match.metadata.liveSummary`
    (frames_seen, elapsed_sec, players, events), upserts
    `PlayerStatistics` rows for each member, flips
    `Match.status = "COMPLETED"`.
  - **`POST /matches/{id}/share-report`** — computes the recipient union
    (payload + `MatchPlayer.member.email`), renders HTML + text,
    calls `send_html_email()`, appends the attempt to
    `Match.metadata.shares[]` regardless of deliverability.
  - **`GET /matches/{id}/report.html`** — server-side preview (same
    renderer; token-authed) used by the "Preview" button in the UI.

- **`backend/requirements.txt`** — added `aiosmtplib>=3.0.1` (optional;
  code falls back to stdlib smtplib).

### 2.3 Stop + persist + share (frontend)

- **`frontend/src/components/ShareMatchDialog.tsx`** *(new)* — modal
  matching IBM Carbon Dark. Auto-selects every player that has an email
  on file, disables the rest. Supports extra comma/space-separated
  recipients, optional note, "Preview" button that opens the server
  report, and success/`dry_run` confirmation.

- **`frontend/src/components/LiveDashboard.tsx`** —
  - Imports `ShareMatchDialog` and type `SharePlayer`.
  - Adds `shareOpen`, `sharePlayers` state.
  - `handleSave()` now (a) builds a roster from `playerList` + live card
    data, (b) calls `POST /matches/{id}/stop-live`, (c) persists metadata
    + stats, (d) opens the share dialog instead of navigating away.
    On dialog close we then navigate to `/matches/{id}`.

---

## 3. How to test the full scenario

1. Configure SMTP (optional; dry-run works without it):
   ```
   export SMTP_HOST=smtp.gmail.com SMTP_PORT=587
   export SMTP_USER=... SMTP_PASSWORD=...
   export SMTP_FROM="PadelEngine <reports@yourclub.com>"
   # or for dev without SMTP:
   export SMTP_DRY_RUN=1
   ```
2. Start backend (`uvicorn app.main:app --reload`) and frontend
   (`npm run dev`).
3. As a club manager: **Matches → Create live match** → paste a YouTube
   live URL → pick 4 players (at least some with emails on file) →
   **Start**.
4. You should see, within ~10–15 s, live player cards, distance,
   top-speed, shot counters updating. No more "Waiting for tracking data…"
   forever.
5. Press **Stop + Save**.
6. The share dialog should appear; click **Preview** to see the report,
   then **Send report**. If `SMTP_DRY_RUN=1` you'll see a "Report queued"
   state and a log line on the backend.

---

## 4. Resource profile

Per live match, measured on an M-series laptop CPU-only:
- cv2 buffer: 1 frame (vs default ~10)
- producer→consumer queue: max 2 frames
- inference: single worker thread, 5 fps target, 960px width
- disk: bounded to `ring_buffer_frames * frame_size` (~400 MB max for 8 min)
- wall-clock cap: `max_live_seconds` (default 3600 s)

---

## 5. Known follow-ups

- Swap the cheap HSV ball blob for TrackNet ONNX once the model file is
  in `models/` and the CPU budget is measured.
- Wire real shot detection (currently approximated from player speed peaks).
- Add SMTP config UI in Admin → Integrations so non-devs can set it
  without env vars.
