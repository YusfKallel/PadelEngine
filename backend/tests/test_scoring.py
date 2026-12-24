"""Automatic score: rules, self-correction, serve detection, fast networks."""
import random
from pathlib import Path

import numpy as np
import pytest

from app.cv.scoring import ScoreKeeper, Serve, ServeFinder, State, play


def _play(s, *teams):
    for t in teams:
        s = play(s, t)
    return s


def test_game_deuce_and_golden_point():
    s = _play(State(), 1, 1, 1, 2, 2, 2)
    assert s.pts == (3, 3)
    assert _play(s, 1).pts == (4, 3) and _play(s, 1, 2).pts == (3, 3)
    assert _play(s, 1, 1).games == (1, 0)
    assert _play(s._replace(golden=True), 2).games == (0, 1)


def test_serve_and_ends_follow_the_rules():
    s = State(server=1, near=1)
    assert s.right_side and not play(s, 2).right_side
    one = _play(s, 1, 1, 1, 1)
    assert (one.server, one.near) == (2, 2)              # change of ends after game 1
    two = _play(one, 1, 1, 1, 1)
    assert (two.server, two.near) == (1, 2)              # ... but not after game 2


def test_tie_break_and_match_end():
    s = State(games=(6, 6))
    assert [_play(s, *([1] * n)).serving for n in range(5)] == [1, 2, 2, 1, 1]
    done = _play(s, *([1] * 7))
    assert done.sets == ((7, 6),) and done.games == (0, 0)
    assert _play(done, *([1] * 24)).over


def _match(seed, read=1.0, right=1.0, miss_serve=0.0, faults=0.0):
    r, true, k, t = random.Random(seed), State(server=1 + seed % 2), ScoreKeeper(), 0.0
    k.P_WINNER = 0.97
    while not true.over:
        while True:
            t += 18
            if r.random() >= miss_serve:
                k.serve(Serve(t, true.serving == true.near, true.right_side, true.serving))
            if r.random() >= faults:
                break
            k.rally({"start": t, "end": t + 0.5, "shots": 1, "winner_team": None})
            t -= 10
        w = r.choice((1, 2))
        seen = None if r.random() > read else w if r.random() < right else 3 - w
        k.rally({"start": t, "end": t + 8, "shots": 6, "winner_team": seen})
        t += 8
        true = play(true, w)
    k.settle(t + 60)
    return true, k.best()[0]


@pytest.mark.parametrize("seed", range(3))
def test_whole_match_with_faults_and_missed_serves(seed):
    true, got = _match(seed, miss_serve=0.05, faults=0.12)
    assert got.sets == true.sets


def test_correction_is_the_new_starting_point():
    k = ScoreKeeper()
    k.correct([{"t1": 6, "t2": 3}], {"t1": 2, "t2": 1}, "30", "40")
    s = k.snapshot()
    assert (s["sets"], s["currentSet"], s["p1"], s["p2"]) == ([{"t1": 6, "t2": 3}], {"t1": 2, "t2": 1}, "30", "40")


def _run(finder, frames, shots=()):
    out, last = [], -1e9
    for t, pos in frames:
        now = [s for s in shots if t - 0.07 < s["t"] <= t]
        r = finder.push(t, 0, {k: {"world": p} for k, p in pos.items()}, now, last)
        last = max([last, *(s["t"] for s in now)])
        if r:
            out.append(r)
    return out


def test_serve_is_recognised_with_and_without_the_hit():
    line_up = {0: (7.0, 17.6), 1: (2.5, 12.5), 2: (3.0, 3.0), 3: (7.5, 3.5)}   # server near, right side
    frames = [(i / 15, line_up) for i in range(40)]
    hit = [{"t": 40 / 15, "player_id": 0, "side": 1}]
    got = _run(ServeFinder(), frames + [(40 / 15, line_up)], hit)
    assert len(got) == 1 and got[0].near and got[0].right and got[0].team == 1
    run = [((40 + i) / 15, {**line_up, 0: (7.0, 17.6 - 0.25 * i)}) for i in range(20)]
    assert len(_run(ServeFinder(), frames + run)) == 1


def test_rally_positions_are_not_a_serve():
    # both at the net against two at the back, everybody still, ball just hit
    pos = {0: (3.0, 13.0), 1: (7.0, 13.0), 2: (3.0, 2.5), 3: (7.0, 2.5)}
    assert not _run(ServeFinder(), [(i / 15, pos) for i in range(90)])
    # one player deep, but the ball was hit a moment ago
    pos = {0: (7.0, 17.5), 1: (2.5, 12.5), 2: (3.0, 3.0), 3: (7.5, 3.5)}
    shots = [{"t": i, "player_id": 2 if i % 2 else 0, "side": -1 if i % 2 else 1} for i in range(0, 7)]
    assert not _run(ServeFinder(), [(i / 15, pos) for i in range(90)], shots)


def test_fast_networks_agree_with_the_original():
    torch = pytest.importorskip("torch")
    pytest.importorskip("openvino")
    root = Path(__file__).resolve().parents[2] / "weights"
    if not (root / "fast" / "ball.onnx").exists():
        pytest.skip("converted networks not present")
    import tempfile

    from app.cv.models.accel import BallNet, PersonNet
    from app.cv.models.tracknetv3 import TrackNet
    cache = Path(tempfile.mkdtemp())
    z = np.load(root / "fast" / "selftest.npz")
    ck = torch.load(root / "ball_detection" / "TrackNet_best.pt", map_location="cpu", weights_only=False)
    m = TrackNet(in_dim=27, out_dim=8)
    m.load_state_dict(ck["model"])
    m.eval()
    x = torch.from_numpy(z["ball"][None].astype(np.float32) / 255)
    with torch.inference_mode():
        assert float((m(x) - BallNet(root / "fast", cache)(x)).abs().max()) < 0.02
    boxes = PersonNet(root / "fast", cache).predict([z["person"]])[0].boxes
    assert 4 <= len(boxes.conf) <= 14
