"""Subscribe to the two live tracking channels and print every message.

Run this in a separate terminal while processing a match. It proves whether
the LiveCVPipeline is actually publishing to Redis.

Usage:
    # From the backend/ directory, with venv active:
    python scripts/diag_redis_tap.py <match_id>

If messages print → the backend is fine, the issue is SSE or frontend.
If nothing prints → the pipeline isn't publishing (or isn't running at all).
"""
from __future__ import annotations
import asyncio
import json
import sys
import os

import redis.asyncio as aioredis


async def main(match_id: str) -> None:
    url = os.environ.get("REDIS_URL", "redis://localhost:6379/0")
    r = aioredis.from_url(url, decode_responses=True)
    pubsub = r.pubsub()

    ch_tracking = f"live_tracking:{match_id}"
    ch_players  = f"live_players:{match_id}"
    await pubsub.subscribe(ch_tracking, ch_players)

    print(f"[diag] connected to {url}")
    print(f"[diag] subscribed to {ch_tracking!r} and {ch_players!r}")
    print(f"[diag] waiting for messages… (Ctrl-C to stop)\n")

    counts = {ch_tracking: 0, ch_players: 0}
    last_frame_nos = {ch_tracking: -1, ch_players: -1}
    last_summary = asyncio.get_event_loop().time()

    async for msg in pubsub.listen():
        if msg["type"] != "message":
            continue
        ch = msg["channel"]
        counts[ch] = counts.get(ch, 0) + 1
        try:
            data = json.loads(msg["data"])
        except Exception:
            print(f"[{ch}] NON-JSON: {msg['data']!r}"); continue

        fno = data.get("frame_number")
        mtype = data.get("type", "?")
        if mtype in ("status", "complete", "error"):
            print(f"[{ch}] {mtype}: {data.get('message', '')}")
            continue

        players = data.get("players") or []
        ball = data.get("ball")
        # Print first frame on each channel verbatim, then just summarize
        if counts[ch] <= 2:
            print(f"[{ch}] FIRST: frame={fno} players={len(players)} "
                  f"ball={'yes' if ball else 'no'}")
            print(json.dumps(data, indent=2)[:800])
            print("---")
        else:
            # brief one-liner
            if fno is not None and fno != last_frame_nos[ch]:
                last_frame_nos[ch] = fno
            # Every second, print a summary
            now = asyncio.get_event_loop().time()
            if now - last_summary >= 1.0:
                last_summary = now
                print(f"[tap] live_tracking={counts[ch_tracking]} msgs, "
                      f"live_players={counts[ch_players]} msgs, "
                      f"last_frame={fno} players={len(players)} "
                      f"ball={'yes' if ball else 'no'}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python scripts/diag_redis_tap.py <match_id>")
        sys.exit(1)
    asyncio.run(main(sys.argv[1]))
