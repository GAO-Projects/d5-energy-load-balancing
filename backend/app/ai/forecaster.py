from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import Iterable


@dataclass
class ForecastResult:
    predicted_total_w: float
    predicted_ch1_w: float
    predicted_ch2_w: float
    predicted_ch3_w: float
    horizon_s: float
    margin_w: float
    model_version: str


class EnergyForecaster:
    """Short-horizon exponentially weighted + linear-trend power forecaster."""

    def __init__(
        self,
        alpha: float = 0.35,
        trend_alpha: float = 0.20,
        horizon_s: float = 5.0,
        base_margin_w: float = 0.75,
        history_size: int = 120,
        model_version: str = "ewma_trend_v1",
    ) -> None:
        self.alpha = min(0.95, max(0.05, alpha))
        self.trend_alpha = min(0.95, max(0.05, trend_alpha))
        self.horizon_s = horizon_s
        self.base_margin_w = base_margin_w
        self.model_version = model_version

        self._history: deque[tuple[float, float, float, float]] = deque(maxlen=history_size)
        self._level_total: float | None = None
        self._trend_total: float = 0.0
        self._ch1_ewma: float | None = None
        self._ch2_ewma: float | None = None
        self._ch3_ewma: float | None = None

    def update(
        self,
        timestamp_mono: float,
        ch1_w: float,
        ch2_w: float,
        ch3_w: float,
    ) -> None:
        c1 = max(0.0, float(ch1_w))
        c2 = max(0.0, float(ch2_w))
        c3 = max(0.0, float(ch3_w))
        total = c1 + c2 + c3

        if self._level_total is None:
            self._level_total = total
            self._ch1_ewma = c1
            self._ch2_ewma = c2
            self._ch3_ewma = c3
            self._history.append((timestamp_mono, c1, c2, c3))
            return

        prev_ts, _, _, _ = self._history[-1]
        dt = max(0.05, timestamp_mono - prev_ts)

        prev_level = self._level_total
        next_level = self.alpha * total + (1.0 - self.alpha) * prev_level
        instant_slope = (next_level - prev_level) / dt
        self._trend_total = self.trend_alpha * instant_slope + (1.0 - self.trend_alpha) * self._trend_total
        self._level_total = next_level

        self._ch1_ewma = self.alpha * c1 + (1.0 - self.alpha) * (self._ch1_ewma if self._ch1_ewma is not None else c1)
        self._ch2_ewma = self.alpha * c2 + (1.0 - self.alpha) * (self._ch2_ewma if self._ch2_ewma is not None else c2)
        self._ch3_ewma = self.alpha * c3 + (1.0 - self.alpha) * (self._ch3_ewma if self._ch3_ewma is not None else c3)

        self._history.append((timestamp_mono, c1, c2, c3))

    def predict(self, calibration_bias_w: float = 0.0, extra_margin_w: float = 0.0) -> ForecastResult:
        if not self._history or self._level_total is None:
            margin = round(self.base_margin_w + max(0.0, extra_margin_w), 3)
            return ForecastResult(
                predicted_total_w=0.0,
                predicted_ch1_w=0.0,
                predicted_ch2_w=0.0,
                predicted_ch3_w=0.0,
                horizon_s=self.horizon_s,
                margin_w=margin,
                model_version=self.model_version,
            )

        # Dampen slope over horizon so brief spikes do not cause runaway extrapolation
        damped_horizon = min(self.horizon_s, 3.0)
        raw_total = self._level_total + self._trend_total * damped_horizon + calibration_bias_w
        pred_total = round(max(0.0, raw_total), 3)

        c1 = max(0.0, self._ch1_ewma or 0.0)
        c2 = max(0.0, self._ch2_ewma or 0.0)
        c3 = max(0.0, self._ch3_ewma or 0.0)
        raw_sum = c1 + c2 + c3

        if raw_sum > 1e-6:
            scale = pred_total / raw_sum
            pred_c1 = round(c1 * scale, 3)
            pred_c2 = round(c2 * scale, 3)
            pred_c3 = round(max(0.0, pred_total - pred_c1 - pred_c2), 3)
        else:
            pred_c1 = 0.0
            pred_c2 = 0.0
            pred_c3 = 0.0

        volatility_pad = abs(self._trend_total) * 0.25
        margin = round(self.base_margin_w + max(0.0, extra_margin_w) + volatility_pad, 3)

        return ForecastResult(
            predicted_total_w=pred_total,
            predicted_ch1_w=pred_c1,
            predicted_ch2_w=pred_c2,
            predicted_ch3_w=pred_c3,
            horizon_s=self.horizon_s,
            margin_w=margin,
            model_version=self.model_version,
        )

    def recent_samples(self) -> Iterable[tuple[float, float, float, float]]:
        return list(self._history)