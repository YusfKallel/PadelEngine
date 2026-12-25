"""Automatic padel score.

Nobody can see from one camera who won every single point. The rules of padel
help a lot, though: a point starts with a serve, the serve alternates between
the right and the left of the court, it passes to the other team after every
game, and the teams change ends after every odd game. So the score is not
counted point by point. All scores that are still possible are kept, each with
its probability, and every serve and every rally makes some of them more likely
and others impossible. The most likely one is shown, and it corrects itself.

Rules: FIP Rules of Padel, valid from 1 January 2026. At 40-40 a match uses one
of three systems: advantage, golden point (one deciding point at once) or star
point (at most two advantages, then one deciding point at the third 40-40).
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, NamedTuple

from app.cv.court import COURT_W, NET_Y

NAMES = ("0", "15", "30", "40")
RULES = {"advantage": 0.40, "golden": 0.35, "star": 0.25}     # likelihood when nobody says which


class State(NamedTuple):
    sets: tuple[tuple[int, int], ...] = ()
    games: tuple[int, int] = (0, 0)
    pts: tuple[int, int] = (0, 0)     # won in this game; 4-3 = advantage
    server: int = 1                   # team serving this game (first server in a tie-break)
    near: int = 1                     # team on the near side
    rule: str = "advantage"           # what happens at 40-40, see RULES
    deuces: int = 0                   # how often this game stood at 40-40 (star point only)

    @property
    def tie_break(self) -> bool:
        return self.games == (6, 6)

    @property
    def over(self) -> bool:
        return max(sum(a > b for a, b in self.sets), sum(b > a for a, b in self.sets)) >= 2

    @property
    def serving(self) -> int:
        n = sum(self.pts)
        return self.server if not self.tie_break or ((n + 1) // 2) % 2 == 0 else 3 - self.server

    @property
    def deciding(self) -> bool:
        """The next point wins the game, whoever wins it."""
        return self.pts == (3, 3) and not self.tie_break and (
            self.rule == "golden" or (self.rule == "star" and self.deuces >= 3))

    @property
    def right_side(self) -> bool | None:
        """Serve from the right? None: the receivers choose, so nothing is known."""
        return None if self.deciding else sum(self.pts) % 2 == 0

    def score(self) -> tuple:
        return self.sets, self.games, self.pts


def play(s: State, team: int) -> State:
    """The state after ``team`` wins a point."""
    if s.over:
        return s
    me, opp = s.pts[team - 1], s.pts[2 - team]
    me += 1
    if s.tie_break:
        if me >= 7 and me - opp >= 2:
            return _game(s, team)
        near = 3 - s.near if (me + opp) % 6 == 0 else s.near
        return s._replace(pts=(me, opp) if team == 1 else (opp, me), near=near)
    if s.deciding or (me >= 4 and me - opp >= 2):
        return _game(s, team)
    if me == opp == 4:                   # advantage lost: back to 40-40
        me = opp = 3
    deuces = s.deuces + 1 if s.rule == "star" and me == opp == 3 else s.deuces
    return s._replace(pts=(me, opp) if team == 1 else (opp, me), deuces=deuces)


def _game(s: State, team: int) -> State:
    g = (s.games[0] + (team == 1), s.games[1] + (team == 2))
    near = 3 - s.near if sum(g) % 2 else s.near
    a, b = max(g), min(g)
    if a == 7 or (a == 6 and b <= 4):
        return s._replace(sets=(*s.sets, g), games=(0, 0), pts=(0, 0), deuces=0, server=3 - s.server, near=near)
    return s._replace(games=g, pts=(0, 0), deuces=0, server=3 - s.server, near=near)


def snapshot(s: State, confidence: float = 1.0) -> dict[str, Any]:
    if s.tie_break:
        p1, p2 = map(str, s.pts)
    else:
        p1, p2 = (("Adv" if a == 4 else NAMES[min(a, 3)]) for a in s.pts)
    w1, w2 = sum(a > b for a, b in s.sets), sum(b > a for a, b in s.sets)
    return {"sets": [{"t1": a, "t2": b} for a, b in s.sets], "currentSet": {"t1": s.games[0], "t2": s.games[1]},
            "p1": p1, "p2": p2, "tieBreak": s.tie_break, "matchOver": s.over,
            "winnerTeam": (1 if w1 > w2 else 2) if s.over else None,
            "decidingPoint": s.rule if s.deciding else None,
            "serving": s.serving, "confidence": round(confidence, 2)}


@dataclass
class Serve:
    t: float
    near: bool                 # server stands on the near side
    right: bool                # serves from his own right
    team: int | None = None    # from the shirts, when the teams can be told apart


class ScoreKeeper:
    """Feed rallies and serves in time order; read ``snapshot()`` at any time."""

    P_WINNER = 0.75            # how often the end of a rally is read correctly, unless it says so itself
    P_UNRETURNED = 0.65        # no return seen, next point: the server won, or hits were missed
    P_DOUBLE_FAULT = 0.60      # the same after a fault: more often a double fault
    P_END, P_SIDE, P_TEAM = 0.97, 0.93, 0.85
    P_MISSED = 0.03            # a point nobody noticed
    BEAM = 400
    DEAD_S = 9.0               # without any serve seen, such a pause separates points

    def __init__(self, rule: str | None = None) -> None:
        """``rule``: a key of RULES, or None to find out from the match."""
        rules = {rule: 1.0} if rule in RULES else RULES
        self.p: dict[State, float] = {State(server=server, rule=r): 0.5 * w
                                      for server in (1, 2) for r, w in rules.items()}
        self.fault = False                # the last serve was a fault
        self.rallies: list[dict] = []     # since the last serve / boundary
        self.last_serve: Serve | None = None
        self.points = 0

    # ── evidence ────────────────────────────────────────────────────────────
    def rally(self, r: dict) -> bool:
        """A rally ended. True when that alone settled an earlier point."""
        changed = False
        if self.rallies and r["start"] - self.rallies[-1]["end"] > self.DEAD_S:
            self._point()                       # the serve in between was missed
            changed = True
        self.rallies.append(r)
        return changed

    def serve(self, s: Serve) -> bool:
        played = bool(self.rallies)
        if played:
            self._point(s)
        self._observe(s)
        self.last_serve = s
        return played

    def settle(self, now: float, pause: float = 25.0) -> bool:
        """Nothing has happened for a while (end of a set, end of the match)."""
        if self.rallies and now - self.rallies[-1]["end"] > pause:
            self._point()
            return True
        return False

    # ── inference ───────────────────────────────────────────────────────────
    def _point(self, nxt: Serve | None = None) -> None:
        """What was played since the last boundary was one point, or a fault."""
        shots = sum(r["shots"] for r in self.rallies)
        last = self.rallies[-1]
        w = last["winner_team"]
        sure = last.get("confidence") or self.P_WINNER
        one = 0.5 if w is None else sure if w == 1 else 1 - sure
        no_point = 0.45 if shots <= 1 else 0.10 if shots == 2 else 0.02
        prev = self.last_serve
        moved = bool(nxt and prev and (nxt.near, nxt.right) != (prev.near, prev.right))
        if moved:
            no_point *= 0.2
        # a serve that nobody hit back: the server's point, or a double fault
        server_wins = None
        if shots <= 1 and w is None and moved:
            server_wins = 1 - self.P_DOUBLE_FAULT if self.fault else self.P_UNRETURNED
        self.fault = bool(shots <= 1 and nxt and prev and not moved)
        new: dict[State, float] = defaultdict(float)
        for s, p in self.p.items():
            new[s] += p * no_point
            q = p * (1 - no_point)
            if server_wins is not None:
                one = server_wins if s.serving == 1 else 1 - server_wins
            for team, pw in ((1, one), (2, 1 - one)):
                a = play(s, team)
                new[a] += q * pw * (1 - self.P_MISSED)
                for t2 in (1, 2):
                    new[play(a, t2)] += q * pw * self.P_MISSED * 0.5
        self.p = new
        self._trim()
        self.rallies = []
        self.points += 1

    def _observe(self, o: Serve) -> None:
        for s in self.p:
            f = self.P_END if (s.serving == s.near) == o.near else 1 - self.P_END
            f *= 0.5 if s.right_side is None else self.P_SIDE if s.right_side == o.right else 1 - self.P_SIDE
            if o.team is not None:
                f *= self.P_TEAM if s.serving == o.team else 1 - self.P_TEAM
            self.p[s] *= f
        self._trim()

    def _trim(self) -> None:
        top = sorted(self.p.items(), key=lambda kv: -kv[1])[: self.BEAM]
        z = sum(p for _, p in top) or 1.0
        self.p = {s: p / z for s, p in top}

    # ── result ──────────────────────────────────────────────────────────────
    def best(self) -> tuple[State, float]:
        total: dict[tuple, float] = defaultdict(float)
        rep: dict[tuple, tuple[float, State]] = {}
        for s, p in self.p.items():
            k = s.score()
            total[k] += p
            if k not in rep or p > rep[k][0]:
                rep[k] = (p, s)
        k = max(total, key=total.__getitem__)
        return rep[k][1], total[k]

    def snapshot(self) -> dict[str, Any]:
        return snapshot(*self.best())

    def correct(self, sets: list[dict], games: dict, p1: str, p2: str) -> None:
        """Someone typed in the real score: start again from there."""
        def num(x: str, tb: bool) -> int:
            return int(x) if tb else {"Adv": 4}.get(x, NAMES.index(x) if x in NAMES else 0)
        g = (int(games["t1"]), int(games["t2"]))
        tb = g == (6, 6)
        pts = (num(p1, tb), num(p2, tb))
        done = tuple((int(s["t1"]), int(s["t2"])) for s in sets)
        new: dict[State, float] = defaultdict(float)
        for s, p in self.p.items():               # keep who serves and who is where
            odd = (sum(s.games) + sum(map(sum, s.sets)) - sum(g) - sum(map(sum, done))) % 2
            t = s._replace(sets=done, games=g, pts=pts, deuces=0, server=3 - s.server if odd else s.server)
            if s.rule == "star" and not tb and min(pts) == 3:
                # nobody typed how often it was 40-40 already
                for n, w in ((1, 0.6), (2, 0.25), (3, 0.15)) if pts == (3, 3) else ((1, 0.7), (2, 0.3)):
                    new[t._replace(deuces=n)] += p * w
            else:
                new[t] += p
        self.p = new
        for s in list(self.p):                    # ... but not too stubbornly
            for alt in (s._replace(server=3 - s.server), s._replace(near=3 - s.near)):
                self.p[alt] = self.p.get(alt, 0.0) + 0.1 * self.p[s]
        self.rallies, self.fault = [], False
        self._trim()


# ── finding the serves ───────────────────────────────────────────────────────
class ServeFinder:
    """Recognises the line-up before a serve, then the serve itself.

    Line-up: play has stopped, one player stands still behind his service line,
    and the opponent diagonally across from him is waiting at the back. The serve is his next hit,
    or his run to the net when the hit itself was not seen.
    """

    QUIET_S = 0.8
    REST_S = 2.5               # no ball hit by the other team for this long

    def __init__(self) -> None:
        self.hist: list[tuple[float, int, dict[int, tuple[float, float]]]] = []
        self.ready: tuple[float, int, bool, bool, float] | None = None   # t, slot, near, right, |y|
        self.last = -1e9

    def push(self, t: float, scene: int, players: dict[int, dict], shots: list[dict],
             last_shot_t: float) -> Serve | None:
        pos = {k: p["world"] for k, p in players.items() if p.get("world")}
        if self.hist and self.hist[-1][1] != scene:
            self.hist, self.ready = [], None
        if pos:
            self.hist.append((t, scene, pos))
        while self.hist and t - self.hist[0][0] > self.QUIET_S + 0.15:
            self.hist.pop(0)
        if t - self.last < 4.0:
            return None
        if self.ready:
            t0, slot, near, right, depth = self.ready
            hit = next((s for s in shots if s["player_id"] == slot and s["t"] >= t0 - 0.3), None)
            other = any((s["side"] > 0) != near for s in shots)
            now = pos.get(slot)
            ran = now is not None and depth - abs(now[1] - NET_Y) > 1.8 and t - t0 < 2.5
            if hit or ran:
                self.last, self.ready = t, None
                return Serve(hit["t"] if hit else t, near, right, 1 if slot < 2 else 2)
            if other or t - t0 > 2.5:
                self.ready = None
        line_up = self._line_up(t, last_shot_t)
        if line_up:
            self.ready = (t, *line_up)
        return None

    def _line_up(self, t: float, last_shot_t: float) -> tuple[int, bool, bool, float] | None:
        h = self.hist
        if t - last_shot_t < self.REST_S or len(h) < 4 or h[-1][0] - h[0][0] < self.QUIET_S:
            return None
        a, b = h[0][2], h[-1][2]
        both = [k for k in b if k in a]
        if len(both) < 3 or len(b) < 3:
            return None
        moved = {k: math.dist(a[k], b[k]) for k in both}
        if sum(m < 0.9 for m in moved.values()) < len(both):
            return None
        best = None
        for k in both:
            x, y = b[k]
            depth, near = abs(y - NET_Y), y > NET_Y
            if not 6.4 <= depth <= 9.6 or moved[k] > 0.45 or abs(x - COURT_W / 2) < 0.15:
                continue
            foes = [b[j] for j in b if (b[j][1] > NET_Y) != near]
            # the receiver waits diagonally opposite, at the back
            diag = [f for f in foes if (f[0] > COURT_W / 2) != (x > COURT_W / 2)]
            if not foes or not diag or max(abs(f[1] - NET_Y) for f in diag) < 5.0:
                continue
            mates = [b[j] for j in b if j != k and (b[j][1] > NET_Y) == near]
            # the server's partner is normally at the net, the receivers' is not
            fit = depth / 10 + (0.6 if mates and abs(mates[0][1] - NET_Y) < 5.0 else 0.0) \
                - (0.6 if any(abs(f[1] - NET_Y) < 4.0 for f in foes) else 0.0)
            if best is None or fit > best[0]:
                best = (fit, k, near, (x > COURT_W / 2) == near, depth)
        # without a partner at the net it is just four people standing at the back
        return None if best is None or best[0] < 1.0 else best[1:]
