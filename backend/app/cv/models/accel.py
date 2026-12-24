"""Runs the two heavy networks on the fastest processor this computer has.

Candidates: the graphics card through DirectML (any brand, Windows), an Intel
graphics chip through OpenVINO, and the processor. Each is timed once on a real
picture and must give the same answer as the reference, so a broken driver can
make things slower but never wrong. The choice is remembered in the model cache.
"""
from __future__ import annotations

import json
import os
import platform
import threading
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from loguru import logger

VERSION = 1
_LOCK = threading.Lock()


# ── engines: callable(np.float32 NCHW) -> np.ndarray ─────────────────────────
class _Ort:
    def __init__(self, path: str, preference: str) -> None:
        import onnxruntime as ort
        if "DmlExecutionProvider" not in ort.get_available_providers():
            raise RuntimeError("DirectML is not available")
        o = ort.SessionOptions()
        o.enable_mem_pattern = False              # both required by DirectML
        o.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        o.log_severity_level = 3
        self.s = ort.InferenceSession(path, o, providers=[
            ("DmlExecutionProvider", {"performance_preference": preference, "device_filter": "gpu"}),
            "CPUExecutionProvider"])
        if self.s.get_providers()[0] != "DmlExecutionProvider":
            raise RuntimeError("DirectML refused the model")
        self.name = self.s.get_inputs()[0].name

    def __call__(self, x: np.ndarray) -> np.ndarray:
        return self.s.run(None, {self.name: x})[0]


class _Ov:
    def __init__(self, path: str, device: str, cache: Path) -> None:
        import openvino as ov
        core = ov.Core()
        if device not in core.available_devices:
            raise RuntimeError(f"OpenVINO sees no {device}")
        cfg: dict[str, Any] = {"PERFORMANCE_HINT": "LATENCY", "CACHE_DIR": str(cache)}
        self.path, self.device, self.core, self.cfg = path, device, core, cfg
        self.nets: dict[tuple, Any] = {}

    def __call__(self, x: np.ndarray) -> np.ndarray:
        net = self.nets.get(x.shape)
        if net is None:                           # one compiled network per picture size
            model = self.core.read_model(self.path)
            model.reshape(list(x.shape))
            if len(self.nets) > 3:
                self.nets.clear()
            net = self.nets[x.shape] = self.core.compile_model(model, self.device, self.cfg)
        return net([x])[0].copy()


def _candidates(cache: Path) -> dict[str, Any]:
    c: dict[str, Any] = {}
    if platform.system() == "Windows":
        c["graphics card (DirectML)"] = lambda p: _Ort(p, "high_performance")
    c["Intel graphics (OpenVINO)"] = lambda p: _Ov(p, "GPU", cache)
    c["processor (OpenVINO)"] = lambda p: _Ov(p, "CPU", cache)
    return c


REFERENCE = "processor (OpenVINO)"


def _time(net: Any, x: np.ndarray) -> tuple[float, np.ndarray]:
    y = net(x)
    net(x)
    ts = []
    for _ in range(4):
        t = time.perf_counter()
        y = net(x)
        ts.append(time.perf_counter() - t)
    return float(np.median(ts)), y


def pick(kind: str, path: Path, x: np.ndarray, same: Any, cache: Path) -> Any:
    """Fastest engine whose answer to ``x`` agrees with the reference."""
    memo = cache / "accelerator.json"
    key = f"{kind}:{VERSION}:{platform.node()}:{path.stat().st_size}"
    with _LOCK:
        try:
            known = json.loads(memo.read_text())
        except (OSError, ValueError):
            known = {}

        def remember(k: str, v: Any) -> None:
            known[k] = v
            memo.write_text(json.dumps(known, indent=1))

        cands = _candidates(cache)
        choice = known.get(key)
        # a driver crash ends the whole program; the note left behind says who did it
        crashed = known.get("trying")
        if crashed:
            known.setdefault("skip", []).append(crashed)
            remember("trying", None)
            choice = None
        if choice in cands and choice not in known.get("skip", []):
            try:
                remember("trying", choice if choice != REFERENCE else None)
                net = cands[choice](str(path))
                net(x)
                remember("trying", None)
                logger.info(f"AI speed: {kind} network runs on the {choice}")
                return net
            except Exception as exc:  # noqa: BLE001
                remember("trying", None)
                logger.warning(f"AI speed: {choice} stopped working for {kind} ({exc}); choosing again")

        ref_net = cands[REFERENCE](str(path))
        best_t, ref = _time(ref_net, x)
        best, name = ref_net, REFERENCE
        report = [f"{REFERENCE} {1000 * best_t:.0f} ms"]
        for cand, make in cands.items():
            if cand == REFERENCE or cand in known.get("skip", []):
                continue
            try:
                remember("trying", cand)
                net = make(str(path))
                dt, y = _time(net, x)
                ok = same(ref, y)
                report.append(f"{cand} {1000 * dt:.0f} ms" + ("" if ok else " (wrong results, not used)"))
                if ok and dt < 0.85 * best_t:
                    best, best_t, name = net, dt, cand
            except Exception as exc:  # noqa: BLE001
                report.append(f"{cand}: {str(exc).splitlines()[0][:120]}")
            finally:
                remember("trying", None)
        remember(key, name)
        logger.info(f"AI speed: {kind} network: {'; '.join(report)} → {name}")
        return best


# ── the ball network, a drop-in for the PyTorch module ───────────────────────
class BallNet:
    def __init__(self, folder: Path, cache: Path) -> None:
        x = np.load(folder / "selftest.npz")["ball"][None].astype(np.float32) / 255

        def same(a: np.ndarray, b: np.ndarray) -> bool:
            return a.shape == b.shape and bool(np.isfinite(b).all()) and float(np.abs(a - b).max()) < 0.08
        self.net = pick("ball", folder / "ball.onnx", x, same, cache)

    def __call__(self, x: Any) -> Any:
        import torch
        return torch.from_numpy(np.ascontiguousarray(self.net(x.numpy())))


# ── the player network, with the part of the YOLO interface we use ───────────
class _Boxes:
    def __init__(self, xyxy: np.ndarray, conf: np.ndarray) -> None:
        import torch
        self.xyxy, self.conf = torch.from_numpy(xyxy), torch.from_numpy(conf)


class _Result:
    def __init__(self, boxes: _Boxes) -> None:
        self.boxes = boxes


class PersonNet:
    BATCH = 4                 # always the same size, so nothing is recompiled

    def __init__(self, folder: Path, cache: Path) -> None:
        img = np.load(folder / "selftest.npz")["person"]
        x = self._blob([img] * self.BATCH)[0]

        def same(a: np.ndarray, b: np.ndarray) -> bool:
            if a.shape != b.shape or not np.isfinite(b).all():
                return False
            p, q = self._decode(a[0], 0.3, 0.6), self._decode(b[0], 0.3, 0.6)
            return len(p[0]) == len(q[0]) > 0 and float(np.abs(np.sort(p[0], 0) - np.sort(q[0], 0)).max()) < 4
        self.net = pick("player", folder / "person.onnx", x, same, cache)

    @staticmethod
    def _blob(imgs: list[np.ndarray]) -> tuple[np.ndarray, float, int, int]:
        h, w = imgs[0].shape[:2]
        r = min(640 / w, 640 / h)
        nw, nh = round(w * r), round(h * r)
        W, H = next(s for s in range(128, 641, 128) if s >= nw), next(s for s in range(128, 641, 128) if s >= nh)
        px, py = (W - nw) // 2, (H - nh) // 2
        x = np.full((len(imgs), H, W, 3), 114, np.uint8)
        for i, im in enumerate(imgs):
            x[i, py:py + nh, px:px + nw] = cv2.resize(im, (nw, nh), interpolation=cv2.INTER_LINEAR)
        x = np.ascontiguousarray(x[..., ::-1].transpose(0, 3, 1, 2)).astype(np.float32) / 255
        return x, r, px, py

    @staticmethod
    def _decode(y: np.ndarray, conf: float, iou: float) -> tuple[np.ndarray, np.ndarray]:
        cls = y[4:]
        score = cls[0]                             # class 0 = person
        k = (score > conf) & (score >= cls.max(0))
        cx, cy, w, h = y[:4, k]
        s = score[k]
        if not len(s):
            return np.zeros((0, 4), np.float32), np.zeros(0, np.float32)
        keep = np.asarray(cv2.dnn.NMSBoxes(np.stack([cx - w / 2, cy - h / 2, w, h], 1).tolist(),
                                           s.tolist(), conf, iou)).reshape(-1)
        box = np.stack([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], 1)[keep]
        return box.astype(np.float32), s[keep].astype(np.float32)

    def predict(self, imgs: list[np.ndarray], conf: float = 0.3, iou: float = 0.6, **_: Any) -> list[_Result]:
        out = []
        for i in range(0, len(imgs), self.BATCH):
            part = imgs[i:i + self.BATCH]
            x, r, px, py = self._blob(part + [part[-1]] * (self.BATCH - len(part)))
            h, w = part[0].shape[:2]
            for y in self.net(x)[:len(part)]:
                box, s = self._decode(y, conf, iou)
                box = (box - [px, py, px, py]) / r
                box[:, 0::2] = box[:, 0::2].clip(0, w)
                box[:, 1::2] = box[:, 1::2].clip(0, h)
                out.append(_Result(_Boxes(box.astype(np.float32), s)))
        return out


# ── process settings ─────────────────────────────────────────────────────────
def full_speed() -> None:
    """Windows treats a program without a window as background work and moves it
    to the slow, power-saving cores. A live match cannot wait: ask it not to."""
    try:
        import torch
        torch.set_num_threads(min(4, os.cpu_count() or 4))     # only small jobs are left for it
    except Exception:  # noqa: BLE001
        pass
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class Throttle(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetCurrentProcess.restype = wintypes.HANDLE
        k.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        me = k.GetCurrentProcess()
        prio = k.SetPriorityClass(me, 0x8000)                  # ABOVE_NORMAL
        st = Throttle(1, 0x1 | 0x4, 0)                         # execution speed + timer resolution: never throttle
        eco = k.SetProcessInformation(me, 4, ctypes.byref(st), ctypes.sizeof(st))
        logger.info(f"AI speed: full-speed mode {'on' if prio and eco else f'only partly on ({ctypes.get_last_error()})'}")
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"AI speed: could not switch off power saving ({exc})")
