"""MatchAnalyzer: frames in, finished analysis out.

    a = MatchAnalyzer(models, calibration)
    for t, frame in video:
        for out in a.push(t, frame): ...
    for out in a.finish(): ...

It is synchronous and knows nothing about Redis, the database or the clock on
the wall, so the same video always gives the same numbers. Results come out
about HOLD seconds of video behind the input: a shot can only be told from a
bounce, and its speed measured, once the ball has travelled on.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from loguru import logger

from app.cv import court
from app.cv.court import CourtView
from app.cv.players import PlayerTracker, torso_colour
from app.cv.rally import Contact, RallyTracker, Sample, clean_ball, fill_gaps, find_contacts
from app.cv.scoring import ScoreKeeper, ServeFinder

SEQ = 8                    # TrackNet looks at 8 consecutive frames at a time
TN_W, TN_H = 512, 288
WARMUP = 24                # frames collected to learn a new camera view
HOLD = 2.6                 # s of look-ahead kept before a frame is published
COMMIT = 1.7               # s after which a contact is final
COURT_CHECK_S = 4.0        # how often the camera view is re-verified
WORK_W = 1280              # analysis resolution


@dataclass
class Models:
    person: Any
    ball: Any = None                 # TrackNet module
    court: Any = None                # keypoint network
    device: str = "cpu"
    ball_conf: float = 0.5
    person_conf: float = 0.3


class MatchAnalyzer:
    def __init__(self, models: Models, calibration: list[dict] | None = None,
                 golden_point: bool | None = None) -> None:
        self.m = models
        self.calibration = calibration if calibration and len(calibration) == 12 else None
        self.players = PlayerTracker()
        self.score = ScoreKeeper(golden_point)
        self.serves = ServeFinder()
        self.serve_count = 0
        self.rally = RallyTracker()
        self.person_every = 2              # players on every 2nd frame; raised when the computer is slow
        self._shots: list[dict] = []       # recent hits, for the serve finder
        self._score_t = -1e9               # samples up to here were searched for serves
        self.view: CourtView | None = None
        self.view_source = "none"
        self.scene = 0
        self.cuts = 0
        self.samples_total = 0
        self.ball_seen = 0

        self._warm: list[tuple[Sample, np.ndarray]] = []   # frames of a view being learnt
        self._pend: list[tuple[Sample, np.ndarray]] = []   # frames waiting for a full window
        self._warming = True
        self._bg: np.ndarray | None = None                 # (H, W, 3) RGB uint8
        self._bg_pool: deque[np.ndarray] = deque(maxlen=40)
        self._bg_next = self._bg_refresh = 0.0
        self._track: list[Sample] = []                     # not yet published
        self._done = 0                                     # samples whose ball is final
        self._contacts: list[Contact] = []
        self._contact_t = -1e9
        self._prev_thumb: np.ndarray | None = None
        self._prev_t: float | None = None
        self._ref_kps: np.ndarray | None = None            # keypoints of the current view
        self._user_kps: np.ndarray | None = None           # ... of the calibrated view
        self._user_ok = self.calibration is not None
        self._court_next = 0.0
        self._court_strikes = 0
        self._ever_court = False
        self._frame_i = 0

    # ── input ───────────────────────────────────────────────────────────────
    def push(self, t: float, bgr: np.ndarray) -> list[Sample]:
        h, w = bgr.shape[:2]
        if w > WORK_W:
            bgr = cv2.resize(bgr, (WORK_W, round(h * WORK_W / w)), interpolation=cv2.INTER_AREA)
        thumb = cv2.resize(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), (64, 36), interpolation=cv2.INTER_AREA)
        gap = self._prev_t is not None and t - self._prev_t > 0.35
        cut = self._prev_thumb is not None and _is_cut(self._prev_thumb, thumb)
        if cut:
            self._flush_window()
            self._end_scene(t)
            self.cuts += 1
        elif gap:                           # frames were dropped (slow live source)
            self._flush_window()
        self._prev_thumb, self._prev_t = thumb, t

        s = Sample(t=t, scene=self.scene)
        self.samples_total += 1
        if self._warming:
            self._warm.append((s, bgr))
            if len(self._warm) >= WARMUP:
                self._learn_view()
        else:
            self._pend.append((s, bgr))
            if len(self._pend) == SEQ:
                self._run_window()
        return self._release(t)

    def finish(self) -> list[Sample]:
        self._flush_window()
        last = self._track[-1].t if self._track else 0.0
        out = self._release(last, final=True)
        tail = self.rally.close(last)
        for t, ev in tail:
            self._count(ev)
        if self.score.settle(last + 1e6):
            tail.append((last, self._score_event()))
        for t, ev in tail:
            if out:
                out[-1].events.append({"video_time": round(t, 2), **ev})
        return out

    # ── scenes and the court ────────────────────────────────────────────────
    def _end_scene(self, t: float) -> None:
        self.scene += 1
        self._warming = True
        self._bg = None
        self._bg_pool.clear()
        self.players.new_scene()
        self.view = None
        self._ref_kps = None
        self._court_strikes = 0

    def _learn_view(self) -> None:
        """Enough frames of this camera view: solve the court and background,
        then analyse what has been waiting."""
        frames = [f for _, f in self._warm]
        bg_full = court.background(frames[:: max(1, len(frames) // 9)])
        self._solve_court(bg_full, self._warm[-1][0].t)
        small = np.stack([_small(f) for f in frames[::2]])
        self._bg = np.median(small, axis=0).astype(np.uint8)
        self._bg_pool.extend(small[::4])
        t = self._warm[-1][0].t
        self._bg_next, self._bg_refresh = t + 0.5, t + 8.0
        self._court_next = t + COURT_CHECK_S
        self._warming = False
        waiting, self._warm = self._warm, []
        for item in waiting:
            self._pend.append(item)
            if len(self._pend) == SEQ:
                self._run_window()

    def _solve_court(self, bgr: np.ndarray, t: float) -> None:
        h, w = bgr.shape[:2]
        kps = court.detect_keypoints(bgr, self.m.court) if self.m.court is not None else None
        view = None
        if self._user_ok:
            user = court.view_from_calibration(self.calibration, (w, h))
            if user is None:
                logger.warning("court: the clicked calibration does not describe a court; ignoring it")
                self._user_ok = False
            elif self._user_kps is None and self.scene == 0:
                # first view = the one the user clicked on, unless the clicks
                # are plainly somewhere else than the court in the picture
                if kps is not None and _kp_shift(user.to_image(court.COURT_POINTS), kps) > 0.07 * w:
                    logger.warning("court: calibration does not match this camera; using automatic detection")
                    self._user_ok = False
                else:
                    view, self._user_kps = user, kps
            elif self._user_kps is not None and kps is not None and _kp_shift(kps, self._user_kps) < 0.015 * w:
                view = user                       # back on the calibrated camera
            elif self._user_kps is None and kps is None:
                view = user                       # fixed camera the network cannot read
        if view is None and kps is not None:
            view = court.view_from_keypoints(bgr, kps)
        self.view, self._ref_kps = view, kps
        self._court_strikes = 0
        if view is not None:
            self._ever_court = True
            self.view_source = view.source
        logger.info(f"court: t={t:.1f}s scene={self.scene} → {view.source if view else 'no court in view'}")

    def _check_court(self, bgr: np.ndarray, t: float) -> None:
        """Slow pans and dissolves slip past the cut detector; catch them here."""
        if t < self._court_next or self.m.court is None:
            return
        self._court_next = t + (COURT_CHECK_S if not self._court_strikes else 0.6)
        if self.view is not None and self._ref_kps is None:
            return                                # calibrated, unreadable camera: trust it
        kps = court.detect_keypoints(bgr, self.m.court)
        if self.view is None:
            changed = kps is not None
        else:
            changed = kps is None or _kp_shift(kps, self._ref_kps) > 0.02 * bgr.shape[1]
        self._court_strikes = self._court_strikes + 1 if changed else 0
        if self._court_strikes >= 2:
            self._end_scene(t)

    # ── one window of 8 frames ──────────────────────────────────────────────
    def _flush_window(self) -> None:
        if self._warming and self._warm:          # scene too short to learn anything
            if len(self._warm) >= 10:
                self._learn_view()
            else:
                self._track.extend(s for s, _ in self._warm)
                self._warm = []
        if self._pend:
            self._run_window()

    def _run_window(self) -> None:
        items, self._pend = self._pend, []
        frames = [f for _, f in items]
        samples = [s for s, _ in items]
        tracking = self.view is not None or not self._ever_court
        if tracking:
            self._detect_ball(samples, frames)
            self._detect_players(samples, frames)
        for s in samples:
            s.view = self.view
        self._track.extend(samples)
        if not self._warming:
            self._check_court(frames[-1], samples[-1].t)

    def _detect_ball(self, samples: list[Sample], frames: list[np.ndarray]) -> None:
        if self.m.ball is None or self._bg is None:
            return
        import torch
        small = [_small(f) for f in frames]
        t = samples[-1].t
        if t >= self._bg_next:
            self._bg_pool.append(small[-1])
            self._bg_next = t + 0.5
            if t >= self._bg_refresh and len(self._bg_pool) >= 8:
                self._bg = np.median(np.stack(self._bg_pool), axis=0).astype(np.uint8)
                self._bg_refresh = t + 8.0
        seq = small + [small[-1]] * (SEQ - len(small))
        x = np.stack([self._bg, *seq]).transpose(0, 3, 1, 2).reshape(1, 3 * (SEQ + 1), TN_H, TN_W)
        with torch.inference_mode():
            x_t = torch.from_numpy(x).to(self.m.device).float().div_(255)
            if self.m.device.startswith("cuda"):
                with torch.autocast("cuda"):
                    y = self.m.ball(x_t)
            else:
                y = self.m.ball(x_t)
            heat = y[0].float().cpu().numpy()
        h, w = frames[0].shape[:2]
        for s, hm in zip(samples, heat):
            peak = float(hm.max())
            if peak < self.m.ball_conf:
                continue
            n, lab, stat, cen = cv2.connectedComponentsWithStats((hm > self.m.ball_conf).astype(np.uint8))
            k = 1 + int(stat[1:, cv2.CC_STAT_AREA].argmax())
            s.ball = ((cen[k][0] + 0.5) * w / TN_W, (cen[k][1] + 0.5) * h / TN_H)
            s.conf = float(hm[lab == k].max())

    def _detect_players(self, samples: list[Sample], frames: list[np.ndarray]) -> None:
        """Every second frame, on a crop of the court: the network then sees the
        players larger and most spectators not at all."""
        pick = [i for i in range(len(frames)) if (self._frame_i + i) % self.person_every == 0]
        self._frame_i += len(frames)
        if not pick:
            return
        h, w = frames[0].shape[:2]
        x0, y0, x1, y1 = self.view.roi() if self.view else (0, 0, w, h)
        res = self.m.person.predict([frames[i][y0:y1, x0:x1] for i in pick], classes=[0],
                                    conf=self.m.person_conf, iou=0.6, imgsz=640, verbose=False)
        for i, r in zip(pick, res):
            dets = []
            for b, c in zip(r.boxes.xyxy.cpu().numpy(), r.boxes.conf.cpu().numpy()):
                box = (float(b[0] + x0), float(b[1] + y0), float(b[2] + x0), float(b[3] + y0))
                dets.append({"box": box, "conf": float(c), "col": torso_colour(frames[i], box)})
            if self.view is not None:
                samples[i].players = self.players.update(samples[i].t, dets, self.view)
            else:
                samples[i].players = _uncalibrated(dets, w, h)

    # ── output ──────────────────────────────────────────────────────────────
    def _release(self, now: float, final: bool = False) -> list[Sample]:
        tr = self._track
        if not tr:
            return []
        # 1. settle the ball for every sample that has its neighbours
        ready = len(tr) if final else max(self._done, len(tr) - 8)
        for i in range(self._done, ready):
            tr[i].seen = tr[i].ball is not None and clean_ball(tr, i, WORK_W)
        lo = max(0, self._done - 7)
        fill_gaps(tr, lo, ready)
        _fill_players(tr, lo, ready)
        self._done = ready

        # 2. contacts whose surroundings are settled
        edge = tr[ready - 1].t - (0 if final else 0.45) if ready else -1e9
        if edge - self._contact_t > 0.4 or final:
            since = self._contact_t - 0.35
            idx = [i for i in range(ready) if since < tr[i].t <= edge]
            if idx:
                found = find_contacts(tr, idx[0], idx[-1] + 1)
                pending = self._contacts
                for c in found:
                    clash = next((p for p in pending if abs(p.t - c.t) <= 0.3), None)
                    if clash is None:
                        if c.t > self._contact_t - 0.3 or not pending:
                            pending.append(c)
                    elif c.kick > clash.kick:
                        pending[pending.index(clash)] = c
                pending.sort(key=lambda c: c.t)
                self._contact_t = max(self._contact_t, edge)

        # 3. commit old contacts to the rally
        while self._contacts and (final or self._contacts[0].t < edge - COMMIT):
            c = self._contacts.pop(0)
            if self.rally.shots and self._cut_between(self.rally.shots[-1]["t"], c.t):
                self._attach(self.rally.close(c.t, cut=True))
            self._attach(self.rally.add(c, self._contacts, tr, self.players.team_of))
        horizon = edge - COMMIT
        if self.rally.shots and self._cut_between(self.rally.shots[-1]["t"], horizon):
            self._attach(self.rally.close(horizon, cut=True))
        self._attach(self.rally.tick(horizon))
        self._follow_score(horizon)

        # 4. publish what nothing can change any more
        n = len(tr) if final else next((i for i, s in enumerate(tr) if s.t > now - HOLD - 0.6
                                        or i >= max(0, ready - 14)), 0)
        out, self._track = tr[:n], tr[n:]
        self._done -= n
        self.ball_seen += sum(s.seen for s in out)
        return out

    def _cut_between(self, a: float, b: float) -> bool:
        sc = {s.scene for s in self._track if a <= s.t <= b}
        return len(sc) > 1

    # ── score ───────────────────────────────────────────────────────────────
    def _score_event(self) -> dict[str, Any]:
        return {"type": "score", "score": self.score.snapshot()}

    def _count(self, ev: dict) -> None:
        if ev["type"] in ("rally_end", "single_hit"):
            self.score.rally(ev)

    def _follow_score(self, until: float) -> None:
        """Look for serves in everything that is settled up to ``until``."""
        for s in [s for s in self._track if self._score_t < s.t <= until]:
            self._score_t = s.t
            now = [h for h in self._shots if h["t"] <= s.t]
            self._shots = [h for h in self._shots if h["t"] > s.t - 3.0]
            found = self.serves.push(s.t, s.scene, s.players, [h for h in now if h["t"] > s.t - 0.5],
                                     max((h["t"] for h in now), default=self.serves_last))
            self.serves_last = max((h["t"] for h in now), default=self.serves_last)
            if self.serves.ready and self.rally.shots and self.rally.shots[-1]["t"] < s.t - 2.0:
                self._attach(self.rally.close(s.t))      # they line up again: that rally is over
            if found:
                self.serve_count += 1
                if self.score.serve(found):
                    self._attach([(s.t, self._score_event())])
                logger.debug(f"serve at {found.t:.1f}s near={found.near} right={found.right} team={found.team}")
            elif self.score.settle(s.t):
                self._attach([(s.t, self._score_event())])

    serves_last = -1e9

    def _attach(self, events: list[tuple[float, dict]]) -> None:
        for t, ev in events:
            self._count(ev)
            if ev["type"] == "shot":
                self._shots.append({"t": ev["t"], "player_id": ev["player_id"], "side": 1 if ev["y_m"] > 10 else -1})
            s = min(self._track, key=lambda s: abs(s.t - t), default=None)
            if s is None:
                continue
            s.events.append({"video_time": round(t, 2), **ev})
            if ev["type"] == "shot" and ev["speed"]:
                for o in self._track:            # label the ball for a moment
                    if t <= o.t <= t + 0.8:
                        o.speed = ev["speed"]

    def summary(self) -> dict[str, Any]:
        return {
            "players": self.players.summary(),
            "rallies": list(self.rally.rallies),
            "score": self.score.snapshot(),
            "serves": self.serve_count,
            "court_source": self.view_source,
            "camera_cuts": self.cuts,
            "frames": self.samples_total,
            "ball_visible_pct": round(100 * self.ball_seen / max(1, self.samples_total), 1),
        }


# ── helpers ──────────────────────────────────────────────────────────────────
def _small(bgr: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(cv2.resize(bgr, (TN_W, TN_H), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)


def _is_cut(a: np.ndarray, b: np.ndarray) -> bool:
    if float(cv2.absdiff(a, b).mean()) < 14:
        return False
    # a flash or shadow changes brightness, a cut changes structure
    x, y = a.astype(np.float32).ravel(), b.astype(np.float32).ravel()
    if x.std() < 2 or y.std() < 2:
        return True
    return float(np.corrcoef(x, y)[0, 1]) < 0.75


def _kp_shift(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.median(np.linalg.norm(a - b, axis=1)))


def _uncalibrated(dets: list[dict], w: int, h: int) -> dict[int, dict]:
    """No court known at all: show the four largest people, claim no metres."""
    big = sorted(dets, key=lambda d: -(d["box"][3] - d["box"][1]) * d["conf"])[:4]
    big.sort(key=lambda d: -d["box"][3])
    out = {}
    for half, base in ((big[:2], 0), (big[2:], 2)):
        for k, d in enumerate(sorted(half, key=lambda d: d["box"][0])):
            out[base + k] = {**d, "world": None, "speed_kmh": 0.0, "distance_m": 0.0}
    return out


def _fill_players(tr: list[Sample], lo: int, hi: int, reach: int = 7) -> None:
    """Players are detected on some of the frames only; put them on the others too."""
    known = [i for i in range(max(0, lo - reach), min(len(tr), hi + reach))
             if tr[i].players and not any(p.get("interp") for p in tr[i].players.values())]
    for a, b in zip(known, known[1:]):
        if b - a < 2 or b - a > reach or tr[a].scene != tr[b].scene:
            continue
        for i in range(max(a + 1, lo), min(b, hi)):
            s, f = tr[i], (i - a) / (b - a)
            if s.players:
                continue
            for k, p in tr[a].players.items():
                q = tr[b].players.get(k)
                if q is None:
                    continue
                box = tuple(u + f * (v - u) for u, v in zip(p["box"], q["box"]))
                world = None if p["world"] is None or q["world"] is None else \
                    tuple(u + f * (v - u) for u, v in zip(p["world"], q["world"]))
                s.players[k] = {**p, "box": box, "world": world, "interp": True}
