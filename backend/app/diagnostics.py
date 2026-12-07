from collections import deque
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Optional


@dataclass
class DiagnosticEvent:
    timestamp_utc: str
    category: str
    reason_code: str
    sensor_id: Optional[str] = None
    mac: Optional[str] = None
    sequence: Optional[int] = None
    detail: Optional[dict[str, Any]] = None


class DiagnosticsBuffer:
    """Thread-safe bounded buffer for rejected and anomalous telemetry events."""

    def __init__(self, maxlen: int = 100) -> None:
        self._events: deque[DiagnosticEvent] = deque(maxlen=maxlen)

    def record(
        self,
        category: str,
        reason_code: str,
        sensor_id: Optional[str] = None,
        mac: Optional[str] = None,
        sequence: Optional[int] = None,
        detail: Optional[dict[str, Any]] = None,
    ) -> None:
        self._events.appendleft(
            DiagnosticEvent(
                timestamp_utc=datetime.now(timezone.utc).isoformat(),
                category=category,
                reason_code=reason_code,
                sensor_id=sensor_id,
                mac=mac,
                sequence=sequence,
                detail=detail,
            )
        )

    def list_events(self, limit: int = 50) -> list[dict[str, Any]]:
        clamped = max(1, min(limit, len(self._events)))
        return [asdict(ev) for ev in list(self._events)[:clamped]]

    def clear(self) -> None:
        self._events.clear()