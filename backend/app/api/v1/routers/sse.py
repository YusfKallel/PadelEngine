"""
sse.py - Real-time CV data streaming via Redis pub/sub.

This endpoint NO LONGER processes video directly. It subscribes to Redis channels
that the main CV pipeline publishes to, and streams results to frontend.

Flow:
  1. Client creates match via POST /matches
  2. Client triggers CV via POST /cv/process-match  
  3. CV pipeline publishes to Redis: live_tracking:{match_id}
  4. This endpoint streams Redis messages to client via SSE

For backward compatibility, if no match_id is provided but a video URL is given,
it will trigger the legacy buffering mode (to be removed in future version).
"""
from __future__ import annotations

import asyncio
import json
import time
from typing import AsyncGenerator, Optional

from fastapi import APIRouter, Request, HTTPException, Query
from fastapi.responses import StreamingResponse
from loguru import logger

from app.core.redis_client import redis_manager

router = APIRouter()


@router.get("/stream-json")
async def stream_json_analysis(
    request: Request,
    match_id: Optional[str] = Query(None, description="Database match ID for Redis subscription"),
    url: Optional[str] = Query(None, description="Video URL (legacy mode - will be deprecated)"),
    token: Optional[str] = Query(None, description="Auth token (for EventSource which cannot send headers)"),
) -> StreamingResponse:
    """
    Stream real-time CV analysis results via SSE.
    
    Primary mode (RECOMMENDED):
      - Provide match_id parameter
      - Subscribes to Redis channel live_tracking:{match_id}
      - Streams data published by CV pipeline stages 3-7
    
    Legacy mode (DEPRECATED - for backward compatibility only):
      - Provide url parameter without match_id
      - Runs local CV processing (will be removed in v2.0)
      - Use this only for testing without full pipeline
    
    Args:
        match_id: Real database match ID (preferred)
        url: Video URL for legacy mode (deprecated)
    
    Returns:
        SSE stream of CV data frames
    """
    logger.info(f"SSE connection requested: match_id={match_id}, url={'provided' if url else 'none'}, auth={'yes' if token else 'no'}")
    
    # PRIMARY MODE: Redis subscription
    if match_id:
        return await _stream_from_redis(request, match_id, token=token)
    
    # LEGACY MODE: Local processing (DEPRECATED)
    elif url:
        logger.warning("SSE legacy mode used (url parameter). This will be removed in v2.0. Use match_id instead.")
        return await _stream_legacy_local(request, url)
    
    else:
        raise HTTPException(
            status_code=400, 
            detail="Either match_id or url parameter is required. Use match_id for production."
        )


async def _stream_from_redis(
    request : Request,
    match_id: str,
    token   : str | None = None,
) -> StreamingResponse:
    """
    Stream CV data from Redis pub/sub — PRIMARY production mode.

    Subscribes to TWO channels:
      live_tracking:{match_id}   — ball + events  (stage 3)
      live_players:{match_id}    — player bboxes  (stage 4)

    These are merged per frame_number so the SSE client always
    receives a complete payload containing BOTH ball and players.
    Fix for the Redis conflict described in audit item #2.

    BUG-2 FIX: token param is now forwarded here from the EventSource URL
    (?token=<jwt>) so the DB lookup can succeed. EventSource cannot send
    Authorization headers per the browser spec, so token-in-query is the
    only viable auth mechanism for SSE.
    """
    from app.core.database import db_client
    import asyncio as _asyncio

    # BUG-2 FIX: verify token if provided (EventSource sends it as ?token=<jwt>).
    # This allows the DB lookup below to run in an auth context even though
    # EventSource cannot send Authorization headers.
    if token:
        try:
            from app.core.security import decode_token
            decode_token(token, expected_type="access")  # raises if invalid/expired
        except Exception as _tok_exc:
            logger.warning(f"SSE: invalid token for match={match_id}: {_tok_exc}")
            raise HTTPException(status_code=401, detail="Invalid or expired token")

    # FIX: Retry DB check — the pipeline triggers a connect() in parallel.
    # Without a retry, the SSE endpoint fires at the exact same moment as
    # the DB connect, causing a transient RuntimeError → HTTP 500.
    _db_exc: Exception | None = None
    for _attempt in range(5):  # up to ~2.5s wait
        try:
            db = db_client.client
            match = await db.match.find_unique(where={"id": match_id})
            if not match:
                if _attempt < 4:
                    # Match may not be committed yet — wait and retry
                    await _asyncio.sleep(0.5)
                    continue
                raise HTTPException(status_code=404, detail="Match not found")
            _db_exc = None
            break
        except HTTPException:
            raise
        except Exception as exc:
            _db_exc = exc
            logger.warning(f"SSE: DB not ready yet (attempt {_attempt + 1}/5): {exc}")
            await _asyncio.sleep(0.5)
    if _db_exc is not None:
        logger.error(f"Database error: {_db_exc}")
        raise HTTPException(status_code=500, detail="Database unavailable")

    async def generate() -> AsyncGenerator[str, None]:
        yield f"data: {json.dumps({'type': 'connected', 'match_id': match_id})}\n\n"

        await redis_manager.connect()

        # ── Subscribe to Redis channels ────────────────────────────────────
        ball_pubsub   = await redis_manager.subscribe(f"live_tracking:{match_id}")
        player_pubsub = await redis_manager.subscribe(f"live_players:{match_id}")
        events_pubsub = await redis_manager.subscribe(f"match:{match_id}:events")

        if ball_pubsub is None or player_pubsub is None:
            yield f"data: {json.dumps({'type': 'error', 'message': 'Redis unavailable'})}\n\n"
            return

        # ── Shared async queue ────────────────────────────────────────────────
        _SENTINEL = object()
        q: asyncio.Queue = asyncio.Queue(maxsize=512)

        async def _listen(pubsub, tag: str) -> None:
            """Drain one Redis pubsub channel into the shared queue."""
            try:
                async for message in pubsub.listen():
                    if message.get("type") != "message":
                        continue
                    try:
                        data = json.loads(message["data"])
                    except (json.JSONDecodeError, TypeError):
                        continue
                    await q.put((tag, data))
            except Exception as exc:
                logger.debug(f"Redis listener ({tag}) exited: {exc}")
            finally:
                await q.put(_SENTINEL)

        t_ball   = asyncio.create_task(_listen(ball_pubsub,   "ball"))
        t_player = asyncio.create_task(_listen(player_pubsub, "player"))
        t_events = asyncio.create_task(_listen(events_pubsub, "event")) if events_pubsub else None

        # ── Per-frame merge buffer ─────────────────────────────────────────────
        # frame_no → {ball, players, events, _has_ball, _has_players, _arrived_at}
        frame_buffer: dict[int, dict] = {}
        MERGE_TTL_S   = 0.08
        NO_DATA_TTL_S = 600.0  # 10 min — CPU inference on a full match can take several minutes
        sentinel_count = 0
        # BUG-3 FIX: count active listeners so we don't exit prematurely.
        # Previously hardcoded to 2 — but we subscribe to 3 channels
        # (live_tracking, live_players, match:events). When live_players
        # goes quiet first the 2nd sentinel was hit and SSE closed before
        # CV data finished streaming.
        _active_listeners = 3 if t_events else 2
        last_data_at   = time.monotonic()

        def _ingest(is_ball: bool, data: dict) -> list[dict]:
            """Merge one message; return list of complete frames ready to emit.

            LiveCVPipeline publishes the FULL frame (ball + players + events)
            to live_tracking in one message. Emit it immediately — no merge wait.
            The live_players channel carries a players-only copy; if it arrives
            for a frame already emitted, just discard it.
            """
            fno = data.get("frame_number", -1)
            if fno < 0:
                return []

            # live_tracking message: has the complete payload — emit immediately
            if is_ball:
                out = {
                    "match_id"    : match_id,
                    "type"        : "frame",
                    "frame_number": fno,
                    "timestamp"   : data.get("timestamp", 0),
                    "video_time"  : data.get("video_time"),
                    "fps"         : data.get("fps"),
                    "ball"        : data.get("ball"),
                    "players"     : data.get("players") or [],
                    "events"      : data.get("events") or [],
                }
                # Remove from buffer if it was pre-created by the player channel
                frame_buffer.pop(fno, None)
                return [out]

            # live_players message: players-only update
            # If the frame was already emitted (not in buffer), discard.
            # If not yet emitted, store and wait for live_tracking.
            if fno in frame_buffer:
                buf = frame_buffer[fno]
                if data.get("players") is not None:
                    buf["players"] = data["players"]
                buf["_has_players"] = True
                # Flush if we've waited long enough
                waited = time.monotonic() - buf["_arrived_at"]
                if waited >= MERGE_TTL_S:
                    out = {k: v for k, v in frame_buffer.pop(fno).items() if not k.startswith("_")}
                    return [out]
            else:
                # Pre-create buffer entry in case live_tracking arrives later
                frame_buffer[fno] = {
                    "match_id"    : match_id,
                    "type"        : "frame",
                    "frame_number": fno,
                    "timestamp"   : data.get("timestamp", 0),
                    "ball"        : None,
                    "players"     : data.get("players") or [],
                    "events"      : [],
                    "_has_ball"   : False,
                    "_has_players": True,
                    "_arrived_at" : time.monotonic(),
                }
            return []

        def _flush_stale() -> list[dict]:
            """Flush partial frames that have waited longer than MERGE_TTL_S."""
            cutoff = time.monotonic() - MERGE_TTL_S
            stale  = [fno for fno, buf in frame_buffer.items() if buf["_arrived_at"] < cutoff]
            flushed = []
            for fno in stale:
                buf = frame_buffer.pop(fno)
                out = {k: v for k, v in buf.items() if not k.startswith("_")}
                flushed.append(out)
            return sorted(flushed, key=lambda x: x["frame_number"])

        try:
            logger.info(f"SSE merge loop: live_tracking + live_players → {match_id}")
            last_flush = time.monotonic()

            while True:
                # Check client disconnect without blocking
                if await request.is_disconnected():
                    break

                # Pull next item from queue with a short timeout for TTL flush
                try:
                    item = await asyncio.wait_for(q.get(), timeout=MERGE_TTL_S)
                except asyncio.TimeoutError:
                    item = None

                if item is None:
                    # asyncio.TimeoutError path — flush stale partials and send keepalive
                    for frame in _flush_stale():
                        yield f"data: {json.dumps(frame)}\n\n"
                        last_data_at = time.monotonic()
                    # SSE keepalive comment: keeps browser connection open
                    yield ": keepalive\n\n"
                    # Check if pipeline has stalled (no data in NO_DATA_TTL_S seconds)
                    if time.monotonic() - last_data_at > NO_DATA_TTL_S:
                        logger.warning(f"SSE stall detected for {match_id}: no data in {NO_DATA_TTL_S}s")
                        yield f"data: {json.dumps({'type': 'error', 'message': 'CV pipeline stalled — no data received. The pipeline may still be starting up. Please wait or retry.'})}\n\n"
                        break
                    continue

                # BUG-3 FIX: Use sentinel object (not None) to detect listener-done.
                # Use _active_listeners (2 or 3) instead of hardcoded 2.
                if item is _SENTINEL:
                    sentinel_count += 1
                    if sentinel_count >= _active_listeners:
                        # All listeners are done — flush remaining and exit
                        for frame in _flush_stale():
                            yield f"data: {json.dumps(frame)}\n\n"
                        break
                    continue

                # Real messages are (tag, dict) tuples
                if not isinstance(item, tuple):
                    continue

                tag, data = item
                last_data_at = time.monotonic()

                msg_type = data.get("type")

                # Forward shot events directly to frontend (no merge needed)
                if tag == "event" or msg_type == "match_event":
                    yield f"data: {json.dumps({'type': 'shot_event', **data})}\n\n"
                    continue

                if msg_type == "complete":
                    for frame in _flush_stale():
                        yield f"data: {json.dumps(frame)}\n\n"
                    yield f"data: {json.dumps({'type': 'complete', 'match_id': match_id, 'notice': data.get('notice')})}\n\n"
                    logger.info(f"SSE: pipeline complete for {match_id}")
                    break
                if msg_type == "error":
                    yield f"data: {json.dumps({'type': 'error', 'message': data.get('message', 'CV pipeline error')})}\n\n"
                    break
                if msg_type == "status":
                    yield f"data: {json.dumps(data)}\n\n"
                    continue
                if msg_type == "metadata":
                    yield f"data: {json.dumps(data)}\n\n"
                    continue

                is_ball = (tag == "ball")
                for frame in _ingest(is_ball, data):
                    yield f"data: {json.dumps(frame)}\n\n"

                # Periodic stale flush
                now = time.monotonic()
                if now - last_flush >= MERGE_TTL_S:
                    last_flush = now
                    for frame in _flush_stale():
                        yield f"data: {json.dumps(frame)}\n\n"

        except Exception as exc:
            logger.error(f"SSE merge error: {exc}")
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"
        finally:
            if t_events: t_events.cancel()
            t_ball.cancel(); t_player.cancel()
            try:
                await ball_pubsub.unsubscribe(f"live_tracking:{match_id}")
                await ball_pubsub.aclose()
                await player_pubsub.unsubscribe(f"live_players:{match_id}")
                await player_pubsub.aclose()
                if events_pubsub:
                    await events_pubsub.unsubscribe(f"match:{match_id}:events")
                    await events_pubsub.aclose()
            except Exception:
                pass
            logger.info(f"SSE merge closed: {match_id}")

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control"             : "no-cache",
            "Connection"                : "keep-alive",
            "X-Accel-Buffering"         : "no",
            "Access-Control-Allow-Origin": "*",
        },
    )


async def _stream_legacy_local(
    request: Request,
    video_url: str,
) -> StreamingResponse:
    """
    Legacy local CV processing mode.
    
    DEPRECATED: This will be removed in v2.0.
    Use match_id mode with full CV pipeline instead.
    
    This is kept only for backward compatibility and testing.
    """
    from urllib.parse import unquote
    
    # Generate temporary match ID
    match_id = f"legacy_{int(time.time())}"
    logger.warning(f"Legacy SSE mode using temp ID: {match_id}")
    
    async def generate() -> AsyncGenerator[str, None]:
        # Send connection confirmation
        yield f"data: {json.dumps({'type': 'connected', 'match_id': match_id, 'mode': 'legacy'})}\n\n"
        yield f"data: {json.dumps({'type': 'status', 'message': '⚠️ Legacy mode - use match_id for production'})}\n\n"
        
        try:
            # Import legacy processing (to be removed in v2.0)
            from .sse_legacy import process_video_legacy
            decoded_url = unquote(video_url)
            
            async for frame_data in process_video_legacy(decoded_url, match_id, request):
                yield f"data: {json.dumps(frame_data)}\n\n"
                
        except Exception as exc:
            logger.error(f"Legacy SSE error: {exc}")
            yield f"data: {json.dumps({'type': 'error', 'message': f'Legacy processing failed: {exc}'})}\n\n"
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        }
    )


@router.get("/live-view/{match_id}")
async def live_view(request: Request, match_id: str, token: str = Query(...)) -> StreamingResponse:
    """The live picture with players and ball drawn in, as motion JPEG for an <img>.

    It runs a few seconds behind the camera, exactly as far as the analysis, so
    picture, shots and score belong together."""
    from app.core.security import decode_token
    from app.cv.live_pipeline import get_live_pipeline
    try:
        decode_token(token, expected_type="access")
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid or expired token") from exc

    async def pictures() -> AsyncGenerator[bytes, None]:
        shown, clock = -1.0, None              # clock: wall time minus match time
        idle = 0.0
        while idle < 60 and not await request.is_disconnected():
            pipe = get_live_pipeline(match_id)
            todo = [p for p in list(pipe.preview) if p[0] > shown] if pipe else []
            if not todo:
                idle += 0.05
                await asyncio.sleep(0.05)
                continue
            idle, now = 0.0, time.monotonic()
            # pictures are finished in groups; spread them out evenly again
            if clock is None or now - clock > todo[-1][0] + 1.0 or todo[-1][0] - (now - clock) > 4.0:
                clock = now - todo[0][0] + 0.7
            t, jpg = todo[0]
            late = now - (clock + t)
            if late < 0:
                await asyncio.sleep(min(0.2, -late))
                continue
            for t2, j2 in todo:                # skip what should have been shown already
                if clock + t2 <= now:
                    t, jpg = t2, j2
            shown = t
            yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpg)).encode() \
                + b"\r\n\r\n" + jpg + b"\r\n"

    return StreamingResponse(pictures(), media_type="multipart/x-mixed-replace; boundary=frame",
                             headers={"Cache-Control": "no-store", "Content-Encoding": "identity"})


@router.get("/stream-events")
async def stream_match_events(
    request: Request,
    match_id: str,
) -> StreamingResponse:
    """
    Stream match events (shots, rallies, points) via SSE.
    
    Subscribes to Redis channel: match:{match_id}:events
    Published by Stage 7 (Event Recognition).
    """
    async def generate() -> AsyncGenerator[str, None]:
        await redis_manager.connect()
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


@router.get("/stream-stats")
async def stream_live_stats(
    request: Request,
    match_id: str,
) -> StreamingResponse:
    """
    Stream live statistics updates via SSE.
    
    Subscribes to Redis channel: match:{match_id}:stats
    Published by Stage 8 (Analytics) every 5 seconds.
    """
    async def generate() -> AsyncGenerator[str, None]:
        await redis_manager.connect()
        pubsub = await redis_manager.subscribe(f"match:{match_id}:stats")
        
        # Send cached stats immediately on connect
        cached = await redis_manager.get(f"analytics:summary:{match_id}")
        if cached:
            yield f"data: {json.dumps({'type': 'stats_snapshot', 'data': cached})}\n\n"
        
        try:
            async for message in pubsub.listen():
                if await request.is_disconnected():
                    break
                if message["type"] == "message":
                    yield f"data: {json.dumps({'type': 'stats_update', 'data': json.loads(message['data'])})}\n\n"
        finally:
            await pubsub.unsubscribe(f"match:{match_id}:stats")
            await pubsub.aclose()
    
    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
        }
    )
