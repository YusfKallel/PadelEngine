"""
sse_legacy.py — Real CV processing for the url= SSE mode.

This handles the case where LiveDashboard passes a video URL directly
(i.e. no match_id yet exists).  It runs the same real models as the
Redis pipeline:
  - TrackNet + InpaintNet  for ball tracking
  - yolov8m                for player detection
  - court keypoints YOLO   for homography

The only difference from the Redis pipeline is that results are
streamed directly to the SSE client rather than published via Redis.
"""
from __future__ import annotations

import asyncio
import math
import time
from collections import deque
from pathlib import Path
from typing import AsyncGenerator, Optional

import cv2
import numpy as np
from fastapi import Request
from loguru import logger

from app.core.config import get_settings


# ─── path resolution (shared with primary sse.py) ────────────────────────────

def _resolve_video_path(raw_url: str) -> Optional[str]:
    for prefix in ("http://localhost:8000", "http://localhost:8001", "http://127.0.0.1:8000"):
        if raw_url.startswith(prefix):
            raw_url = raw_url[len(prefix):]
            break

    if raw_url.startswith("/media/"):
        rel   = raw_url[len("/media/"):]
        store = Path(get_settings().LOCAL_STORAGE_DIR)
        for p in (store / rel, store / "media" / rel):
            if p.exists():
                return str(p)
        logger.warning(f"Media path not found: {raw_url!r}")
        return None

    if Path(raw_url).is_absolute() and Path(raw_url).exists():
        return raw_url

    filename = Path(raw_url).name
    store    = Path(get_settings().LOCAL_STORAGE_DIR)
    for sub in ("uploads", "media/uploads", "matches", ""):
        p = (store / sub / filename) if sub else (store / filename)
        if p.exists():
            return str(p)

    logger.warning(f"Cannot resolve: {raw_url!r}")
    return None


async def _download_youtube(url: str, match_id: str) -> Optional[str]:
    try:
        import yt_dlp
    except ImportError:
        logger.warning("yt-dlp not installed")
        return None

    out_dir  = Path(get_settings().LOCAL_STORAGE_DIR) / "matches" / match_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = str(out_dir / "source.mp4")

    if Path(out_path).exists():
        return out_path

    ydl_opts = {
        "format" : "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720]/best",
        "outtmpl" : out_path,
        "quiet"   : True,
        "no_warnings": True,
    }
    loop = asyncio.get_event_loop()
    try:
        await loop.run_in_executor(None, lambda: yt_dlp.YoutubeDL(ydl_opts).download([url]))
        return out_path if Path(out_path).exists() else None
    except Exception as exc:
        logger.error(f"yt-dlp: {exc}")
        return None


# ─── court keypoint extraction → 4 image corners ────────────────────────────

def _detect_court_corners(frame: np.ndarray) -> Optional[np.ndarray]:
    """
    Use the padel court keypoints YOLO model to find 4 court corners.
    Falls back to a fixed-margin rectangle if the model is unavailable.
    Returns (4, 2) float32 array in image pixels, or None.
    """
    from app.cv.models.model_manager import model_manager
    model = model_manager.get_model("court_keypoints_detector")

    if model is not None:
        try:
            results = model.predict(frame, verbose=False)
            if results and results[0].keypoints is not None:
                kps = results[0].keypoints.data[0].cpu().numpy()  # (K, 3)
                pts = kps[:, :2].astype(np.float32)
                if len(pts) >= 4:
                    # Use the 4 extreme corners of the convex hull
                    hull   = cv2.convexHull(pts)
                    approx = cv2.approxPolyDP(hull, 0.02 * cv2.arcLength(hull, True), True)
                    if len(approx) == 4:
                        return approx.reshape(4, 2)
                    # Fallback: pick 4 extreme points (top-left, top-right, bot-right, bot-left)
                    tl = pts[np.argmin(pts[:, 0] + pts[:, 1])]
                    tr = pts[np.argmin(-pts[:, 0] + pts[:, 1])]
                    br = pts[np.argmax(pts[:, 0] + pts[:, 1])]
                    bl = pts[np.argmax(-pts[:, 0] + pts[:, 1])]
                    return np.array([tl, tr, br, bl], dtype=np.float32)
        except Exception as exc:
            logger.debug(f"Court keypoints model error: {exc}")

    # Hard fallback: fixed margins (10% / 90%)
    h, w = frame.shape[:2]
    return np.array([
        [w * 0.10, h * 0.20],
        [w * 0.90, h * 0.20],
        [w * 0.90, h * 0.90],
        [w * 0.10, h * 0.90],
    ], dtype=np.float32)


def _build_homography(img_corners: np.ndarray) -> Optional[np.ndarray]:
    COURT_W, COURT_H = 10.0, 20.0
    world = np.array([[0,0],[COURT_W,0],[COURT_W,COURT_H],[0,COURT_H]], dtype=np.float32)
    H, _ = cv2.findHomography(img_corners, world, cv2.RANSAC, 5.0)
    return H


# ─── contour-based ball extraction (from tmp_ref predict.py) ─────────────────

def _extract_ball_from_heatmap(
    heatmap: np.ndarray,          # (H, W) float32, already thresholded
    orig_w: int, orig_h: int,
    model_w: int = 512, model_h: int = 288,
) -> Optional[tuple[float, float, float]]:
    """
    Replicate predict_location() from tmp_ref.
    Returns (cx_orig, cy_orig, max_val) or None.
    Uses cv2.findContours → largest contour centroid (sub-pixel accuracy).
    """
    max_val = float(heatmap.max())
    if max_val == 0:
        return None

    hm_uint8 = (heatmap * 255).astype(np.uint8)
    cnts, _ = cv2.findContours(hm_uint8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not cnts:
        return None

    # Largest contour by bounding-box area
    rects     = [cv2.boundingRect(c) for c in cnts]
    best      = max(range(len(rects)), key=lambda i: rects[i][2] * rects[i][3])
    x, y, w, h = rects[best]
    cx_model  = x + w / 2.0
    cy_model  = y + h / 2.0

    cx_orig = cx_model * (orig_w / model_w)
    cy_orig = cy_model * (orig_h / model_h)
    return cx_orig, cy_orig, max_val


# ─── InpaintNet gap filling (ported from tmp_ref) ────────────────────────────

def _generate_inpaint_mask(
    y_arr: np.ndarray,   # raw y pixel coords (0 = invisible)
    vis_arr: np.ndarray, # 0/1 visibility
    th_h: float,         # pixel threshold (e.g. frame_h * 0.05)
) -> np.ndarray:
    """
    Direct port of generate_inpaint_mask() from tmp_ref/trackers/ball_tracker/ball_tracker.py.
    Returns a boolean mask of shape (N,): True = gap to inpaint.
    """
    mask = np.zeros_like(y_arr, dtype=np.float32)
    i = 0
    while i < len(vis_arr):
        # advance to first invisible frame
        while i < len(vis_arr) - 1 and vis_arr[i] == 1:
            i += 1
        j = i
        # advance to next visible frame
        while j < len(vis_arr) - 1 and vis_arr[j] == 0:
            j += 1
        if j == i:
            break
        if i == 0 and j < len(y_arr) and y_arr[j] > th_h:
            mask[:j] = 1.0
        elif (i > 1 and y_arr[i - 1] > th_h) and (j < len(y_arr) and y_arr[j] > th_h):
            mask[i:j] = 1.0
        i = j
    return mask


def _run_inpaintnet(
    model,
    x_norm: np.ndarray,   # (N,) normalised x  [0,1]
    y_norm: np.ndarray,   # (N,) normalised y  [0,1]
    mask:   np.ndarray,   # (N,) float32 0/1
    device: str,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Run InpaintNet on a trajectory.
    Returns (x_filled_norm, y_filled_norm).
    Blends: output * mask + input * (1 - mask)  — unchanged where visible.
    """
    import torch

    COOR_TH = 1.0 / math.sqrt(288**2 + 512**2) * 50  # same as tmp_ref

    xy    = np.stack([x_norm, y_norm], axis=-1).astype(np.float32)   # (N, 2)
    xy_t  = torch.tensor(xy, dtype=torch.float32).unsqueeze(0)         # (1, N, 2)
    msk_t = torch.tensor(mask[:, None], dtype=torch.float32).unsqueeze(0)  # (1, N, 1)

    if device != "cpu":
        xy_t  = xy_t.to(device)
        msk_t = msk_t.to(device)

    with torch.no_grad():
        out = model(xy_t, msk_t).cpu().numpy()[0]  # (N, 2)

    # Blend: only fill the masked (invisible) frames
    out_x = out[:, 0] * mask + x_norm * (1 - mask)
    out_y = out[:, 1] * mask + y_norm * (1 - mask)

    # Zero-out sub-threshold predictions (ball truly out of frame)
    zero_mask = (out_x < COOR_TH) & (out_y < COOR_TH)
    out_x[zero_mask] = 0.0
    out_y[zero_mask] = 0.0

    return out_x, out_y


# ─── speed tracker ────────────────────────────────────────────────────────────

class _SpeedTracker:
    """Exponential smoothing + real-world speed from homography."""
    ALPHA = 0.45

    def __init__(self, fps: float):
        self.fps   = fps
        self.sx    : Optional[float] = None
        self.sy    : Optional[float] = None
        self.prev_w: Optional[np.ndarray] = None   # world coords last frame

    def update(
        self,
        pct_x   : float,
        pct_y   : float,
        H       : Optional[np.ndarray],
        frame_w : int = 640,
        frame_h : int = 360,
    ) -> tuple[float, float, float]:
        """
        Returns (smoothed_pct_x, smoothed_pct_y, speed_kmh).
        frame_w/h are the ORIGINAL video dimensions — used to back-convert
        % coords to the pixel space in which H was estimated.
        """
        if self.sx is None:
            self.sx, self.sy = pct_x, pct_y
        else:
            self.sx = self.ALPHA * pct_x + (1 - self.ALPHA) * self.sx
            self.sy = self.ALPHA * pct_y + (1 - self.ALPHA) * self.sy

        speed = 0.0
        if H is not None:
            # Back-convert % to original pixel space (H was built on original frame)
            px  = self.sx / 100.0 * frame_w
            py  = self.sy / 100.0 * frame_h
            pt  = np.array([[[px, py]]], dtype=np.float32)
            wpt = cv2.perspectiveTransform(pt, H)[0][0]
            if self.prev_w is not None:
                dist_m   = float(np.linalg.norm(wpt - self.prev_w))
                speed_ms = dist_m * self.fps
                speed    = max(0.0, min(speed_ms * 3.6, 220.0))
            self.prev_w = wpt

        return self.sx, self.sy, speed


# ─── main entry point ─────────────────────────────────────────────────────────

async def process_video_legacy(
    video_url: str,
    match_id : str,
    request  : Request,
) -> AsyncGenerator[dict, None]:
    """
    Real CV inference for the legacy url= SSE path.

    Uses:  TrackNet (ball)  +  yolov8m (players)  +  court-kp YOLO (homography)
    Streams frame dicts compatible with LiveDashboard SSE handler.
    """
    from app.cv.models.model_manager import model_manager

    settings = get_settings()
    device   = "mps" if settings.USE_MPS else "cpu"

    # ── resolve video ────────────────────────────────────────────────────────
    is_yt = any(k in video_url for k in ("youtube.com", "youtu.be"))
    if is_yt:
        yield {"type": "status", "message": "Downloading YouTube video…"}
        video_path = await _download_youtube(video_url, match_id)
    else:
        video_path = _resolve_video_path(video_url)

    if not video_path or not Path(video_path).exists():
        yield {"type": "error", "message": f"Video not found: {video_url!r}"}
        return

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        yield {"type": "error", "message": f"Cannot open: {video_path}"}
        return

    fps     = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frame_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    frame_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    n_fr    = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    cap.release()

    logger.info(f"Legacy CV: {frame_w}x{frame_h} @ {fps:.1f}fps, {n_fr} frames, {video_path}")
    yield {"type": "metadata", "width": frame_w, "height": frame_h, "fps": fps, "total_frames": n_fr}

    # ── load models ──────────────────────────────────────────────────────────
    tracknet_model = model_manager.get_model("tracknet_ball_detector")
    inpaint_model  = model_manager.get_model("inpaintnet")
    player_model   = model_manager.get_model("person_detector")

    tracknet_info = model_manager.get_model_info("tracknet_ball_detector")
    seq_len       = tracknet_info.get("seq_len", 8)
    bg_mode       = tracknet_info.get("bg_mode", "concat")
    inpaint_slen  = model_manager.get_model_info("inpaintnet").get("seq_len", 16)

    MODEL_W, MODEL_H = 512, 288
    CONF_TH = 0.75     # FIX-2: raised from 0.50 — reduces false positives on noise

    # ── pass 1: build median background + collect all frames ─────────────────
    yield {"type": "status", "message": "Building background model…"}

    cap = cv2.VideoCapture(video_path)
    median_rgb: Optional[np.ndarray] = None
    all_frames_bgr: list[np.ndarray] = []
    sample_idx = 0

    if bg_mode in ("concat", "subtract"):
        median_samples: list[np.ndarray] = []
        step = max(1, n_fr // 400)
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            all_frames_bgr.append(frame)
            if sample_idx % step == 0 and len(median_samples) < 400:
                rgb = cv2.cvtColor(cv2.resize(frame, (MODEL_W, MODEL_H)), cv2.COLOR_BGR2RGB)
                median_samples.append(rgb.astype(np.float32) / 255.0)
            sample_idx += 1
        cap.release()

        if median_samples:
            med = np.median(np.stack(median_samples, axis=0), axis=0)
            median_rgb = np.moveaxis(med, -1, 0)   # (3, H, W)
            logger.info(f"Median built from {len(median_samples)} samples")
    else:
        # no bg mode — still need all frames
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            all_frames_bgr.append(frame)
        cap.release()

    total = len(all_frames_bgr)
    if total == 0:
        yield {"type": "error", "message": "No frames extracted from video"}
        return

    # ── pass 2: court detection on frame 0 ───────────────────────────────────
    H_mat: Optional[np.ndarray] = None
    if len(all_frames_bgr) > 0:
        corners = _detect_court_corners(all_frames_bgr[0])
        if corners is not None:
            H_mat = _build_homography(corners)
            logger.info(f"Court homography built, corners={corners.tolist()}")

    # ── pass 3: TrackNet inference ────────────────────────────────────────────
    yield {"type": "status", "message": "Running TrackNet ball tracker…"}

    import torch

    # raw trajectory buffers
    traj_x    : list[float] = []
    traj_y    : list[float] = []
    traj_vis  : list[int]   = []

    frame_buf: deque = deque(maxlen=seq_len)

    for idx, bgr in enumerate(all_frames_bgr):
        rgb_res  = cv2.cvtColor(cv2.resize(bgr, (MODEL_W, MODEL_H)), cv2.COLOR_BGR2RGB)
        frame_chw = np.moveaxis(rgb_res.astype(np.float32) / 255.0, -1, 0)
        frame_buf.append(frame_chw)

        cx_orig, cy_orig, vis = 0.0, 0.0, 0

        if tracknet_model is not None and len(frame_buf) == seq_len:
            buf_list = list(frame_buf)
            if bg_mode == "concat":
                if median_rgb is None:
                    channels = np.concatenate(buf_list, axis=0)
                else:
                    channels = np.concatenate([median_rgb] + buf_list, axis=0)
            elif bg_mode == "subtract":
                if median_rgb is not None:
                    diffs    = [np.abs(f - median_rgb).mean(axis=0, keepdims=True) for f in buf_list]
                    channels = np.concatenate(diffs, axis=0)
                else:
                    channels = np.concatenate(buf_list, axis=0)
            else:
                channels = np.concatenate(buf_list, axis=0)

            x_t = torch.from_numpy(channels).unsqueeze(0).float()
            if device != "cpu":
                x_t = x_t.to(device)

            with torch.no_grad():
                y_pred = tracknet_model(x_t)

            heatmap = y_pred[0, -1].cpu().numpy()
            thresh  = (heatmap > CONF_TH).astype(np.uint8)  # FIX-1: contour extraction
            result  = _extract_ball_from_heatmap(thresh, frame_w, frame_h, MODEL_W, MODEL_H)

            if result is not None:
                cx_orig, cy_orig, _ = result
                vis = 1

        traj_x.append(cx_orig)
        traj_y.append(cy_orig)
        traj_vis.append(vis)

    # ── pass 4: InpaintNet gap filling ────────────────────────────────────────
    if inpaint_model is not None and any(v == 0 for v in traj_vis):
        yield {"type": "status", "message": "Running InpaintNet gap filler…"}
        try:
            x_arr   = np.array(traj_x,   dtype=np.float32)
            y_arr   = np.array(traj_y,   dtype=np.float32)
            vis_arr = np.array(traj_vis, dtype=np.float32)

            # FIX-3: proper generate_inpaint_mask — only fill plausible gaps
            mask = _generate_inpaint_mask(y_arr, vis_arr, th_h=frame_h * 0.05)

            # normalise to [0,1] for InpaintNet
            x_norm = x_arr / frame_w
            y_norm = y_arr / frame_h

            x_filled, y_filled = _run_inpaintnet(inpaint_model, x_norm, y_norm, mask, device)

            # de-normalise
            traj_x   = (x_filled * frame_w).tolist()
            traj_y   = (y_filled * frame_h).tolist()
            # update visibility: filled positions get vis=1 if non-zero
            for i in range(len(traj_vis)):
                if traj_vis[i] == 0 and (traj_x[i] > 1e-3 or traj_y[i] > 1e-3):
                    traj_vis[i] = 1
            logger.info("InpaintNet gap filling applied")
        except Exception as exc:
            logger.warning(f"InpaintNet failed, using linear fill: {exc}")
            # linear fallback
            x_arr = np.where(np.array(traj_vis) == 1, traj_x, np.nan)
            y_arr = np.where(np.array(traj_vis) == 1, traj_y, np.nan)
            import pandas as pd
            traj_x = pd.Series(x_arr).interpolate(limit=5).ffill().bfill().tolist()
            traj_y = pd.Series(y_arr).interpolate(limit=5).ffill().bfill().tolist()

    # ── pass 5: stream merged ball + player frames ────────────────────────────
    yield {"type": "status", "message": "Streaming results…"}

    speed_tracker  = _SpeedTracker(fps)
    target_fps     = min(fps, 25.0)
    t0             = time.time()

    for idx, bgr in enumerate(all_frames_bgr):
        if await request.is_disconnected():
            break

        # ── ball ─────────────────────────────────────────────────────────────
        cx_px = traj_x[idx]
        cy_px = traj_y[idx]
        vis   = traj_vis[idx]

        pct_x = cx_px / frame_w * 100
        pct_y = cy_px / frame_h * 100
        sx, sy, speed_kmh = speed_tracker.update(pct_x, pct_y, H_mat, frame_w, frame_h)

        ball = {
            "x"         : round(sx, 2),
            "y"         : round(sy, 2),
            "z"         : 0.0,
            "speed"     : round(speed_kmh, 1),
            "visible"   : bool(vis),
            "confidence": 0.9 if vis else 0.0,
        }

        # ── players ───────────────────────────────────────────────────────────
        players: list[dict] = []
        if player_model is not None:
            try:
                results = player_model.predict(bgr, classes=[0], conf=0.5, verbose=False)
                if results and results[0].boxes:
                    boxes = results[0].boxes.xyxy.cpu().numpy()
                    confs = results[0].boxes.conf.cpu().numpy()
                    # FIX-1 corollary: min area filter (< 0.5% of frame = noise)
                    min_area = 0.005 * frame_w * frame_h
                    valid = [(b, c) for b, c in zip(boxes, confs)
                             if (b[2]-b[0])*(b[3]-b[1]) >= min_area]
                    valid.sort(key=lambda bc: -bc[1])
                    for i, (box, conf) in enumerate(valid[:4]):
                        x1, y1, x2, y2 = box
                        cx_p, cy_p = (x1+x2)/2, (y1+y2)/2

                        # FIX-4: compute pos_3d via homography ─────────────────
                        pos_3d = [float(cx_p/frame_w*10), float(cy_p/frame_h*20)]
                        if H_mat is not None:
                            wpt = cv2.perspectiveTransform(
                                np.array([[[cx_p, cy_p]]], dtype=np.float32), H_mat
                            )[0][0]
                            pos_3d = [float(wpt[0]), float(wpt[1])]

                        players.append({
                            "id"         : i,
                            "bbox"       : [
                                float(x1/frame_w*100), float(y1/frame_h*100),
                                float(x2/frame_w*100), float(y2/frame_h*100),
                            ],
                            "pos_3d"     : pos_3d,
                            "tracking_id": f"p{i}",
                            "confidence" : float(conf),
                        })
            except Exception as exc:
                logger.debug(f"Player detection error frame {idx}: {exc}")

        payload = {
            "match_id"    : match_id,
            "frame_number": idx,
            "timestamp"   : int(idx / fps * 1000),
            "ball"        : ball,
            "players"     : players,
            "events"      : [],
        }
        yield payload

        # pace stream to video FPS
        expected = idx / target_fps
        elapsed  = time.time() - t0
        sleep    = max(0.0, expected - elapsed)
        if sleep > 0.001:
            await asyncio.sleep(sleep)

    yield {"type": "complete", "match_id": match_id, "frames": total}
    logger.info(f"Legacy CV stream complete: {match_id}, {total} frames")
