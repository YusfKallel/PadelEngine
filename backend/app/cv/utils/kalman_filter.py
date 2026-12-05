"""
kalman_filter.py -- 2-D Kalman filter for ball trajectory smoothing.

State vector : [x, y, vx, vy]
Measurement  : [x, y]

Design notes
------------
* Constant-velocity model.  Process noise Q is kept small so the filter
  trusts the dynamics model between detections, but measurement noise R is
  moderate so a single noisy detection does not thrash the estimate.
* NEW-4 fix: the first call to update() seeds the state directly from the
  measurement and does NOT call kf.predict() first.  Every subsequent call
  runs the standard predict-then-update cycle.  This prevents the double-
  predict artefact at the occluded->visible boundary that caused speed spikes.
* The predict() method (called for occluded frames) runs exactly one
  kf.predict().  Because update() already called kf.predict() at the end of
  the last visible frame the state is always one step ahead -- correct.
"""
from __future__ import annotations

import numpy as np
from filterpy.kalman import KalmanFilter


class BallKalmanFilter:

    def __init__(self) -> None:
        self.kf = KalmanFilter(dim_x=4, dim_z=2)

        # State transition: constant-velocity model
        self.kf.F = np.array([
            [1, 0, 1, 0],
            [0, 1, 0, 1],
            [0, 0, 1, 0],
            [0, 0, 0, 1],
        ], dtype=float)

        # Observe position only
        self.kf.H = np.array([
            [1, 0, 0, 0],
            [0, 1, 0, 0],
        ], dtype=float)

        self.kf.R = np.eye(2) * 10.0   # measurement noise
        self.kf.Q = np.eye(4) * 0.1    # process noise
        self.kf.P = np.eye(4) * 1000.0 # initial uncertainty
        self.kf.x = np.zeros((4, 1))

        self._initialized = False       # True after first measurement

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def update(self, measurement: np.ndarray) -> None:
        """
        Fuse a new [x, y] measurement.

        First call: seed state from measurement, skip predict (no prior state).
        Subsequent calls: predict then update (standard Kalman cycle).
        This avoids the double-predict artefact (NEW-4).
        """
        meas = measurement.reshape(2, 1)

        if not self._initialized:
            # Seed position; leave velocity at zero
            self.kf.x[0, 0] = float(meas[0, 0])
            self.kf.x[1, 0] = float(meas[1, 0])
            self._initialized = True
            # Skip predict on init -- no prior dynamics
            self.kf.update(meas)
            return

        # Standard cycle for all subsequent visible frames
        self.kf.predict()
        self.kf.update(meas)

    def predict(self) -> np.ndarray:
        """
        Advance the state by one frame without a measurement (occluded).
        Returns predicted [x, y] position.
        Only call this when there is NO measurement for this frame.
        """
        self.kf.predict()
        return self.kf.x[:2].flatten()

    def get_speed(self, fps: float, pixels_per_metre: float = 30.0) -> float:
        """
        Instantaneous speed in km/h derived from the velocity state.

        pixels_per_metre should be derived from the homography when available
        (court_width_px / 10.0).  Defaults to a conservative 30 px/m.
        """
        vx = float(self.kf.x[2])
        vy = float(self.kf.x[3])
        speed_px_per_frame = (vx ** 2 + vy ** 2) ** 0.5
        speed_ms = speed_px_per_frame * fps / pixels_per_metre
        return round(speed_ms * 3.6, 2)
