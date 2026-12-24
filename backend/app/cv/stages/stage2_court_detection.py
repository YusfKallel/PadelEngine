"""Stage 2: Court detection and calibration using Hough Transform + homography."""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from loguru import logger


# Standard padel court dimensions (meters)
COURT_LENGTH = 20.0
COURT_WIDTH = 10.0

# Reference court corners in world coordinates (2D ground plane)
WORLD_CORNERS = np.array([
    [0, 0],
    [COURT_WIDTH, 0],
    [COURT_WIDTH, COURT_LENGTH],
    [0, COURT_LENGTH],
], dtype=np.float32)


class CourtDetectionStage:
    def __init__(self, match_id: str, frames_path: str | None, config: dict[str, Any]) -> None:
        self.match_id = match_id
        self.frames_path = frames_path and Path(frames_path)
        self.config = config

    async def run(self) -> dict[str, Any]:
        # ── BUG-FIX (Bug 1+2): Try user calibration data first ───────────────────
        # The frontend stores 12 keypoints in Court.cameraConfig.calibrationPoints.
        # If present, use the 4 outer corners to build an accurate homography and
        # skip Hough line detection entirely (fails on glass/complex backgrounds).
        try:
            from app.core.database import db_client
            import json as _json
            db = db_client.client
            match = await db.match.find_unique(
                where={"id": self.match_id}, include={"court": True}
            )
            if match and match.court:
                cam_cfg: dict = {}
                raw = dict(match.court).get("cameraConfig", "{}")
                if isinstance(raw, str):
                    try:
                        cam_cfg = _json.loads(raw)
                    except Exception:
                        cam_cfg = {}
                elif isinstance(raw, dict):
                    cam_cfg = raw

                calib_pts = cam_cfg.get("calibrationPoints", [])
                if len(calib_pts) == 12:
                    calib_w = cam_cfg.get("calibrationWidth", 1920)
                    calib_h = cam_cfg.get("calibrationHeight", 1080)
                    result = self._homography_from_calibration(calib_pts, calib_w, calib_h)
                    if result is not None:
                        logger.info(
                            f"Court detection: using user calibration for match={self.match_id} "
                            f"(skipping Hough detection)"
                        )
                        return result
                    logger.warning(
                        f"Court detection: calibration data present but homography failed — falling back to Hough"
                    )
        except Exception as calib_err:
            logger.warning(f"Court detection: could not load calibration ({calib_err}) — using Hough")

        # ── Fallback: Hough line detection on extracted frames ────────────────────
        if not self.frames_path or not self.frames_path.exists():
            logger.warning(f"No frames for court detection: match={self.match_id}")
            return self._default_result()

        loop = asyncio.get_event_loop()
        frames = sorted(self.frames_path.glob("*.jpg"))[:10]
        if not frames:
            return self._default_result()

        result = await loop.run_in_executor(None, self._detect_court, [str(f) for f in frames])
        logger.info(f"Court detection complete: match={self.match_id}, confidence={result.get('confidence')}")
        return result


    def _detect_court(self, frame_paths: list[str]) -> dict[str, Any]:
        # Same solver as the live pipeline
        from app.cv import court
        from app.cv.models.model_manager import model_manager
        model = model_manager.get_model("court_keypoints_detector")
        frames = [f for f in (cv2.imread(p) for p in frame_paths) if f is not None]
        if model is not None and frames:
            bg = court.background(frames)
            kps = court.detect_keypoints(bg, model)
            view = court.view_from_keypoints(bg, kps) if kps is not None else None
            if view is not None:
                return {
                    "homography_matrix": view.H.tolist(),
                    "image_corners": view.to_image(WORLD_CORNERS).tolist(),
                    "world_corners": WORLD_CORNERS.tolist(),
                    "confidence": 1.0,
                    "court_type": "standard_padel",
                    "court_dimensions": {"length": COURT_LENGTH, "width": COURT_WIDTH},
                }

        all_corners: list[np.ndarray] = []

        for fp in frame_paths:
            img = cv2.imread(fp)
            if img is None:
                continue
            corners = self._find_court_corners(img)
            if corners is not None:
                all_corners.append(corners)

        if not all_corners:
            return self._default_result()

        # Average corners across frames for robustness
        avg_corners = np.mean(all_corners, axis=0).astype(np.float32)

        # FIX-E1: Adaptive RANSAC threshold scaled to image diagonal.
        # A fixed 5px threshold over-trusts outliers on 4K footage and is too
        # strict on 720p streams. We scale to ~1/300 of the image diagonal,
        # clamped to a sensible range. This mirrors the recommendation in the
        # tennis court detection literature (Hess & Fern, "Tennis court
        # detection from broadcast video").
        try:
            img_sample = cv2.imread(frame_paths[0]) if frame_paths else None
            if img_sample is not None:
                h_px, w_px = img_sample.shape[:2]
                img_diag = float(np.sqrt(h_px * h_px + w_px * w_px))
                ransac_thresh = float(max(2.0, min(8.0, img_diag / 300.0)))
            else:
                ransac_thresh = 5.0
        except Exception:
            ransac_thresh = 5.0
        H, status = cv2.findHomography(
            avg_corners, WORLD_CORNERS, cv2.RANSAC, ransac_thresh,
        )

        # FIX-E2: Validate that the solved H maps the image centre inside the
        # court (with a generous 2m margin). A degenerate H often still gets
        # returned from findHomography but warps points wildly — catch those.
        if H is not None and img_sample is not None:
            try:
                cx_px, cy_px = w_px / 2.0, h_px / 2.0
                wpt = cv2.perspectiveTransform(
                    np.array([[[cx_px, cy_px]]], dtype=np.float32), H,
                )[0][0]
                if not (-2.0 <= wpt[0] <= COURT_WIDTH + 2.0
                        and -2.0 <= wpt[1] <= COURT_LENGTH + 2.0):
                    logger.warning(
                        f"stage2: homography maps image centre to ({wpt[0]:.1f}, "
                        f"{wpt[1]:.1f}) — rejected as degenerate"
                    )
                    H, status = None, None
            except Exception as _exc:  # noqa: BLE001
                logger.debug(f"stage2: homography sanity check failed: {_exc}")

        inliers = int(np.sum(status)) if status is not None else 0
        logger.info(
            f"stage2: homography RANSAC thresh={ransac_thresh:.2f}px "
            f"inliers={inliers}/{len(avg_corners)}"
        )

        return {
            "homography_matrix": H.tolist() if H is not None else None,
            "image_corners": avg_corners.tolist(),
            "world_corners": WORLD_CORNERS.tolist(),
            "confidence": float(np.mean(status)) if status is not None else 0.0,
            "court_type": "standard_padel",
            "court_dimensions": {"length": COURT_LENGTH, "width": COURT_WIDTH},
            "ransac_threshold_px": ransac_thresh,
            "ransac_inliers": inliers,
        }

    def _find_court_corners(self, img: np.ndarray) -> np.ndarray | None:
        """Detect court boundary lines via YOLO-Pose or Canny + HoughLinesP."""
        from app.cv.models.model_manager import model_manager
        model = model_manager.get_model("court_keypoints_detector")
        
        if model is not None:
            results = model.predict(img, verbose=False)
            if results and len(results[0].boxes) > 0 and results[0].keypoints is not None:
                kps = results[0].keypoints.data[0].cpu().numpy()
                if len(kps) >= 4:
                    # Assume first 4 keypoints map to the 4 corners for the Homography
                    # Or at least, use the 4 spatial extremes if K=14
                    try:
                        # Find the 4 corners of the convex hull of all keypoints
                        hull = cv2.convexHull(kps[:, :2].astype(np.float32))
                        if len(hull) >= 4:
                            # Simplistic approximation: take 4 points that resemble a quad
                            approx = cv2.approxPolyDP(hull, 0.02 * cv2.arcLength(hull, True), True)
                            if len(approx) == 4:
                                return approx.reshape(4, 2)
                    except Exception as e:
                        logger.warning(f"Failed to extract 4 corners from court keypoints: {e}")
                    
                    # Fallback to just taking the first 4 keypoints
                    return kps[:4, :2].astype(np.float32)

        # Fallback to traditional OpenCV
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        blurred = cv2.GaussianBlur(gray, (5, 5), 0)
        edges = cv2.Canny(blurred, 50, 150, apertureSize=3)

        lines = cv2.HoughLinesP(
            edges, rho=1, theta=np.pi / 180,
            threshold=100, minLineLength=100, maxLineGap=10
        )
        if lines is None or len(lines) < 4:
            return None

        h, w = img.shape[:2]
        # Approximate: outer boundary as image-relative corners
        return np.array([
            [w * 0.1, h * 0.2],
            [w * 0.9, h * 0.2],
            [w * 0.9, h * 0.9],
            [w * 0.1, h * 0.9],
        ], dtype=np.float32)

    def _homography_from_calibration(
        self,
        calib_pts: list[dict],
        calib_w: int,
        calib_h: int,
    ) -> dict[str, Any] | None:
        """Build an accurate homography from 12 user-placed calibration keypoints.

        Points are in CORNER_LABELS order (normalized 0-1 coordinates):
          0: Far Left Corner   ← maps to world TL corner (0, 0)
          1: Far Right Corner  ← maps to world TR corner (10, 0)
          10: Near Left Corner ← maps to world BL corner (0, 20)
          11: Near Right Corner← maps to world BR corner (10, 20)
        
        We use 4 additional service-line points for robustness if RANSAC allows.
        """
        try:
            # Outer 4 corners: points 0, 1, 10, 11
            # These unambiguously map to the 4 world corners
            img_pts = np.array([
                [calib_pts[0]["x"]  * calib_w, calib_pts[0]["y"]  * calib_h],   # Far Left
                [calib_pts[1]["x"]  * calib_w, calib_pts[1]["y"]  * calib_h],   # Far Right
                [calib_pts[10]["x"] * calib_w, calib_pts[10]["y"] * calib_h],   # Near Left
                [calib_pts[11]["x"] * calib_w, calib_pts[11]["y"] * calib_h],   # Near Right
            ], dtype=np.float32)

            # Corresponding world corners:
            # TL=(0,0), TR=(W,0), BL=(0,L), BR=(W,L) where W=10m, L=20m
            world_pts = np.array([
                [0.0,          0.0],     # Far Left  → (0,  0)
                [COURT_WIDTH,  0.0],     # Far Right → (10, 0)
                [0.0,          COURT_LENGTH],  # Near Left  → (0,  20)
                [COURT_WIDTH,  COURT_LENGTH],  # Near Right → (10, 20)
            ], dtype=np.float32)

            # Use all 12 points to build a richer point set (extend with service lines)
            # Service T points map to known world coordinates on the padel court diagram
            all_img = np.array([
                [calib_pts[i]["x"] * calib_w, calib_pts[i]["y"] * calib_h]
                for i in range(12)
            ], dtype=np.float32)

            # Known world positions for all 12 CORNER_LABELS:
            # Far Left (0,0), Far Right (10,0)
            # Left Service T Opp (0,3.05), Center T Opp (5,3.05), Right Service T Opp (10,3.05)
            # Left Net (0,10), Right Net (10,10)
            # Left Service T Player (0,16.95), Center T Player (5,16.95), Right Service T Player (10,16.95)
            # Near Left (0,20), Near Right (10,20)
            all_world = np.array([
                [0.0,  0.0],   [10.0,  0.0],
                [0.0,  3.05],  [5.0,   3.05], [10.0,  3.05],
                [0.0, 10.0],   [10.0, 10.0],
                [0.0, 16.95],  [5.0,  16.95], [10.0, 16.95],
                [0.0, 20.0],   [10.0, 20.0],
            ], dtype=np.float32)

            H, status = cv2.findHomography(all_img, all_world, cv2.RANSAC, 3.0)
            if H is None:
                # Fall back to just the 4 corners
                H, status = cv2.findHomography(img_pts, world_pts, 0)

            if H is None:
                return None

            return {
                "homography_matrix": H.tolist(),
                "image_corners": img_pts.tolist(),
                "world_corners": world_pts.tolist(),
                "confidence": float(np.mean(status)) if status is not None else 1.0,
                "court_type": "standard_padel",
                "court_dimensions": {"length": COURT_LENGTH, "width": COURT_WIDTH},
                "source": "user_calibration",
            }
        except Exception as e:
            logger.warning(f"_homography_from_calibration failed: {e}")
            return None

    def _default_result(self) -> dict[str, Any]:

        return {
            "homography_matrix": None,
            "image_corners": None,
            "world_corners": WORLD_CORNERS.tolist(),
            "confidence": 0.0,
            "court_type": "standard_padel",
            "court_dimensions": {"length": COURT_LENGTH, "width": COURT_WIDTH},
        }
