"""Following the four players.

Slots are fixed for the whole match: 0/1 = team 1 (near side at the start,
left/right), 2/3 = team 2 (far side). They survive missed detections, camera
cuts and changes of ends.
"""
from __future__ import annotations

import math
from typing import Any

import cv2
import numpy as np
from loguru import logger

from app.cv.court import COURT_L, COURT_W, NET_Y, CourtView

MAX_SPEED = 9.0        # m/s; nobody sprints faster on a 10 m court
SWAP_SECONDS = 4.0     # evidence needed before accepting a change of ends


def torso_colour(bgr: np.ndarray, box: tuple[float, ...]) -> np.ndarray | None:
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    c = bgr[max(0, int(y1 + 0.2 * h)):int(y1 + 0.5 * h), max(0, int(x1 + 0.3 * w)):int(x1 + 0.7 * w)]
    if c.size < 60:
        return None
    lab = cv2.cvtColor(c, cv2.COLOR_BGR2LAB).reshape(-1, 3)
    return np.median(lab, axis=0).astype(np.float64)


class PlayerTracker:
    def __init__(self) -> None:
        self.swapped = False                       # teams have changed ends
        self.last: dict[int, dict] = {}            # slot -> {t, world, vel}
        self.pref_x: dict[int, float] = {}         # slot -> usual lane, own view
        self.team_col: dict[int, np.ndarray] = {}  # team -> shirt colour (Lab)
        self.stats: dict[int, dict] = {}
        self._swap_votes = 0.0
        self._t = None

    # ── identity helpers ────────────────────────────────────────────────────
    def side_slots(self, near: bool) -> tuple[int, int]:
        return (0, 1) if near != self.swapped else (2, 3)

    @staticmethod
    def team_of(slot: int) -> int:
        return 1 if slot < 2 else 2

    def _lane(self, x: float, near: bool) -> float:
        """x as the player himself sees it (0 = his left)."""
        return x if near else COURT_W - x

    def new_scene(self) -> None:
        """After a cut positions are meaningless, identities are not."""
        self.last.clear()

    # ── main step ───────────────────────────────────────────────────────────
    def update(self, t: float, dets: list[dict], view: CourtView) -> dict[int, dict]:
        """dets: [{box, conf, col}] in pixels. Returns slot -> observation."""
        on_court: dict[bool, list[dict]] = {True: [], False: []}
        for d in dets:
            x1, y1, x2, y2 = d["box"]
            wx, wy = view.to_world((x1 + x2) / 2, y2)
            # umpires, ball kids, spectators and mirror images in the glass all
            # stand outside the lines
            if -0.6 <= wx <= COURT_W + 0.6 and -0.8 <= wy <= COURT_L + 0.6:
                d["world"] = (min(max(wx, 0.0), COURT_W), min(max(wy, 0.0), COURT_L))
                d["out"] = max(0.0, -wx, wx - COURT_W, -wy, wy - COURT_L)
                on_court[wy > NET_Y].append(d)
        for near in (True, False):           # at most two per half
            on_court[near].sort(key=lambda d: d["conf"] - 0.6 * d["out"] + 0.3 * self._known(d, t), reverse=True)
            on_court[near] = _dedupe(on_court[near])[:2]

        self._check_ends(t, on_court)
        out: dict[int, dict] = {}
        for near in (True, False):
            for slot, d in self._match(t, on_court[near], near).items():
                out[slot] = d
                self._advance(slot, t, d, near)
        self._t = t
        return out

    def _known(self, d: dict, t: float) -> float:
        best = min((math.dist(l["world"], d["world"]) for l in self.last.values() if t - l["t"] < 1.0),
                   default=9.0)
        return 1.0 if best < 1.0 else 0.0

    def _match(self, t: float, dets: list[dict], near: bool) -> dict[int, dict]:
        slots = self.side_slots(near)
        if not dets:
            return {}

        def cost(slot: int, d: dict) -> float:
            l = self.last.get(slot)
            if l is not None and t - l["t"] < 2.0:
                dt = t - l["t"]
                k = min(dt, 0.4)
                pred = (l["world"][0] + l["vel"][0] * k, l["world"][1] + l["vel"][1] * k)
                return max(0.0, math.dist(pred, d["world"]) - 1.0 * dt)
            lane = self.pref_x.get(slot, 2.5 if slot in (0, 2) else 7.5)
            if slot in (2, 3) and slot not in self.pref_x:
                lane = COURT_W - lane            # slot 2 = far left *in the picture*
            return 0.5 + 0.5 * abs(lane - self._lane(d["world"][0], near))

        a, b = slots
        if len(dets) == 1:
            d = dets[0]
            return {min(slots, key=lambda s: cost(s, d)): d}
        d0, d1 = dets
        straight = cost(a, d0) + cost(b, d1)
        crossed = cost(a, d1) + cost(b, d0)
        return {a: d0, b: d1} if straight <= crossed else {a: d1, b: d0}

    def _advance(self, slot: int, t: float, d: dict, near: bool) -> None:
        st = self.stats.setdefault(slot, {"distance_m": 0.0, "max_speed_kmh": 0.0, "time": 0.0,
                                          "seen": 0, "net_time": 0.0, "recent": []})
        l = self.last.get(slot)
        w = d["world"]
        speed = 0.0
        if l is not None and 0 < t - l["t"] <= 1.0:
            dt = t - l["t"]
            if math.dist(l["world"], w) <= MAX_SPEED * dt + 0.8:
                # box edges flicker by several cm per frame; smoothing keeps that
                # out of the odometer
                k = 1 - math.exp(-dt / 0.18)
                w = (l["world"][0] + k * (w[0] - l["world"][0]), l["world"][1] + k * (w[1] - l["world"][1]))
                step = math.dist(l["world"], w)
                vel = ((w[0] - l["world"][0]) / dt, (w[1] - l["world"][1]) / dt)
                st["time"] += dt
                if abs(w[1] - NET_Y) < 4.0:
                    st["net_time"] += dt
                hist = [h for h in l["hist"] if t - h[0] <= 0.55] + [(t, w)]
                span = hist[-1][0] - hist[0][0]
                if span > 0.3:
                    speed = math.dist(hist[-1][1], hist[0][1]) / span * 3.6
                if step / dt > 0.35:
                    st["distance_m"] += step
                # a top speed has to be held over three readings
                st["recent"] = [*st["recent"], speed][-3:]
                if len(st["recent"]) == 3:
                    st["max_speed_kmh"] = max(st["max_speed_kmh"], min(st["recent"]))
            else:
                vel, hist, st["recent"] = (0.0, 0.0), [(t, w)], []
        else:
            vel, hist, st["recent"] = (0.0, 0.0), [(t, w)], []
        lane = self._lane(w[0], near)
        self.pref_x[slot] = lane if slot not in self.pref_x else 0.995 * self.pref_x[slot] + 0.005 * lane
        st["seen"] += 1
        self.last[slot] = {"t": t, "world": w, "vel": vel, "hist": hist}
        d.update(world=w, speed_kmh=round(speed, 1), distance_m=round(st["distance_m"], 2))

    # ── change of ends ──────────────────────────────────────────────────────
    def _check_ends(self, t: float, halves: dict[bool, list[dict]]) -> None:
        cols = {}
        for near in (True, False):
            c = [d["col"] for d in halves[near] if d.get("col") is not None]
            if len(c) < 2:
                return
            cols[near] = np.mean(c, axis=0)
        near_team = 1 if not self.swapped else 2
        if len(self.team_col) < 2:
            self.team_col = {near_team: cols[True], 3 - near_team: cols[False]}
            return
        a, b = self.team_col[near_team], self.team_col[3 - near_team]
        wts = np.array([0.5, 1.0, 1.0])      # brightness changes with shade

        def dist(u: np.ndarray, v: np.ndarray) -> float:
            return float(np.linalg.norm((u - v) * wts))

        same = dist(cols[True], a) + dist(cols[False], b)
        swap = dist(cols[True], b) + dist(cols[False], a)
        dt = min(0.5, t - self._t) if self._t is not None else 0.0
        if dist(a, b) > 14 and swap < 0.5 * same:
            self._swap_votes += dt
            if self._swap_votes >= SWAP_SECONDS:
                self.swapped = not self.swapped
                self._swap_votes = 0.0
                self.last.clear()
                logger.info(f"players: teams changed ends at {t:.0f}s")
        else:
            self._swap_votes = max(0.0, self._swap_votes - 2 * dt)
            if same < 0.8 * swap:
                for team, c in ((near_team, cols[True]), (3 - near_team, cols[False])):
                    self.team_col[team] = 0.98 * self.team_col[team] + 0.02 * c

    def summary(self) -> dict[int, dict[str, Any]]:
        out = {}
        for s, st in sorted(self.stats.items()):
            tm = max(st["time"], 1e-6)
            out[s] = {"distance_m": round(st["distance_m"], 1),
                      "max_speed_kmh": round(st["max_speed_kmh"], 1),
                      "avg_speed_kmh": round(st["distance_m"] / tm * 3.6, 1) if st["time"] > 1 else 0.0,
                      "net_pct": round(100 * st["net_time"] / tm, 1) if st["time"] > 1 else 0.0,
                      "tracked_sec": round(st["time"], 1)}
        return out


def _dedupe(dets: list[dict]) -> list[dict]:
    """Drop boxes that mostly repeat a better one."""
    keep: list[dict] = []
    for d in dets:
        ax1, ay1, ax2, ay2 = d["box"]
        area = max(1.0, (ax2 - ax1) * (ay2 - ay1))
        for k in keep:
            bx1, by1, bx2, by2 = k["box"]
            iw, ih = min(ax2, bx2) - max(ax1, bx1), min(ay2, by2) - max(ay1, by1)
            if iw > 0 and ih > 0 and iw * ih > 0.6 * min(area, (bx2 - bx1) * (by2 - by1)):
                break
        else:
            keep.append(d)
    return keep
