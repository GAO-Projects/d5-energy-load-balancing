from collections import deque
import numpy as np
from sklearn.linear_model import Ridge
from app.config import settings
from app.schemas import SensorEventContract


class PowerForecaster:
    def __init__(self, max_events: int = 150) -> None:
        self._events: deque[SensorEventContract] = deque(maxlen=max_events)
        self._latest_by_sensor: dict[str, float] = {}
        self._history_1hz: deque[float] = deque(maxlen=60)
        self._model_5s = Ridge(alpha=1.0)
        self._model_10s = Ridge(alpha=1.0)

    def push_sample(self, evt: SensorEventContract) -> None:
        if any("FAULT" in f or "DUPLICATE" in f for f in evt.quality_flags):
            return
        self._events.append(evt)
        self._latest_by_sensor[evt.sensor_id] = evt.values["power_w"]
        if len(self._events) % 3 == 0:
            self._history_1hz.append(self.current_total_watts())

    def current_total_watts(self) -> float:
        return sum(self._latest_by_sensor.values())

    def recent_events(self, limit: int = 15) -> list[SensorEventContract]:
        return list(self._events)[-limit:]

    def predict(self, is_fresh: bool) -> tuple[float, float, float, str]:
        if not is_fresh:
            cur = self.current_total_watts()
            return cur, cur, settings.SAFETY_MARGIN_WATTS, "STALE_INPUT"

        vals = list(self._history_1hz)
        if len(vals) < 12:
            cur = self.current_total_watts()
            return cur, cur, settings.SAFETY_MARGIN_WATTS, "INSUFFICIENT_HISTORY"

        X = np.array([[vals[i - 2], vals[i - 1], vals[i]] for i in range(2, len(vals) - 2)])
        y5 = np.array([vals[i + 1] for i in range(2, len(vals) - 2)])
        y10 = np.array([vals[i + 2] for i in range(2, len(vals) - 2)])

        self._model_5s.fit(X, y5)
        self._model_10s.fit(X, y10)

        x_now = np.array([[vals[-3], vals[-2], vals[-1]]])
        pred_5s = float(self._model_5s.predict(x_now)[0])
        pred_10s = float(self._model_10s.predict(x_now)[0])

        residuals = np.abs(y5 - self._model_5s.predict(X))
        margin = max(settings.SAFETY_MARGIN_WATTS, float(np.percentile(residuals, 95)))
        return pred_5s, pred_10s, margin, "VALID"