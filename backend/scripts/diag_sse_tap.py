"""Open the SSE endpoint exactly like the browser does and print every frame.

If Redis-tap shows messages but this script sees nothing, the issue is
the SSE endpoint (merging/routing). If BOTH tap scripts show data but the
browser still shows nothing, the issue is in the frontend.

Usage:
    python scripts/diag_sse_tap.py <match_id> [--host http://localhost:8000]
"""
from __future__ import annotations
import asyncio
import json
import sys
import argparse

try:
    import httpx
except ImportError:
    print("Run: pip install httpx"); sys.exit(1)


async def main(match_id: str, host: str) -> None:
    url = f"{host.rstrip('/')}/api/v1/stream-json?match_id={match_id}"
    print(f"[sse] opening {url}")

    n_frames = 0
    n_status = 0
    n_other = 0
    n_bytes = 0
    last_frame_print = 0

    async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=5.0)) as client:
        async with client.stream("GET", url, headers={"Accept": "text/event-stream"}) as r:
            print(f"[sse] HTTP {r.status_code}  content-type={r.headers.get('content-type')}")
            if r.status_code != 200:
                body = await r.aread()
                print(f"[sse] ERROR body: {body[:500]}")
                return

            async for line in r.aiter_lines():
                n_bytes += len(line) + 1
                if not line.startswith("data:"):
                    continue
                try:
                    d = json.loads(line[5:].strip())
                except Exception:
                    continue

                mtype = d.get("type", "?")
                if mtype == "frame":
                    n_frames += 1
                    fno = d.get("frame_number")
                    players = d.get("players") or []
                    ball = d.get("ball")
                    if n_frames <= 3:
                        print(f"[sse] FRAME #{n_frames}  no={fno}  "
                              f"players={len(players)}  ball={'yes' if ball else 'no'}")
                        # Show first frame's first player in full
                        if players:
                            print(f"      player[0]: {json.dumps(players[0])}")
                        if ball:
                            print(f"      ball: {json.dumps(ball)}")
                    elif n_frames - last_frame_print >= 5:
                        last_frame_print = n_frames
                        print(f"[sse] …{n_frames} frames  no={fno}  "
                              f"players={len(players)}  ball={'yes' if ball else 'no'}")
                elif mtype in ("status", "connected", "metadata", "buffering",
                               "buffer_ready", "models_ready", "court_ready"):
                    n_status += 1
                    print(f"[sse] {mtype}: {d.get('message') or ''}")
                elif mtype == "complete":
                    print(f"[sse] COMPLETE — total frames: {n_frames}")
                    break
                elif mtype == "error":
                    print(f"[sse] ERROR: {d.get('message')}")
                    break
                else:
                    n_other += 1
                    print(f"[sse] other[{mtype}]: {json.dumps(d)[:200]}")

    print()
    print(f"[sse] SUMMARY: {n_frames} frame events, {n_status} status events, "
          f"{n_other} other, {n_bytes} bytes total")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("match_id")
    ap.add_argument("--host", default="http://localhost:8000")
    ns = ap.parse_args()
    try:
        asyncio.run(main(ns.match_id, ns.host))
    except KeyboardInterrupt:
        print("\n[sse] stopped")
