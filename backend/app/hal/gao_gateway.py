import json
import time
import uuid
from datetime import datetime, timezone
from typing import Optional
from app.config import settings
from app.schemas import SensorEventContract


class SequenceTracker:
    """Tracks per-sensor sequence counters to flag loss, duplication, and reordering."""

    def __init__(self) -> None:
        self._last_seq: dict[str, int] = {}
        self._seen_window: dict[str, set[int]] = {}
        self._last_rx_mono: dict[str, float] = {}

    def evaluate(self, sensor_id: str, seq: int, rx_mono: float) -> list[str]:
        flags: list[str] = []
        seen = self._seen_window.setdefault(sensor_id, set())

        if seq in seen:
            flags.append("DUPLICATE_SEQ")
        elif sensor_id in self._last_seq:
            expected = (self._last_seq[sensor_id] + 1) & 0xFFFF
            if seq < self._last_seq[sensor_id] and (self._last_seq[sensor_id] - seq) < 32768:
                flags.append("OUT_OF_ORDER_SEQ")
            elif seq != expected:
                gap = (seq - expected) & 0xFFFF
                flags.append(f"SEQ_LOSS_{gap}")

        seen.add(seq)
        if len(seen) > 256:
            oldest = sorted(seen)[0]
            seen.discard(oldest)

        if sensor_id not in self._last_seq or "OUT_OF_ORDER_SEQ" not in flags:
            self._last_seq[sensor_id] = seq

        self._last_rx_mono[sensor_id] = rx_mono
        return flags if flags else ["OK"]

    def staleness_seconds(self, sensor_id: str, now_mono: float) -> float:
        if sensor_id not in self._last_rx_mono:
            return 999.0
        return max(0.0, now_mono - self._last_rx_mono[sensor_id])

    def all_fresh(self, expected_sensors: list[str], max_age_sec: float) -> tuple[bool, dict[str, float]]:
        now_mono = time.monotonic()
        ages = {sid: round(self.staleness_seconds(sid, now_mono), 3) for sid in expected_sensors}
        fresh = all(age <= max_age_sec for age in ages.values())
        return fresh, ages


class GatewayIngestionGuard:
    """Enforces MAC allowlist, unit normalization, sequence checks, and UTC+monotonic stamps."""

    def __init__(self, session_id: str) -> None:
        self.session_id = session_id
        self.allowlist = settings.mac_to_sensor_map()
        self.seq_tracker = SequenceTracker()
        self.rejected_count = 0

    def ingest_raw_packet(self, raw_payload: str | dict) -> Optional[SensorEventContract]:
        rx_utc = datetime.now(timezone.utc)
        rx_mono = time.monotonic()

        data = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
        mac = str(data.get("mac", "")).upper().strip()

        # 1. Access boundary: allowlist enrolled sensors only
        if mac not in self.allowlist:
            self.rejected_count += 1
            return None

        sensor_id = self.allowlist[mac]

        # 2. Unit normalization check: reject inconsistent units rather than silently converting
        raw_unit = str(data.get("unit", "")).strip()
        if raw_unit != "W":
            self.rejected_count += 1
            return None

        seq = int(data.get("seq", -1))
        if seq < 0:
            self.rejected_count += 1
            return None

        # 3. Parse optional device UTC clock; record limitation when ESP32 lacks RTC sync
        dev_time_raw = data.get("device_time")
        if dev_time_raw:
            device_time = datetime.fromisoformat(str(dev_time_raw).replace("Z", "+00:00"))
            offset_ms = round((rx_utc - device_time).total_seconds() * 1000.0, 2)
            clock_note = f"DEVICE_UTC_SYNCED (offset={offset_ms}ms)"
        else:
            device_time = None
            clock_note = "GATEWAY_RX_TIME_USED: ESP32-S3 BLE node has no battery RTC; latency bounded by <35ms BLE+MQTT jitter"

        quality_flags = self.seq_tracker.evaluate(sensor_id, seq, rx_mono)
        watts = float(data["power_w"])
        if watts < 0.0 or watts > 50.0:
            quality_flags = [f for f in quality_flags if f != "OK"] + ["OUT_OF_RANGE_FAULT"]

        return SensorEventContract(
            event_id=f"evt_{uuid.uuid4().hex[:10]}",
            schema_version=settings.SCHEMA_VERSION,
            demo_id=settings.DEMO_ID,
            asset_id=settings.ASSET_ID,
            sensor_id=sensor_id,
            session_id=self.session_id,
            sequence=seq,
            device_time=device_time,
            received_time=rx_utc,
            monotonic_rx=rx_mono,
            clock_offset_note=clock_note,
            units="W",
            values={"power_w": round(watts, 4)},
            sample_rate=settings.SAMPLE_RATE_HZ,
            quality_flags=quality_flags,
        )