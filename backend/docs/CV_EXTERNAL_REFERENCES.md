# External CV references (TrackNet, padel_analytics)

PadelEngine ships **padel-specific** weights under `app/cv/models/weights/` (see `app/core/config.py`). Third-party repos are useful for **methodology and UX**, not as drop-in weight files.

## [yastrebksv/TrackNet](https://github.com/yastrebksv/TrackNet) (tennis)

- Unofficial PyTorch **tennis** broadcast dataset; heatmap supervision and multi-frame stacks are conceptually aligned with our `TrackNet` + `InpaintNet` stack (`app/cv/models/tracknetv3.py`).
- **Do not** load their pretrained weights as PadelEngine checkpoints: sport, resolution, and label format differ; our `TrackNet_best.pt` is trained for padel.

## [Joao-M-Silva/padel_analytics](https://github.com/Joao-M-Silva/padel_analytics) (padel)

- Strong reference for **fixed camera**, **manual 12 court keypoints**, homography, and YOLO/pose pipelines — similar to our `CourtCalibration` + `CourtDetectionStage` flow.
- Their weights are distributed separately (e.g. Google Drive) with their own `config.py`; integrating them requires matching **model classes and checkpoint format**, not copying files blindly.

## Dev checklist

- Redis must be running for SSE (`/stream-json?match_id=`) when using the local CV runner.
- Set `USE_GPU=true` / `USE_MPS=true` in `.env` consistently with `get_inference_device()` in `app/cv/models/model_manager.py`.
