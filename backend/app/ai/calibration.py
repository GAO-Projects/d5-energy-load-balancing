from collections import deque
from dataclasses import dataclass
from typing import Optional


@dataclass
class PendingPrediction:
    target_time_mono: float
    predicted_w: float
    margin_w: float


class ResidualCalibrationTracker:
    """Tracks realized forecast error and upper-margin breach rate over a rolling window."""

    def __init__(self, maxlen: int = 120) -> None:
        self._pending: deque[PendingPrediction] = deque(maxlen=256)
        self._abs_errors: deque[float] = deque(maxlen=maxlen)
        self._breaches: deque[bool] = deque(maxlen=maxlen)

    def record_prediction(self, now_mono: float, horizon_s: float, predicted_w: float, margin_w: float) -> None:
        self._pending.append(
            PendingPrediction(
                target_time_mono=now_mono + horizon_s,
                predicted_w=predicted_w,
                margin_w=margin_w,
            )
        )

    def observe_actual(self, now_mono: float, measured_w: float, tolerance_s: float = 0.35) -> None:
        """Evaluates any predictions whose target timestamp has arrived."""
        remaining: deque[PendingPrediction] = deque(maxlen=256)
        for item in self._pending:
            if now_mono >= item.target_time_mono - tolerance_s:
                abs_err = abs(measured_w - item.predicted_w)
                self._abs_errors.append(abs_err)
                # Breach occurs when actual load exceeds predicted + upper residual margin
                self._breaches.append((measured_w - item.predicted_w) > item.margin_w)
            else:
                remaining.append(item)
        self._pending = remaining

    def summary(self) -> dict:
        sample_count = len(self._abs_errors)
        if sample_count == 0:
            return {
                "samples": 0,
                "mae_w": None,
                "margin_breach_rate": None,
                "calibration_status": "CALIBRATING",
            }

        mae_w = sum(self._abs_errors) / sample_count
        breach_rate = sum(1 for b in self._breaches if b) / sample_count

        if breach_rate > 0.15:
            status = "DRIFT_DETECTED"
        elif breach_rate > 0.05:
            status = "MARGIN_TIGHT"
        else:
            status = "CALIBRATED"

        return {
            "samples": sample_count,
            "mae_w": round(mae_w, 4),
            "margin_breach_rate": round(breach_rate, 4),
            "calibration_status": status,
        }