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
    golden = _play(State(rule="golden"), 1, 1, 1, 2, 2, 2)
    assert golden.deciding and golden.right_side is None     # the receivers choose the side
    assert _play(golden, 2).games == (0, 1)


def test_star_point_comes_at_the_third_deuce():
    s = _play(State(rule="star"), 1, 1, 1, 2, 2, 2)
    assert (s.deuces, s.deciding) == (1, False) and _play(s, 1, 1).games == (1, 0)
    s = _play(s, 1, 2)
    assert (s.deuces, s.deciding) == (2, False) and _play(s, 2, 2).games == (0, 1)
    s = _play(s, 2, 1)
    assert s.pts == (3, 3) and s.deciding and s.right_side is None
    assert _play(s, 2).games == (0, 1) and _play(s, 1).games == (1, 0)
    assert _play(s, 2).deuces == 0
    assert not _play(State(rule="star", games=(6, 6)), *([1, 2] * 5)).deciding    # tie-break: two clear


def test_deciding_point_is_shown_and_the_side_is_not_held_against_it():
    k = ScoreKeeper("golden")
    k.correct([], {"t1": 0, "t2": 0}, "40", "40")
    assert k.snapshot()["decidingPoint"] == "golden"
    odds = lambda right: _odds(k, right)
    assert odds(True) == pytest.approx(odds(False))
    a = ScoreKeeper("advantage")
    a.correct([], {"t1": 0, "t2": 0}, "40", "40")
    assert a.snapshot()["decidingPoint"] is None


def _odds(k, right):
    import copy
    c = copy.deepcopy(k)
    c.serve(Serve(10.0, True, right))
    return c.best()[1]


@pytest.mark.parametrize("rule", ["advantage", "golden", "star"])
def test_whole_match_in_each_system(rule):
    for seed in range(3):
        true, got = _match(seed, rule=rule, given=rule)
        assert got.sets == true.sets
    true, got = _match(7, rule=rule)                         # nobody said which system
    assert got.sets == true.sets


def _serve_twice(k, second_right):
    """Two serves nobody returned, then the line-up for what comes next."""
    k.serve(Serve(0.0, True, True, 1))
    for t in (0.0, 9.0):
        k.rally({"start": t, "end": t + 0.5, "shots": 1, "winner_team": None})
        k.serve(Serve(t + 8, True, True if t == 0 else second_right, 1))
    return sum(p for s, p in k.p.items() if s.pts == (1, 0)), sum(p for s, p in k.p.items() if s.pts == (0, 1))


def test_unreturned_serve_and_double_fault():
    k = ScoreKeeper()
    k.serve(Serve(0.0, True, True, 1))
    k.rally({"start": 0.0, "end": 0.5, "shots": 1, "winner_team": None})
    k.serve(Serve(18.0, True, False, 1))
    won, lost = (sum(p for s, p in k.p.items() if s.pts == x and s.server == 1) for x in ((1, 0), (0, 1)))
    assert won > lost                                        # straight to the next point: server's
    won, lost = _serve_twice(ScoreKeeper(), False)
    assert lost > won                                        # after a fault: receivers'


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


def _match(seed, read=1.0, right=1.0, miss_serve=0.0, faults=0.0, rule="advantage", given=None):
    r, true, k, t = random.Random(seed), State(server=1 + seed % 2, rule=rule), ScoreKeeper(given), 0.0
    k.P_WINNER = 0.97
    while not true.over:
        while True:
            t += 18
            if r.random() >= miss_serve:
                side = r.random() < 0.5 if true.right_side is None else true.right_side
                k.serve(Serve(t, true.serving == true.near, side, true.serving))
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
