"""Court geometry: image pixels <-> court metres.

World frame (metres): x = 0..10 left->right, y = 0..20 far->near as seen by the
camera. The net is at y = 10; the service lines are 6.95 m either side of it.

Where a homography comes from, in order of preference:
  1. the 12 points the user clicked (Court.cameraConfig.calibrationPoints),
     as long as the camera still shows the view they were clicked on;
  2. the court-keypoint network, refined against the painted white lines.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from loguru import logger

COURT_W = 10.0
COURT_L = 20.0
NET_Y = 10.0
FAR_SERVICE_Y = NET_Y - 6.95     # 3.05
NEAR_SERVICE_Y = NET_Y + 6.95    # 16.95

# Far->near, left->right. This is the order the calibration screen asks for.
COURT_POINTS = np.array([
    [0.0, 0.0], [10.0, 0.0],
    [0.0, FAR_SERVICE_Y], [5.0, FAR_SERVICE_Y], [10.0, FAR_SERVICE_Y],
    [0.0, NET_Y], [10.0, NET_Y],
    [0.0, NEAR_SERVICE_Y], [5.0, NEAR_SERVICE_Y], [10.0, NEAR_SERVICE_Y],
    [0.0, COURT_L], [10.0, COURT_L],
], dtype=np.float64)

# keypoint-network output index -> index in COURT_POINTS
MODEL_TO_COURT = [0, 1, 11, 10, 2, 4, 3, 5, 6, 7, 9, 8]

KP_INPUT = 640


def project(H: np.ndarray, pts: Any) -> np.ndarray:
    """Apply a 3x3 homography to (N, 2) points."""
    p = np.asarray(pts, dtype=np.float64).reshape(-1, 2)
    q = np.c_[p, np.ones(len(p))] @ H.T
    w = np.where(np.abs(q[:, 2:]) < 1e-9, 1e-9, q[:, 2:])
    return q[:, :2] / w


@dataclass
class CourtView:
    """A solved camera view. ``H`` maps pixels -> metres."""
    H: np.ndarray
    size: tuple[int, int]          # (width, height) of the source frame
    source: str                    # "user" | "auto"
    error_px: float                # RMS reprojection error
    P: np.ndarray | None = None    # 3x4 camera matrix (z up, metres), if solvable

    def __post_init__(self) -> None:
        self.Hinv = np.linalg.inv(self.H)
        if self.P is None:
            cam = _camera_from_homography(self.Hinv, self.size)
            self.P = None if cam is None else _camera_matrix(cam, self.size)

    def to_world(self, x: float, y: float) -> tuple[float, float]:
        q = project(self.H, [[x, y]])[0]
        return float(q[0]), float(q[1])

    def to_image(self, pts: Any) -> np.ndarray:
        return project(self.Hinv, pts)

    def lift(self, x: float, y: float, wx: float, wy: float) -> tuple[float, float, float] | None:
        """3-D position of an airborne ball at pixel (x, y), given that it is
        level with ground point (wx, wy): the viewing ray is cut with the
        vertical plane through that point, parallel to the net."""
        if self.P is None:
            return None
        P = self.P
        # P @ [X, wy, Z, 1] ~ [x, y, 1] -> two linear equations in X, Z
        A, b = np.zeros((2, 2)), np.zeros(2)
        for i, u in enumerate((x, y)):
            r = P[i] - u * P[2]
            A[i] = r[0], r[2]
            b[i] = -(r[1] * wy + r[3])
        try:
            X, Z = np.linalg.solve(A, b)
        except np.linalg.LinAlgError:
            return None
        return float(X), float(wy), float(max(0.0, Z))

    def roi(self) -> tuple[int, int, int, int]:
        """Pixel box that contains the court plus standing players."""
        w, h = self.size
        c = self.to_image([[0, 0], [10, 0], [0, 20], [10, 20]])
        far_h = 0.18 * float(np.ptp(c[:, 1])) + 0.05 * h
        x0, x1 = c[:, 0].min() - 0.03 * w, c[:, 0].max() + 0.03 * w
        y0, y1 = c[:, 1].min() - far_h, c[:, 1].max() + 0.03 * h
        return (int(max(0, x0)), int(max(0, y0)), int(min(w, x1)), int(min(h, y1)))


# ── camera model (square pixels, principal point at the image centre) ────────
def _camera_from_homography(Hinv: np.ndarray, size: tuple[int, int]) -> np.ndarray | None:
    """World->image homography -> [log f, rvec(3), tvec(3)] with z pointing up."""
    w, h = size
    T = np.array([[1, 0, -w / 2], [0, 1, -h / 2], [0, 0, 1.0]])
    G = T @ Hinv
    G = G / np.linalg.norm(G)
    h1, h2 = G[:, 0], G[:, 1]
    # orthogonality and equal norms of the two rotation columns give f
    cands = []
    d = h1[2] * h2[2]
    if abs(d) > 1e-12:
        cands.append((-(h1[0] * h2[0] + h1[1] * h2[1]) / d, abs(d)))
    d = h2[2] ** 2 - h1[2] ** 2
    if abs(d) > 1e-12:
        cands.append((-(h2[0] ** 2 + h2[1] ** 2 - h1[0] ** 2 - h1[1] ** 2) / d, abs(d)))
    cands = [(f2, c) for f2, c in cands if (0.3 * w) ** 2 < f2 < (6 * w) ** 2]
    f = float(np.sqrt(max(cands, key=lambda t: t[1])[0])) if cands else 1.2 * w
    M = np.diag([1 / f, 1 / f, 1]) @ G
    s = 2 / (np.linalg.norm(M[:, 0]) + np.linalg.norm(M[:, 1]))
    M = M * s
    if M[2, 2] + 5 * M[2, 0] + 10 * M[2, 1] < 0:   # court must be in front
        M = -M
    r1, r2, t = M[:, 0], M[:, 1], M[:, 2]
    # world is x right, y towards the camera, z up: x cross y = -z
    R = np.stack([r1, r2, -np.cross(r1, r2)], axis=1)
    # R is left-handed by construction; use (x, y, -z) as the right-handed basis
    Rr = np.stack([r1, r2, np.cross(r1, r2)], axis=1)
    U, _, Vt = np.linalg.svd(Rr)
    Rr = U @ Vt
    if not np.isfinite(R).all() or np.linalg.det(Rr) < 0:
        return None
    rvec, _ = cv2.Rodrigues(Rr)
    return np.r_[np.log(f), rvec.ravel(), t]


def _camera_matrix(cam: np.ndarray, size: tuple[int, int]) -> np.ndarray:
    w, h = size
    f = float(np.exp(cam[0]))
    R, _ = cv2.Rodrigues(np.asarray(cam[1:4], dtype=np.float64))
    R = R.copy()
    R[:, 2] *= -1            # store with z up
    K = np.array([[f, 0, w / 2], [0, f, h / 2], [0, 0, 1.0]])
    return K @ np.c_[R, cam[4:7]]


def _ground_homography(P: np.ndarray) -> np.ndarray:
    """World(ground)->image homography from a 3x4 camera matrix."""
    return P[:, [0, 1, 3]]


# ── white-line refinement ────────────────────────────────────────────────────
_LINES = [
    ((0.0, FAR_SERVICE_Y), (10.0, FAR_SERVICE_Y)),
    ((0.0, NEAR_SERVICE_Y), (10.0, NEAR_SERVICE_Y)),
    ((5.0, FAR_SERVICE_Y), (5.0, NEAR_SERVICE_Y)),
]


def _line_response(bgr: np.ndarray) -> np.ndarray:
    """Thin bright, unsaturated ridges (painted lines)."""
    k = max(9, int(bgr.shape[1] / 110) | 1)
    lum = bgr.min(axis=2)                       # white is bright in all channels
    lum = cv2.GaussianBlur(lum, (3, 3), 0)
    return cv2.morphologyEx(lum, cv2.MORPH_TOPHAT, np.ones((k, k), np.uint8))


def _refine(bgr: np.ndarray, Hinv: np.ndarray, kps: np.ndarray) -> tuple[np.ndarray, float]:
    """Fit a pinhole camera to the painted lines, keypoints acting as a prior.
    Returns (world->image homography, share of line samples explained)."""
    h, w = bgr.shape[:2]
    cam = _camera_from_homography(Hinv, (w, h))
    if cam is None:
        return Hinv, 0.0
    resp = _line_response(bgr).astype(np.float32)
    samples = np.concatenate([
        np.linspace(a, b, 60)[1:-1] for a, b in _LINES])
    line_dir = np.concatenate([
        np.repeat([np.subtract(b, a) / np.linalg.norm(np.subtract(b, a))], 58, axis=0)
        for a, b in _LINES])

    # Two passes. The lines fix everything except the court's width. The far
    # service line's end-points do that when they can be traced; otherwise the
    # network's points have to. (The near line is no use here: the side glass
    # mirrors it, so it looks longer than it is.)
    cam, share, rms = _fit(resp, cam, samples, line_dir, kps, None)
    G = _ground_homography(_camera_matrix(cam, (w, h)))
    best = None
    for level in (0.3, 0.45, 0.6, 0.75):
        ends = _line_ends(resp, G, FAR_SERVICE_Y, level)
        if ends:
            cand = _fit(resp, cam, samples, line_dir, kps, ends)
            if cand[1] > 0.8 * share and (best is None or cand[2] < best[2]):
                best = cand
    if best is not None and best[2] < 0.008 * w:
        cam, share = best[0], best[1]
    return _ground_homography(_camera_matrix(cam, (w, h))), share


def _fit(resp: np.ndarray, cam: np.ndarray, samples: np.ndarray, line_dir: np.ndarray,
         kps: np.ndarray, ends: list | None) -> tuple[np.ndarray, float, float]:
    from scipy.optimize import least_squares

    h, w = resp.shape
    share, rms = 0.0, 1e9
    # per-point trust in the network (px): its near corners are good, its far
    # points are pulled towards the middle
    sigma = np.full(12, (0.2 if ends else 0.03) * w)
    sigma[10:] = 0.006 * w
    for radius in ((0.022, 0.012, 0.007) if not ends else (0.03, 0.012, 0.007)):
        G = _ground_homography(_camera_matrix(cam, (w, h)))
        p = project(G, samples)
        q = project(G, samples + 0.05 * line_dir)
        t = q - p
        t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-9
        n = np.stack([-t[:, 1], t[:, 0]], axis=1)
        off = np.arange(-int(radius * w), int(radius * w) + 1)
        gx = (p[:, None, 0] + off * n[:, None, 0]).astype(np.float32)
        gy = (p[:, None, 1] + off * n[:, None, 1]).astype(np.float32)
        prof = cv2.remap(resp, gx, gy, cv2.INTER_LINEAR, borderValue=0)
        ok = prof.max(axis=1) > 28
        d = off[prof.argmax(axis=1)].astype(float)
        for li in range(3):                 # drop samples that leave their line's trend
            s = slice(li * 58, (li + 1) * 58)
            idx = np.flatnonzero(ok[s]) + li * 58
            u = (idx - li * 58) / 58.0
            fit = _robust_line(u, d[idx], tol=max(1.5, 0.0018 * w)) if len(idx) >= 12 else None
            if fit is None:
                ok[s] = False
                continue
            ok[idx[np.abs(d[idx] - (fit[0] * u + fit[1])) > max(2.0, 0.0025 * w)]] = False
        share = float(ok.mean())
        if ok.sum() < 30:
            break
        target = p + d[:, None] * n

        def residuals(c: np.ndarray) -> np.ndarray:
            G_ = _ground_homography(_camera_matrix(c, (w, h)))
            parts = [((project(G_, samples[ok]) - target[ok]) * n[ok]).sum(axis=1) / 1.5,
                     ((project(G_, COURT_POINTS) - kps) / sigma[:, None]).ravel()]
            parts += [((project(G_, [wp])[0] - ip) / (0.002 * w))[:1] for wp, ip in ends or []]
            return np.concatenate(parts)

        cam = least_squares(residuals, cam, loss="soft_l1", x_scale="jac", max_nfev=80).x
    if ends:
        G = _ground_homography(_camera_matrix(cam, (w, h)))
        e = [project(G, [wp])[0][0] - ip[0] for wp, ip in ends]
        e += list((project(G, COURT_POINTS[10:]) - kps[10:]).ravel())
        rms = float(np.sqrt(np.mean(np.square(e))))
    return cam, share, rms


def _line_ends(resp: np.ndarray, G: np.ndarray, y: float, level: float) -> list[tuple[np.ndarray, np.ndarray]]:
    """Follow the service line at world ``y`` outwards from the centre until the
    paint stops. Returns [(world point, image point)] for both ends, or []."""
    w = resp.shape[1]
    xs = np.arange(-3.0, 13.0, 0.03)
    pts = project(G, np.c_[xs, np.full(len(xs), y)])
    r = max(2, int(0.003 * w))
    gx = np.repeat(pts[:, :1], 2 * r + 1, 1).astype(np.float32)
    gy = (pts[:, 1:] + np.arange(-r, r + 1)).astype(np.float32)
    on = cv2.remap(resp, gx, gy, cv2.INTER_LINEAR, borderValue=0).max(axis=1)
    on = on > max(16.0, level * float(np.median(on[np.abs(xs - 5) < 3])))
    found = []
    for side in (-1, 1):
        i = last = int(np.abs(xs - 5).argmin())
        while 0 <= i < len(xs) and abs(i - last) * 0.03 <= (1.2 if abs(xs[last] - 5) < 3.8 else 0.35):
            if on[i]:
                last = i
            i += side
        found.append(last)
    a, b = xs[found[0]], xs[found[1]]
    # both ends must exist, sit symmetrically about the centre line and give a
    # believable width; otherwise the trace ran into clutter
    if not 8.0 < b - a < 13.8 or abs((a + b) / 2 - 5) > 0.35:
        return []
    return [(np.array([0.0, y]), pts[found[0]]), (np.array([10.0, y]), pts[found[1]])]


def _robust_line(u: np.ndarray, d: np.ndarray, tol: float) -> tuple[float, float] | None:
    best, best_n = None, 0
    rng = np.random.default_rng(0)
    for _ in range(80):
        i, j = rng.choice(len(u), 2, replace=False)
        if abs(u[i] - u[j]) < 0.1:
            continue
        a = (d[i] - d[j]) / (u[i] - u[j])
        b = d[i] - a * u[i]
        n = int((np.abs(d - a * u - b) < tol).sum())
        if n > best_n:
            best, best_n = (a, b), n
    return best if best is not None and best_n >= max(10, 0.4 * len(u)) else None


# ── public builders ──────────────────────────────────────────────────────────
def detect_keypoints(bgr: np.ndarray, model: Any, min_conf: float = 0.5) -> np.ndarray | None:
    """12 court points in pixels, COURT_POINTS order, or None.

    The network was trained on frames squashed to 640x640. Letterboxing a 16:9
    frame instead (ultralytics' default) moves every point by tens of pixels.
    """
    h, w = bgr.shape[:2]
    sq = cv2.resize(bgr, (KP_INPUT, KP_INPUT), interpolation=cv2.INTER_AREA)
    res = model.predict(sq, conf=min_conf, imgsz=KP_INPUT, verbose=False)
    if not res or res[0].keypoints is None or len(res[0].boxes) == 0:
        return None
    k = res[0].keypoints.data[int(res[0].boxes.conf.argmax())].cpu().numpy()
    if k.shape[0] != 12:
        return None
    pts = np.zeros((12, 2))
    pts[MODEL_TO_COURT] = k[:, :2] * (w / KP_INPUT, h / KP_INPUT)
    return pts


def background(frames: list[np.ndarray]) -> np.ndarray:
    """Median of a few frames of one camera view: the court without players."""
    return frames[0] if len(frames) < 3 else np.median(np.stack(frames), axis=0).astype(np.uint8)


def view_from_keypoints(bgr: np.ndarray, kps: np.ndarray) -> CourtView | None:
    h, w = bgr.shape[:2]
    G, _ = cv2.findHomography(COURT_POINTS, kps, cv2.RANSAC, 0.02 * w)
    if G is None:
        return None
    G, share = _refine(bgr, G, kps)
    err = float(np.sqrt(((project(G, COURT_POINTS) - kps) ** 2).sum(1).mean()))
    if err > 0.06 * w or not _plausible(G, (w, h)):
        logger.warning(f"court: rejected keypoints (error {err:.0f}px)")
        return None
    logger.info(f"court: solved from keypoints, {share:.0%} of the lines matched")
    return CourtView(np.linalg.inv(G), (w, h), "auto", err)


def view_from_calibration(points: list[dict], size: tuple[int, int]) -> CourtView | None:
    """Homography from the 12 clicked points (normalised 0-1). Returns None when
    the clicks do not describe a court (wrong order, stray clicks)."""
    w, h = size
    try:
        img = np.array([[float(p["x"]) * w, float(p["y"]) * h] for p in points])
    except (KeyError, TypeError, ValueError):
        return None
    if img.shape != (12, 2) or not np.isfinite(img).all():
        return None
    G, inl = cv2.findHomography(COURT_POINTS, img, cv2.RANSAC, 0.012 * w)
    if G is None or inl is None or int(inl.sum()) < 8:
        return None
    keep = inl.ravel().astype(bool)
    G, _ = cv2.findHomography(COURT_POINTS[keep], img[keep], 0)
    if G is None or not _plausible(G, size):
        return None
    err = float(np.sqrt(((project(G, COURT_POINTS[keep]) - img[keep]) ** 2).sum(1).mean()))
    return CourtView(np.linalg.inv(G), size, "user", err)


def _plausible(G: np.ndarray, size: tuple[int, int]) -> bool:
    """Convex, right way up, reasonably large."""
    w, h = size
    c = project(G, [[0, 0], [10, 0], [10, 20], [0, 20]])
    if not np.isfinite(c).all() or np.abs(c).max() > 10 * w:
        return False
    if not cv2.isContourConvex(c.astype(np.float32).reshape(-1, 1, 2)):
        return False
    area = cv2.contourArea(c.astype(np.float32))
    return (area > 0.05 * w * h and c[2:, 1].mean() > c[:2, 1].mean()
            and c[1, 0] > c[0, 0] and c[2, 0] > c[3, 0])
