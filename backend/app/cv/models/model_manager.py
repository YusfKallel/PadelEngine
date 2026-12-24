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

import threading
from pathlib import Path
from typing import Any

from loguru import logger


class ModelManager:

    def __init__(self) -> None:
        self._models    : dict[str, Any]  = {}
        self._model_info: dict[str, dict] = {}
        self._lock = threading.RLock()       # start-up warm-up and first match overlap

    # ── public API ────────────────────────────────────────────────────────────

    def get_model(self, name: str) -> Any | None:
        if name in self._models:
            return self._models[name]
        with self._lock:
            return self._models.get(name) or self._load_model(name)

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

    async def reload_model(self, name: str, weights_url: str | None = None) -> None:
        """Forget a loaded model so that the next use reads the weights again."""
        if weights_url:
            raise ValueError("Loading weights from a URL is not supported; replace the file in the weights folder.")
        self._models.pop(name, None)
        self._model_info.pop(name, None)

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
            # USE_GPU=true with a CPU-only PyTorch build used to fail every model load
            try:
                import torch
                if torch.cuda.is_available():
                    return f"cuda:{s.CUDA_DEVICE_ID}"
                logger.warning("USE_GPU=true but PyTorch sees no CUDA device; using the CPU")
            except Exception:  # noqa: BLE001
                pass
        # Auto-probe: use whatever accelerator PyTorch can actually see.
        try:
            import torch
            if torch.cuda.is_available():
                return f"cuda:{s.CUDA_DEVICE_ID}"
            if torch.backends.mps.is_available() and torch.backends.mps.is_built():
                logger.info("LiveCV: auto-selected MPS (Apple Silicon GPU) — set USE_MPS=false in .env to override")
                return "mps"
        except Exception:  # noqa: BLE001
            pass
        return "cpu"

    def inference_device(self) -> str:
        """Torch device for inference tensors — must match `_load_model` placement."""
        return self._device()

    # ── CPU acceleration (OpenVINO) ───────────────────────────────────────────

    def _cache_dir(self) -> Path:
        """Writable folder for converted models (the weights folder of an
        installed app may be read-only)."""
        from app.core.config import get_settings
        d = Path(get_settings().LOCAL_STORAGE_DIR).resolve().parent / "model_cache"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def _has_openvino() -> bool:
        import importlib.util
        return importlib.util.find_spec("openvino") is not None

    def _yolo(self, weights: str, device: str) -> Any:
        """YOLO model; on CPU converted once to OpenVINO, several times faster
        for the same detections. Falls back to PyTorch on any problem."""
        from ultralytics import YOLO
        if device == "cpu" and self._has_openvino():
            import shutil
            src = Path(weights)
            tag = f"{src.parent.name}_{src.stem}_{src.stat().st_size}"
            pt = self._cache_dir() / f"{tag}.pt"
            ov = self._cache_dir() / f"{tag}_openvino_model"
            try:
                if not (ov / f"{tag}.xml").exists():
                    logger.info(f"Converting {src.name} for fast CPU inference (first run only)…")
                    shutil.copyfile(src, pt)
                    YOLO(str(pt)).export(format="openvino", dynamic=True, imgsz=640, verbose=False)
                    pt.unlink(missing_ok=True)
                return YOLO(str(ov), task="detect")
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"OpenVINO conversion of {src.name} failed ({exc}); using PyTorch")
                shutil.rmtree(ov, ignore_errors=True)
        model = YOLO(weights)
        if device != "cpu":
            model.to(device)
        return model

    def _fast(self, name: str, device: str) -> Any | None:
        """The converted network on the fastest processor of this computer;
        None = use the original weights."""
        folder = Path(__file__).resolve().parents[4] / "weights" / "fast"
        for d in (Path(self._weights_dir()) / "fast", folder):
            if (d / "selftest.npz").exists():
                folder = d
                break
        else:
            return None
        if device != "cpu" or not self._has_openvino():
            return None
        try:
            from app.cv.models.accel import BallNet, PersonNet
            return (BallNet if name == "tracknet_ball_detector" else PersonNet)(folder, self._cache_dir())
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"AI speed: fast {name} not available ({exc}); using the original network")
            return None

    @staticmethod
    def _weights_dir() -> str:
        import os
        from app.core.config import get_settings
        return os.getenv("CV_MODEL_DIR") or str(Path(get_settings().YOLO_PERSON_WEIGHTS).parent.parent)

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

                fast = self._fast(name, device)
                if fast is not None:
                    self._models[name] = fast
                    self._model_info[name] = {"loaded": True, "weights": weights, "type": "tracknetv3-fast",
                                              "seq_len": 8, "bg_mode": "concat", "in_dim": 27, "device": device}
                    return fast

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
                elif self._has_openvino():
                    try:
                        model = OpenVinoTrackNet(model, in_dim, str(self._cache_dir()))
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"OpenVINO unavailable for TrackNet ({exc}); using PyTorch")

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
                weights = settings.YOLO_PERSON_WEIGHTS
                if not Path(weights).exists():
                    logger.warning(f"Person weights not found at {weights}, using yolov8m.pt")
                    weights = "yolov8m.pt"

                model = self._fast(name, device) or self._yolo(weights, device)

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


class OpenVinoTrackNet:
    """Drop-in for the PyTorch TrackNet module on CPU: tensor in, tensor out."""

    def __init__(self, module: Any, in_dim: int, cache_dir: str) -> None:
        import openvino as ov
        import torch
        example = torch.zeros(1, in_dim, 288, 512)
        try:
            ov_model = ov.convert_model(torch.export.export(module, (example,)))
        except Exception:  # noqa: BLE001 - older PyTorch / OpenVINO pairs
            ov_model = ov.convert_model(module, example_input=example, input=[1, in_dim, 288, 512])
        self._net = ov.Core().compile_model(
            ov_model, "CPU", {"PERFORMANCE_HINT": "LATENCY", "CACHE_DIR": cache_dir})

    def __call__(self, x: Any) -> Any:
        import torch
        return torch.from_numpy(self._net([x.numpy()])[0].copy())


model_manager = ModelManager()


def get_inference_device() -> str:
    """Public helper so stages use the same device string as loaded weights."""
    return model_manager.inference_device()
