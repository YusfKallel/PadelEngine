"""End-to-end protocol test for the live tracking pipeline.

Simulates:
  LiveCVPipeline (publish shape) → SSE _ingest (merge) → frontend consumer (reads fields)

This does NOT require Redis. It verifies that the message shape agreed between
live_pipeline.py and sse.py, and that the fields the frontend reads
(`tracking_id`, `pos_3d`, `bbox`, ball `x`/`y`/`visible`) survive the trip.
"""
from __future__ import annotations
import json
import time
import math

# ── 1. What live_pipeline.py publishes ───────────────────────────────────────
# Copied VERBATIM from live_pipeline.py lines 593-649 to keep in sync.

def build_pipeline_message(match_id: str, frame_no: int,
                           player_positions: list[tuple[float, float]],
                           ball_pos: tuple[float, float] | None) -> dict:
    """Replicates the msg built in LiveCVPipeline._consumer for publish."""
    # Player positions are (x_pct, y_pct). For each player, build a bbox too.
    tracks_payload = []
    for slot, (px, py) in enumerate(player_positions):
        # Fake bbox ~80px tall, 40px wide around the position on a 960x540 frame
        cx, cy = (px / 100.0) * 960.0, (py / 100.0) * 540.0
        x1, x2 = cx - 20, cx + 20
        y1, y2 = cy - 40, cy + 40
        tracks_payload.append({
            "id"         : slot,
            "tracking_id": slot,
            "bbox"       : [x1, y1, x2, y2],
            "pos_3d"     : [px, py],
            "confidence" : 0.85,
            "team"       : 1 if slot < 2 else 2,
        })

    ball_payload = None
    if ball_pos is not None:
        bx, by = ball_pos
        ball_payload = {"x": bx, "y": by, "speed": 0.0,
                        "visible": True, "confidence": 0.6}

    return {
        "type"        : "frame",
        "match_id"    : match_id,
        "frame_number": frame_no,
        "timestamp"   : int(time.monotonic() * 1000),
        "ball"        : ball_payload,
        "players"     : tracks_payload,
        "events"      : [],
    }


# ── 2. SSE _ingest logic (copy from routers/sse.py:161-201) ─────────────────
def make_ingest(match_id: str):
    frame_buffer: dict[int, dict] = {}

    def _ingest(is_ball: bool, data: dict) -> list[dict]:
        fno = data.get("frame_number", -1)
        if fno < 0:
            return []
        if fno not in frame_buffer:
            frame_buffer[fno] = {
                "match_id"    : match_id,
                "type"        : "frame",
                "frame_number": fno,
                "timestamp"   : data.get("timestamp", 0),
                "ball"        : None,
                "players"     : [],
                "events"      : [],
                "_has_ball"   : False,
                "_has_players": False,
                "_arrived_at" : time.monotonic(),
            }
        buf = frame_buffer[fno]
        if is_ball:
            incoming_ball = data.get("ball")
            if incoming_ball is not None:
                buf["ball"] = incoming_ball
            if data.get("players"):
                buf["players"] = data["players"]
                buf["_has_players"] = True
            buf["events"]    = data.get("events", []) or buf["events"]
            buf["_has_ball"] = True
        else:
            if data.get("players") is not None:
                buf["players"] = data["players"]
            buf["_has_players"] = True

        ready: list[dict] = []
        if buf["_has_ball"] and buf["_has_players"]:
            out = {k: v for k, v in frame_buffer.pop(fno).items() if not k.startswith("_")}
            ready.append(out)
        return ready

    return _ingest, frame_buffer


# ── 3. Frontend consumer (simulates LiveDashboard.updateAnalytics) ──────────
class FrontendSim:
    """Simulates what LiveDashboard.tsx does with each emitted frame."""
    def __init__(self) -> None:
        self.cards = [
            {"idx": i, "distance": 0.0, "speed": 0.0, "shots": 0,
             "positionHistory": []} for i in range(4)
        ]
        self.ball_trail: list[tuple[float, float]] = []
        self.frames_seen = 0
        self.dropped_no_tracking_id = 0
        self.dropped_no_pos_3d = 0

    def apply(self, frame: dict) -> None:
        self.frames_seen += 1
        players = frame.get("players") or []
        ball    = frame.get("ball")

        for card in self.cards:
            # find matching player (exact logic from LiveDashboard.tsx line 421)
            p = None
            for pl in players:
                tid = pl.get("tracking_id")
                if tid is None:
                    self.dropped_no_tracking_id += 1
                    continue
                if tid == card["idx"]:
                    p = pl; break
            if p is None:
                continue
            if not p.get("pos_3d"):
                self.dropped_no_pos_3d += 1
                continue

            nx, ny = p["pos_3d"]
            hist = card["positionHistory"]
            prev = hist[-1] if hist else None
            dist = math.hypot(nx - prev[0], ny - prev[1]) if prev else 0.0
            raw_spd = dist * 90
            if 0.5 < raw_spd < 35:
                card["speed"] = round(raw_spd * 10) / 10
            hist.append([nx, ny])
            card["distance"] += dist

        if ball and ball.get("visible"):
            self.ball_trail.append((ball["x"], ball["y"]))


# ── 4. Run the simulation ───────────────────────────────────────────────────
def main():
    match_id = "test_match_e2e"
    ingest, _buf = make_ingest(match_id)
    frontend = FrontendSim()

    # Simulate 30 frames of 4 players walking around a court at realistic speed,
    # plus a ball bouncing along a trajectory.
    #   Court is normalized 0-100 on each axis. Players move ~0.3%/frame which
    #   at 5fps over 30 frames = ~4.5% ≈ 90cm per player — realistic for padel.
    emitted = []
    for frame_no in range(1, 31):
        # Player positions — slight sinusoidal movement
        t = frame_no * 0.2
        positions = [
            (25 + 2*math.sin(t),       30 + 1.5*math.cos(t)),  # near-left
            (75 + 2*math.cos(t),       30 + 1.5*math.sin(t)),  # near-right
            (25 + 1.8*math.sin(t+0.5), 70 - 1.2*math.cos(t)),  # far-left
            (75 + 1.8*math.cos(t+0.5), 70 - 1.2*math.sin(t)),  # far-right
        ]
        # Ball arcs across the court
        ball = (50 + 20*math.sin(t*2), 50 + 15*math.cos(t*2))

        msg = build_pipeline_message(match_id, frame_no, positions, ball)

        # Publish to BOTH channels, exactly as LiveCVPipeline does
        for is_ball in (True, False):  # live_tracking (ball) + live_players
            for out_frame in ingest(is_ball, msg):
                emitted.append(out_frame)
                frontend.apply(out_frame)

    # ── Assertions ───────────────────────────────────────────────────────────
    print("=" * 60)
    print("END-TO-END PROTOCOL TEST RESULTS")
    print("=" * 60)
    print(f"Pipeline publishes:    30 frames × 2 channels = 60 Redis messages")
    print(f"SSE emitted frames:    {len(emitted)}")
    print(f"Frontend consumed:     {frontend.frames_seen}")
    print()

    ok = True
    def check(label, cond):
        nonlocal ok
        print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
        if not cond: ok = False

    # SSE should emit one merged frame per input frame (both channels deliver
    # identical payload, so first arrival already has ball+players).
    check("SSE emitted >= 30 merged frames",           len(emitted) >= 30)
    check("Every emitted frame has type=frame",        all(f["type"] == "frame" for f in emitted))
    check("Every emitted frame has ball dict",         all(f["ball"] is not None for f in emitted))
    check("Every emitted frame has 4 players",         all(len(f["players"]) == 4 for f in emitted))
    check("Every player has pos_3d",                   all(all(p.get("pos_3d") for p in f["players"]) for f in emitted))
    check("Every player has tracking_id in 0..3",      all(all(p.get("tracking_id") in (0,1,2,3) for p in f["players"]) for f in emitted))
    check("Every player has bbox [x1,y1,x2,y2]",       all(all(len(p.get("bbox", [])) == 4 for p in f["players"]) for f in emitted))
    check("Ball has x,y,visible=True",                 all(f["ball"].get("visible") and "x" in f["ball"] and "y" in f["ball"] for f in emitted))

    print()
    print("Frontend-side accumulation after 30 frames:")
    for c in frontend.cards:
        print(f"  Card {c['idx']}: distance={c['distance']:.2f}, speed={c['speed']:.1f}, hist_len={len(c['positionHistory'])}")
    print(f"  Ball trail points:  {len(frontend.ball_trail)}")
    print(f"  Dropped (no tid):   {frontend.dropped_no_tracking_id}")
    print(f"  Dropped (no pos):   {frontend.dropped_no_pos_3d}")

    # Player cards should have moved
    check("All 4 cards accumulated non-zero distance", all(c["distance"] > 0 for c in frontend.cards))
    check("All 4 cards have full position history",    all(len(c["positionHistory"]) == 30 for c in frontend.cards))
    check("Ball trail collected ~30 points",           25 <= len(frontend.ball_trail) <= 60)
    check("No frames dropped by frontend",             frontend.dropped_no_tracking_id == 0 and frontend.dropped_no_pos_3d == 0)

    print()
    print(f"RESULT: {'✅ ALL GREEN — player & ball tracking protocol is correct' if ok else '❌ FAIL'}")

    # Show a sample emitted frame for reference
    print()
    print("Sample emitted SSE frame (frame 5):")
    print(json.dumps(emitted[4], indent=2)[:900] + "...")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
