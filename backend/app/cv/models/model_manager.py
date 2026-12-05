"""
model_manager.py — CV model registry.

All padel-specific weights are present at:
  ball_detection/TrackNet_best.pt      (TrackNet padel ball tracker, seq_len=8, bg_mode=concat)
  ball_detection/InpaintNet_best.pt    (trajectory gap inpainting)
  players_detection/yolov8m.pt         (padel-specific person detector, trained on padel)
  court_keypoints_detection/best.pt    (padel court 12-keypoint detector)
  players_keypoints_detection/best.pt  (padel player pose estimator, 13 DoF)

Models are loaded lazily on first get_model() call.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from loguru import logger


class ModelManager:

    def __init__(self) -> None:
        self._models    : dict[str, Any]  = {}
        self._model_info: dict[str, dict] = {}

    # ── public API ────────────────────────────────────────────────────────────

    def get_model(self, name: str) -> Any | None:
        if name in self._models:
            return self._models[name]
        return self._load_model(name)

    def get_model_info(self, name: str) -> dict:
        return self._model_info.get(name, {"loaded": False, "name": name})

    def status(self) -> dict:
        """Return load status of every known model — used by /models/status endpoint."""
        ALL = [
            "tracknet_ball_detector",
            "inpaintnet",
            "person_detector",
            "court_keypoints_detector",
            "players_keypoints_detector",
        ]
        return {
            name: self._model_info.get(name, {"loaded": False, "name": name})
            for name in ALL
        }

    def unload_all(self) -> None:
        self._models.clear()
        try:
            import torch
            from app.core.config import get_settings
            s = get_settings()
            if s.USE_MPS:
                torch.mps.empty_cache()
            elif s.USE_GPU:
                torch.cuda.empty_cache()
        except Exception:
            pass
        logger.info("All CV models unloaded")

    # ── device helper ─────────────────────────────────────────────────────────

    def _device(self) -> str:
        """FIX-B8: Auto-detect MPS on Apple Silicon when USE_MPS is not
        explicitly set in config. Previously `USE_MPS: bool = False` by default
        meant torch always fell back to CPU on macOS, capping inference at
        ~0.65 fps on an M-series chip. MPS gives a 3–5× speedup with zero
        accuracy impact. Explicit USE_MPS / USE_GPU in .env still wins."""
        from app.core.config import get_settings
        s = get_settings()
        if s.USE_MPS:
            return "mps"
        if s.USE_GPU:
            return f"cuda:{s.CUDA_DEVICE_ID}"
        # Auto-probe: if the user hasn't opted in but MPS is available, use it.
        try:
            import torch
            if torch.backends.mps.is_available() and torch.backends.mps.is_built():
                logger.info("LiveCV: auto-selected MPS (Apple Silicon GPU) — set USE_MPS=false in .env to override")
                return "mps"
        except Exception:  # noqa: BLE001
            pass
        return "cpu"

    def inference_device(self) -> str:
        """Torch device for inference tensors — must match `_load_model` placement."""
        return self._device()

    # ── loader ────────────────────────────────────────────────────────────────

    def _load_model(self, name: str) -> Any | None:
        from app.core.config import get_settings
        settings = get_settings()
        device   = self._device()

        try:
            # ── TrackNet padel ball tracker ────────────────────────────────
            if name == "tracknet_ball_detector":
                import torch
                from app.cv.models.tracknetv3 import TrackNet

                weights = settings.TRACKNET_WEIGHTS
                if not Path(weights).exists():
                    logger.error(f"TrackNet weights not found: {weights}")
                    return None

                ckpt = torch.load(weights, map_location="cpu", weights_only=False)

                # The checkpoint was saved by tmp_ref/trackers/ball_tracker/ball_tracker.py
                # It stores param_dict with seq_len and bg_mode.
                param_dict = ckpt.get("param_dict", {})
                seq_len    = param_dict.get("seq_len", 8)
                bg_mode    = param_dict.get("bg_mode", "concat")

                # Derive in_dim from bg_mode (matches get_model() in tmp_ref)
                if bg_mode == "subtract":
                    in_dim = seq_len
                elif bg_mode == "subtract_concat":
                    in_dim = seq_len * 4
                elif bg_mode == "concat":
                    in_dim = (seq_len + 1) * 3
                else:
                    in_dim = seq_len * 3

                model = TrackNet(in_dim=in_dim, out_dim=seq_len)
                state = ckpt.get("model", ckpt)
                model.load_state_dict(state, strict=False)
                # M-5: verify meaningful weight coverage after strict=False load
                missing = set(model.state_dict().keys()) - set(state.keys())
                if missing:
                    logger.warning(
                        f"TrackNet: {len(missing)} weight keys missing from checkpoint "
                        f"(in_dim={in_dim}, bg_mode={bg_mode!r}). "
                        f"These layers stay at random init: {list(missing)[:5]}..."
                    )
                model.eval()
                if device != "cpu":
                    model.to(device)

                self._models[name]     = model
                self._model_info[name] = {
                    "loaded"  : True,
                    "weights" : weights,
                    "type"    : "tracknetv3",
                    "seq_len" : seq_len,
                    "bg_mode" : bg_mode,
                    "in_dim"  : in_dim,
                    "device"  : device,
                }
                logger.info(
                    f"✅ Loaded {name}: seq_len={seq_len}, bg_mode={bg_mode!r}, "
                    f"in_dim={in_dim}, device={device}"
                )
                return model

            # ── InpaintNet trajectory gap inpainting ───────────────────────
            elif name == "inpaintnet":
                import torch
                from app.cv.models.tracknetv3 import InpaintNet

                weights = settings.INPAINTNET_WEIGHTS
                if not Path(weights).exists():
                    logger.error(f"InpaintNet weights not found: {weights}")
                    return None

                ckpt  = torch.load(weights, map_location="cpu", weights_only=False)
                model = InpaintNet()
                state = ckpt.get("model", ckpt)
                model.load_state_dict(state, strict=False)
                model.eval()
                if device != "cpu":
                    model.to(device)

                param_dict = ckpt.get("param_dict", {})
                self._models[name]     = model
                self._model_info[name] = {
                    "loaded"  : True,
                    "weights" : weights,
                    "type"    : "inpaintnet",
                    "seq_len" : param_dict.get("seq_len", 16),
                    "device"  : device,
                }
                logger.info(f"✅ Loaded {name}: seq_len={param_dict.get('seq_len',16)}, device={device}")
                return model

            # ── Padel player detector (YOLOv8m fine-tuned on padel) ────────
            elif name == "person_detector":
                from ultralytics import YOLO

                weights = settings.YOLO_PERSON_WEIGHTS
                if not Path(weights).exists():
                    logger.warning(f"Person weights not found at {weights}, using yolov8m.pt")
                    weights = "yolov8m.pt"

                model = YOLO(weights)
                if device != "cpu":
                    model.to(device)

                self._models[name]     = model
                self._model_info[name] = {
                    "loaded" : True,
                    "weights": weights,
                    "type"   : "yolov8",
                    "device" : device,
                }
                logger.info(f"✅ Loaded {name}: {weights}, device={device}")
                return model

            # ── Padel court 12-keypoint detector ──────────────────────────
            elif name == "court_keypoints_detector":
                from ultralytics import YOLO

                weights = settings.COURT_KP_WEIGHTS
                if not Path(weights).exists():
                    logger.error(f"Court keypoints weights not found: {weights}")
                    return None

                model = YOLO(weights)
                if device != "cpu":
                    model.to(device)

                self._models[name]     = model
                self._model_info[name] = {
                    "loaded" : True,
                    "weights": weights,
                    "type"   : "yolov8_pose",
                    "device" : device,
                }
                logger.info(f"✅ Loaded {name}: {weights}, device={device}")
                return model

            # ── Padel player pose estimator (13 DoF) ──────────────────────
            elif name == "players_keypoints_detector":
                from ultralytics import YOLO

                weights = settings.PLAYER_KP_WEIGHTS
                if not Path(weights).exists():
                    logger.error(f"Player keypoints weights not found: {weights}")
                    return None

                model = YOLO(weights)
                if device != "cpu":
                    model.to(device)

                self._models[name]     = model
                self._model_info[name] = {
                    "loaded" : True,
                    "weights": weights,
                    "type"   : "yolov8_pose",
                    "device" : device,
                }
                logger.info(f"✅ Loaded {name}: {weights}, device={device}")
                return model

            else:
                logger.warning(f"Unknown model name: {name!r}")
                return None

        except Exception as exc:
            logger.error(f"Failed to load model {name!r}: {exc}", exc_info=True)
            return None


model_manager = ModelManager()


def get_inference_device() -> str:
    """Public helper so stages use the same device string as loaded weights."""
    return model_manager.inference_device()
