"""Turning clean ball and player tracks into shots, rallies and points.

Everything here works on video time (seconds), never on wall-clock time: how
fast the computer is must not change a speed or a score.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from app.cv.court import COURT_L, COURT_W, NET_Y, CourtView


class PadelAutoScorer:
    """Padel score: 0-15-30-40-(Adv), games, tie-break at 6-6, best of 3 sets."""

    POINT_SEQ = ("0", "15", "30", "40")

    def __init__(self, golden_point: bool = False) -> None:
        self.golden_point = golden_point
        self.sets: list[dict[str, int]] = []
        self.current_set: dict[str, int] = {"t1": 0, "t2": 0}
        self.p1 = "0"
        self.p2 = "0"
        self.match_over = False
        self.winner_team: int | None = None

    @property
    def tie_break(self) -> bool:
        return self.current_set == {"t1": 6, "t2": 6}

    def award_point(self, team: int) -> dict[str, Any]:
        if self.match_over or team not in (1, 2):
            return self.snapshot()
        me, opp = (self.p1, self.p2) if team == 1 else (self.p2, self.p1)
        if self.tie_break:
            a, b = int(me) + 1, int(opp)
            won = a >= 7 and a - b >= 2
            me, opp = str(a), str(b)
        else:
            me, opp, won = self._next_point(me, opp)
        self.p1, self.p2 = (me, opp) if team == 1 else (opp, me)
        if won:
            self._award_game(team)
        return self.snapshot()

    def _award_game(self, team: int) -> None:
        self.p1 = self.p2 = "0"
        key, other = ("t1", "t2") if team == 1 else ("t2", "t1")
        self.current_set[key] += 1
        a, b = self.current_set[key], self.current_set[other]
        if a == 7 or (a >= 6 and a - b >= 2):
            self.sets.append(dict(self.current_set))
            self.current_set = {"t1": 0, "t2": 0}
            if sum(1 for s in self.sets if s[key] > s[other]) >= 2:
                self.match_over, self.winner_team = True, team

    def _next_point(self, me: str, opp: str) -> tuple[str, str, bool]:
        if me == "Adv":
            return "0", "0", True
        if opp == "Adv":
            return "40", "40", False
        if me == "40":
            if opp == "40" and not self.golden_point:
                return "Adv", "40", False
            return "0", "0", True
        return self.POINT_SEQ[self.POINT_SEQ.index(me) + 1], opp, False

    def snapshot(self) -> dict[str, Any]:
        return {
            "sets": [dict(s) for s in self.sets],
            "currentSet": dict(self.current_set),
            "p1": self.p1,
            "p2": self.p2,
            "tieBreak": self.tie_break,
            "matchOver": self.match_over,
            "winnerTeam": self.winner_team,
        }


# ── ball track cleaning ──────────────────────────────────────────────────────
@dataclass
class Sample:
    """One analysed video frame. Ball coordinates are pixels of the work frame."""
    t: float
    scene: int
    ball: tuple[float, float] | None = None
    conf: float = 0.0
    seen: bool = False                       # True = detected, False = interpolated
    players: dict[int, dict] = field(default_factory=dict)
    view: CourtView | None = None
    speed: float = 0.0
    events: list[dict] = field(default_factory=list)


def clean_ball(track: list[Sample], i: int, width: int) -> bool:
    """Is raw detection ``i`` part of a moving ball's path?

    A real ball has neighbours in time that are within reach of its speed and
    does not sit still. Logos, spare balls and floodlights fail one or both.
    """
    s = track[i]
    if s.ball is None:
        return False
    support, still, near = [], 0, 0
    for j in range(max(0, i - 7), min(len(track), i + 8)):
        o = track[j]
        if j == i or o.ball is None or o.scene != s.scene:
            continue
        d = math.dist(s.ball, o.ball)
        if abs(j - i) <= 3 and d <= 0.11 * width * abs(j - i):
            support.append(o)
        near += 1
        still += d < 0.006 * width
    if len(support) < 2 or (near >= 6 and still >= 0.75 * near):
        return False
    # ... and lies on a straight continuation of two of them
    for k, a in enumerate(support):
        for b in support[k + 1:]:
            f = (s.t - a.t) / (b.t - a.t)
            if abs(f) > 3 or abs(f - 1) > 3:
                continue
            guess = (a.ball[0] + f * (b.ball[0] - a.ball[0]), a.ball[1] + f * (b.ball[1] - a.ball[1]))
            if math.dist(guess, s.ball) < 0.045 * width:
                return True
    return False


def fill_gaps(track: list[Sample], lo: int, hi: int, max_gap: int = 5) -> None:
    """Interpolate short losses between two confirmed positions."""
    last = None
    for i in range(lo, hi):
        if not track[i].seen:
            continue
        if last is not None and 1 < i - last <= max_gap + 1 and track[last].scene == track[i].scene:
            a, b = track[last].ball, track[i].ball
            for k in range(last + 1, i):
                if track[k].ball is None or not track[k].seen:
                    f = (k - last) / (i - last)
                    track[k].ball = (a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]))
                    track[k].conf = 0.0
        last = i


# ── shots ────────────────────────────────────────────────────────────────────
@dataclass
class Contact:
    t: float
    xy: tuple[float, float]
    kick: float                       # change of velocity, m/s at that depth
    slot: int | None                  # who hit it; None = bounce
    side: int = 0                     # +1 near half, -1 far half
    rel_h: float = 0.0                # contact height / player height
    world: tuple[float, float] | None = None      # player's or bounce position
    pos3: tuple[float, float, float] | None = None
    scene: int = 0


MIN_KICK = 4.5          # m/s: weaker direction changes are noise or drag
REACH_M = 1.3           # arm plus racket, from the edge of the player's box
WIN = 0.36              # s of trajectory used on each side of a contact
SAME_SIDE_S = 0.95      # a rebound and the hit that follows it are closer than this
MAX_FLIGHT_KMH = 112    # average from one racket to the next; smashes decay fast
OVERHEAD_M = 1.95       # contact height of a smash or bandeja


def _velocity(pts: list[tuple[float, float, float]], t0: float, g: float) -> tuple[np.ndarray, np.ndarray] | None:
    """Position and velocity at t0 from (t, x, y) samples of a ball in free
    flight; ``g`` is gravity in px/s^2 at that depth."""
    if len(pts) < 3 or pts[-1][0] - pts[0][0] < 0.12:
        return None
    a = np.array(pts)
    a[:, 2] -= 0.5 * g * (a[:, 0] - t0) ** 2
    A = np.c_[np.ones(len(a)), a[:, 0] - t0]
    c, *_ = np.linalg.lstsq(A, a[:, 1:], rcond=None)
    return c[0], c[1]


def find_contacts(track: list[Sample], lo: int, hi: int) -> list[Contact]:
    """Sharp turns of the ball's path with time in track[lo:hi]."""
    raw: list[Contact] = []
    for i in range(lo, hi):
        s = track[i]
        if s.view is None or not s.players:
            continue
        pre, post = [], []
        for j in range(i, -1, -1):
            o = track[j]
            if s.t - o.t > WIN or o.scene != s.scene:
                break
            if o.seen:
                pre.append((o.t, *o.ball))
        for j in range(i, len(track)):
            o = track[j]
            if o.t - s.t > WIN or o.scene != s.scene:
                break
            if o.seen:
                post.append((o.t, *o.ball))
        if len(pre) < 3 or len(post) < 3:
            continue
        xy = s.ball if s.ball is not None else ((pre[0][1] + post[0][1]) / 2, (pre[0][2] + post[0][2]) / 2)
        # nearest player, measured in his own scale (a player is ~1.75 m tall)
        slot, best, ppm = None, 1e9, 1.0
        for k, p in s.players.items():
            x1, y1, x2, y2 = p["box"]
            scale = max(y2 - y1, 1.3 * (x2 - x1)) / 1.75
            d = math.hypot(max(x1 - xy[0], 0, xy[0] - x2), max(y1 - xy[1], 0, xy[1] - y2)) / scale
            if d < best:
                slot, best, ppm = k, d, scale
        a, b = _velocity(pre[::-1], s.t, 9.8 * ppm), _velocity(post, s.t, 9.8 * ppm)
        if a is None or b is None:
            continue
        if not s.seen:
            xy = tuple((a[0] + b[0]) / 2)
        # the two path pieces must meet, or this is two different objects
        if np.linalg.norm(a[0] - b[0]) > 1.6 * ppm:
            continue
        kick = float(np.linalg.norm(b[1] - a[1])) / ppm
        if kick < MIN_KICK * 0.6:
            continue
        p = s.players[slot]
        x1, y1, x2, y2 = p["box"]
        rel = (y2 - xy[1]) / max(1.0, p.get("h", y2 - y1))
        dv = b[1] - a[1]
        side = 1 if p["world"][1] > NET_Y else -1
        rises = a[1][1] > 0 and b[1][1] < a[1][1]
        at_feet = rel < 0.16 and rises and abs(dv[0]) < 0.6 * abs(dv[1])
        # after a near player's hit the ball leaves up the picture
        wrong_way = side > 0 and b[1][1] > 0.35 * float(np.linalg.norm(b[1]))
        if best <= REACH_M and kick >= MIN_KICK and rel > -0.05 and not at_feet and not wrong_way:
            wx, wy = p["world"]
            raw.append(Contact(s.t, xy, kick * (1.2 - 0.4 * best), slot, side, rel,
                               (wx, wy), s.view.lift(*xy, wx, wy), s.scene))
        elif rises:
            gx, gy = s.view.to_world(*xy)
            if -0.3 <= gx <= COURT_W + 0.3 and -0.3 <= gy <= COURT_L + 0.3:
                raw.append(Contact(s.t, xy, kick, None, 1 if gy > NET_Y else -1, 0.0,
                                   (gx, gy), (gx, gy, 0.0), s.scene))
    # keep the sharpest of each cluster
    raw.sort(key=lambda c: -c.kick)
    kept: list[Contact] = []
    for c in raw:
        if all(abs(c.t - k.t) > 0.3 for k in kept):
            kept.append(c)
    return sorted(kept, key=lambda c: c.t)


class RallyTracker:
    """Consumes contacts in time order; emits shot and rally events."""

    SHOT_TIMEOUT = 4.0        # s without a hit = rally over

    def __init__(self) -> None:
        self.contacts: deque[Contact] = deque()
        self.shots: list[dict] = []           # current rally
        self.rallies: list[dict] = []
        self.after: list[Contact] = []        # contacts since the last shot
        self._last_side: int | None = None

    def add(self, c: Contact, nxt: list[Contact], track: list[Sample], team_of: Any) -> list[tuple[float, dict]]:
        """Commit contact ``c``; ``nxt`` are the later ones already visible."""
        out: list[tuple[float, dict]] = []
        if self.shots and c.t - self.shots[-1]["t"] > self.SHOT_TIMEOUT:
            out += self.close(self.shots[-1]["t"] + self.SHOT_TIMEOUT)
        if c.slot == -1:
            return out
        if c.slot is None:
            if self.shots:
                self.after.append(c)
            return out
        # A ball that only passes a player in the picture can look like a hit.
        # The give-away is an impossible flight to or from the real one.
        foe = next((n for n in nxt if n.slot is not None and n.scene == c.scene), None)
        if foe is not None and foe.side != c.side and self._impossible(c, foe):
            if c.kick < foe.kick:
                return out
            foe.slot = -1                     # dropped when its turn comes
        # One side cannot hit twice in a row. Two candidates from one side are
        # nearly always "rebound off the glass, then the hit": the later one is
        # the shot, unless it is much weaker.
        for n in nxt:
            if n.slot in (None, -1) or n.scene != c.scene:
                continue
            if n.side == c.side and n.t - c.t < SAME_SIDE_S and n.kick > 0.5 * c.kick:
                return out
            break
        if self.shots and self._last_side == c.side and c.t - self.shots[-1]["t"] < SAME_SIDE_S:
            return out
        shot = self._describe(c, nxt, track, team_of)
        if not self.shots and shot["speed"] == 0 and c.kick < 10:
            return out                        # someone bouncing a ball between points
        self.shots.append(shot)
        self.after = []
        self._last_side = c.side
        out.append((c.t, {"type": "shot", **{k: v for k, v in shot.items() if k != "side"}}))
        return out

    @staticmethod
    def _impossible(a: Contact, b: Contact) -> bool:
        if not a.pos3 or not b.pos3:
            return b.t - a.t < 0.25
        return math.dist(a.pos3, b.pos3) / max(1e-3, b.t - a.t) * 3.6 > MAX_FLIGHT_KMH

    def _describe(self, c: Contact, nxt: list[Contact], track: list[Sample], team_of: Any) -> dict:
        end = next((n for n in nxt if n.scene == c.scene and n.t - c.t > 0.2
                    and n.slot != -1 and (n.slot is None or n.side != c.side)), None)
        speed, apex = 0.0, 0.0
        if end is not None and c.pos3 and end.pos3:
            dt = end.t - c.t
            v = math.dist(c.pos3, end.pos3) / dt * 3.6
            if 8 <= v <= 200:
                speed = round(v, 1)
            # height of the flight, assuming steady travel along the court
            for s in track:
                if c.t < s.t < end.t and s.scene == c.scene and s.seen and s.view:
                    f = (s.t - c.t) / dt
                    gx = c.pos3[0] + f * (end.pos3[0] - c.pos3[0])
                    gy = c.pos3[1] + f * (end.pos3[1] - c.pos3[1])
                    p3 = s.view.lift(*s.ball, gx, gy)
                    if p3:
                        apex = max(apex, p3[2])
        net_dist = abs(c.world[1] - NET_Y)
        height = c.pos3[2] if c.pos3 else 1.75 * c.rel_h
        if height > OVERHEAD_M:
            kind = "smash" if speed >= 70 else "bandeja"
        elif apex > 4.0:
            kind = "lob"
        elif not self.shots and net_dist > 5.5 and height < 1.4:
            kind = "serve"
        elif net_dist < 4.0:
            kind = "volley"
        else:
            kind = "groundstroke"
        return {"t": round(c.t, 3), "shot_type": kind, "player_id": c.slot,
                "team": team_of(c.slot), "speed": speed, "side": c.side,
                "x_m": round(c.world[0], 2), "y_m": round(c.world[1], 2),
                "confidence": round(min(1.0, 0.45 + c.kick / 60), 2)}

    def tick(self, t: float) -> list[tuple[float, dict]]:
        if self.shots and t - self.shots[-1]["t"] > self.SHOT_TIMEOUT:
            return self.close(self.shots[-1]["t"] + self.SHOT_TIMEOUT)
        return []

    def close(self, t: float, cut: bool = False) -> list[tuple[float, dict]]:
        """End the rally and say who seems to have won it: the ball bounced in
        the other half (hitter wins) or came down on the hitter's own side
        (hitter loses). ``scoring.py`` decides what that means for the score."""
        if not self.shots:
            return []
        last, n = self.shots[-1], len(self.shots)
        out: list[tuple[float, dict]] = []
        winner, reason, sure = None, "undecided", 0.0
        down = [c for c in self.after if c.t - last["t"] > 0.15]
        # Glass or fence before the ground also loses the point, but it is not
        # judged: most bounces go unseen, so it would mostly be a missed bounce.
        if down and n >= 2 and not (cut and t - last["t"] < 1.0):
            if down[0].side == last["side"]:                        # net, or never came over
                winner, reason, sure = 3 - last["team"], "error", 0.75
            else:                                                   # a second bounce there settles it
                twice = len(down) > 1 and down[1].side == down[0].side
                winner, reason, sure = last["team"], "winner", 0.82 if twice else 0.75
        rally = {"start": self.shots[0]["t"], "end": last["t"], "shots": n,
                 "winner_team": winner, "reason": reason, "confidence": sure, "last_player": last["player_id"],
                 "cut": cut}
        if n == 1:                            # a fault, an ace, or a stray hit
            out.append((t, {"type": "single_hit", **{k: rally[k] for k in
                            ("start", "end", "shots", "winner_team", "reason", "confidence")}}))
        if n >= 2:
            self.rallies.append(rally)
            out.append((t, {"type": "rally_end", **{k: rally[k] for k in
                            ("start", "end", "shots", "winner_team", "reason", "confidence")}}))
        self.shots, self.after, self._last_side = [], [], None
        return out
