"""Tests of the match analysis that need neither model weights nor a video.

    cd backend && python -m pytest tests/test_match_analysis.py --noconftest
"""
import math

import cv2
import numpy as np
import pytest

from app.cv import court
from app.cv.players import PlayerTracker
from app.cv.rally import Contact, PadelAutoScorer, RallyTracker, Sample, clean_ball, find_contacts

W, H = 1280, 720


def _camera(f=1500.0, height=7.5, back=11.0, pitch=24.0) -> np.ndarray:
    """3x4 camera behind the near end, z up."""
    a = math.radians(pitch)
    R = np.array([[1, 0, 0], [0, math.sin(a), -math.cos(a)], [0, -math.cos(a), -math.sin(a)]])
    R[1] = [0, math.sin(a), -math.cos(a)]
    C = np.array([5.0, 20.0 + back, height])
    K = np.array([[f, 0, W / 2], [0, f, H / 2], [0, 0, 1.0]])
    return K @ np.c_[R, -R @ C]


@pytest.fixture(scope="module")
def view() -> court.CourtView:
    P = _camera()
    return court.CourtView(np.linalg.inv(P[:, [0, 1, 3]]), (W, H), "test", 0.0)


def _px(P, x, y, z=0.0):
    q = P @ np.array([x, y, z, 1.0])
    return q[0] / q[2], q[1] / q[2]


# ── court ────────────────────────────────────────────────────────────────────
def test_service_lines_are_where_padel_has_them():
    assert court.NEAR_SERVICE_Y - court.NET_Y == pytest.approx(6.95)
    assert court.NET_Y - court.FAR_SERVICE_Y == pytest.approx(6.95)


def test_calibration_recovers_metres_despite_sloppy_clicks(view):
    pts = view.to_image(court.COURT_POINTS) + np.random.default_rng(0).normal(0, 2, (12, 2))
    v = court.view_from_calibration([{"x": x / W, "y": y / H} for x, y in pts], (W, H))
    for x, y in ((2, 3), (5, 10), (8, 18)):
        assert v.to_world(*view.to_image([[x, y]])[0]) == pytest.approx((x, y), abs=0.35)


def test_calibration_in_wrong_order_is_rejected(view):
    pts = [{"x": x / W, "y": y / H} for x, y in view.to_image(court.COURT_POINTS)]
    assert court.view_from_calibration(pts[::-1], (W, H)) is None


def test_ball_height_is_recovered(view):
    x, y = _px(_camera(), 4.0, 15.0, 2.2)
    assert view.lift(x, y, 4.5, 15.0) == pytest.approx((4.0, 15.0, 2.2), abs=0.15)


# ── players ──────────────────────────────────────────────────────────────────
DARK, WHITE = np.array([60.0, 128, 110]), np.array([215.0, 128, 130])


def _det(view, x, y, col=DARK, conf=0.8):
    cx, feet = view.to_image([[x, y]])[0]
    return {"box": (cx - 20, feet - 110, cx + 20, feet), "conf": conf, "col": col}


def test_people_outside_the_court_never_become_players(view):
    tr = PlayerTracker()
    dets = [_det(view, 3, 15), _det(view, 7, 15), _det(view, 3, 5, WHITE), _det(view, 7, 5, WHITE),
            _det(view, -2.5, 12, conf=0.99), _det(view, 5, -3, conf=0.99)]
    got = tr.update(0.0, dets, view)
    assert sorted(got) == [0, 1, 2, 3]
    assert got[0]["world"][0] < got[1]["world"][0] and got[0]["world"][1] > 10 > got[2]["world"][1]


def test_distance_and_speed_use_video_time(view):
    tr = PlayerTracker()
    for i in range(61):                      # 3 m/s across the court for 2.0 s
        t = i / 30
        tr.update(t, [_det(view, 2 + 3 * t, 15)], view)
    st = tr.summary()[0]
    assert st["distance_m"] == pytest.approx(6.0, abs=0.7)
    assert st["max_speed_kmh"] == pytest.approx(10.8, abs=1.0)


def test_standing_still_costs_no_distance(view):
    tr, rng = PlayerTracker(), np.random.default_rng(1)
    for i in range(300):
        d = _det(view, 5, 15)
        d["box"] = tuple(np.array(d["box"]) + rng.normal(0, 1.5, 4))
        tr.update(i / 7.5, [d], view)
    assert sum(p["distance_m"] for p in tr.summary().values()) < 6      # over 40 s


def test_teams_keep_their_identity_after_changing_ends(view):
    tr = PlayerTracker()

    def play(t0, near, far):
        out = {}
        for i in range(60):
            out = tr.update(t0 + i / 7.5, [_det(view, 3, 15, near), _det(view, 7, 15, near),
                                           _det(view, 3, 5, far), _det(view, 7, 5, far)], view)
        return out

    play(0, DARK, WHITE)
    tr.new_scene()
    got = play(100, WHITE, DARK)
    assert tr.swapped
    assert all((got[s]["world"][1] < 10) == (s < 2) for s in got)


# ── ball and shots ───────────────────────────────────────────────────────────
def _track(view, path, n, fps=15.0):
    P = _camera()
    box = _det(view, 4, 16)["box"]
    foe = _det(view, 6, 3)["box"]
    return [Sample(t=i / fps, scene=0, ball=_px(P, *path(i / fps)), conf=0.9, seen=True, view=view,
                   players={0: {"box": box, "world": (4.0, 16.0)}, 3: {"box": foe, "world": (6.0, 3.0)}})
            for i in range(n)]


def test_hit_is_found_and_free_flight_is_not(view):
    def path(t):                              # arrives, is hit at t=1 by player 0, leaves
        if t < 1:
            return 4.6, 16 - 9 * (1 - t), 1.0 + 4 * (1 - t) - 4.9 * (1 - t) ** 2
        return 4.6, 16 - 14 * (t - 1), 1.0 + 5 * (t - 1) - 4.9 * (t - 1) ** 2
    tr = _track(view, path, 28)
    hits = [c for c in find_contacts(tr, 0, len(tr)) if c.slot is not None]
    assert len(hits) == 1 and hits[0].slot == 0 and hits[0].t == pytest.approx(1.0, abs=0.1)


def test_stray_detections_and_static_objects_are_not_the_ball():
    tr = [Sample(t=i / 15, scene=0, ball=(200 + 15 * i, 300 + 5 * i), conf=0.9) for i in range(15)]
    tr[7].ball = (900, 100)
    assert clean_ball(tr, 5, W) and not clean_ball(tr, 7, W)
    logo = [Sample(t=i / 15, scene=0, ball=(640.0, 80.0), conf=0.9) for i in range(15)]
    assert not clean_ball(logo, 7, W)


@pytest.mark.parametrize("bounces, winner, reason", [
    ([-1], 1, "winner"), ([-1, -1], 1, "winner"),     # down in the other half
    ([1], 2, "error"), ([1, -1], 2, "error"),         # own ground first, wherever it goes next
    ([], None, "undecided"),
])
def test_who_won_the_rally(bounces, winner, reason):
    r = RallyTracker()
    r.shots = [{"t": 0.0, "side": -1, "team": 2, "player_id": 2}, {"t": 1.0, "side": 1, "team": 1, "player_id": 0}]
    r.after = [Contact(1.6 + 0.5 * i, (0, 0), 9.0, None, side) for i, side in enumerate(bounces)]
    ev = r.close(5.0)[0][1]
    assert (ev["winner_team"], ev["reason"]) == (winner, reason)
    if winner == 1:
        assert ev["confidence"] == (0.82 if len(bounces) == 2 else 0.75)


# ── scoring ──────────────────────────────────────────────────────────────────
def _points(s, *teams):
    for t in teams:
        s.award_point(t)
    return s


def test_deuce_advantage_and_golden_point():
    s = _points(PadelAutoScorer(), 1, 1, 1, 2, 2, 2)
    assert (s.p1, s.p2) == ("40", "40")
    assert _points(s, 1).p1 == "Adv"
    assert (_points(s, 2).p1, s.p2) == ("40", "40")
    assert _points(s, 2, 2).current_set == {"t1": 0, "t2": 1}
    g = _points(PadelAutoScorer(golden_point=True), 1, 1, 1, 2, 2, 2, 1)
    assert g.current_set == {"t1": 1, "t2": 0}


def test_tie_break_is_played_to_seven():
    s = PadelAutoScorer()
    for g in range(12):
        _points(s, *[1 + g % 2] * 4)
    assert s.tie_break
    _points(s, *[1] * 6, *[2] * 6)
    assert (s.p1, s.p2, s.sets) == ("6", "6", [])
    _points(s, 1, 1)
    assert s.sets == [{"t1": 7, "t2": 6}]


def test_scene_cut_versus_flash():
    from app.cv.analyzer import _is_cut
    rng = np.random.default_rng(0)
    a = cv2.GaussianBlur(rng.integers(0, 255, (36, 64), np.uint8), (0, 0), 3)
    a = cv2.normalize(a, None, 0, 200, cv2.NORM_MINMAX)
    assert not _is_cut(a, cv2.add(a, 40))
    assert _is_cut(a, a[::-1, ::-1].copy())
