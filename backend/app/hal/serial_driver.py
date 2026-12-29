from __future__ import annotations

import logging
import os
from dataclasses import dataclass, asdict
from typing import Any

logger = logging.getLogger(__name__)

# Physical hardware safety constraints for D5 Station 5
MIN_FLEX_DUTY_PCT = 25.0
MAX_DUTY_PCT = 100.0
MIN_DUTY_PCT = 0.0


@dataclass
class ActuatorCommandResult:
    channel_id: str
    requested_duty_pct: float
    applied_duty_pct: float
    mode: str
    ok: bool
    detail: str


def clamp_and_guard_duty(channel_id: str, duty_pct: float) -> float:
    """
    Clamps duty cycle to [0, 100]% and enforces the Ch 2 Flexible Fan deadband:
    unstable PWM duties strictly between (0%, 25%) are shed cleanly to 0%.
    """
    clamped = max(MIN_DUTY_PCT, min(MAX_DUTY_PCT, float(duty_pct)))
    if channel_id == "node_5_ch2_flexible" and 0.0 < clamped < MIN_FLEX_DUTY_PCT:
        return 0.0
    return round(clamped, 2)


class MosfetSerialDriver:
    """
    Hardware Abstraction Layer (HAL) for the D5 4-channel MOSFET PWM driver board.
    Defaults to SYNTHETIC (dry-run) mode whenever SERIAL_PORT is unset or pyserial
    is unavailable, ensuring safe local testing and CI execution.
    """

    def __init__(
        self,
        port: str | None = None,
        baudrate: int = 115200,
        timeout_s: float = 0.5,
        dry_run: bool | None = None,
    ) -> None:
        self.port = port if port is not None else os.getenv("SERIAL_PORT")
        self.baudrate = baudrate
        self.timeout_s = timeout_s
        self._conn: Any = None

        if dry_run is not None:
            self.dry_run = dry_run
        else:
            self.dry_run = not bool(self.port)

    @property
    def mode(self) -> str:
        return "SYNTHETIC" if self.dry_run else "HARDWARE"

    def connect(self) -> bool:
        if self.dry_run:
            return True
        try:
            import serial  # type: ignore[import-untyped]

            self._conn = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=self.timeout_s,
            )
            logger.info("Connected to MOSFET driver at %s (%d baud)", self.port, self.baudrate)
            return True
        except Exception as exc:
            logger.warning("Failed to open serial port %s; falling back to SYNTHETIC: %s", self.port, exc)
            self.dry_run = True
            self._conn = None
            return False

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None

    def apply_setpoints(self, setpoints: dict[str, float]) -> list[dict[str, Any]]:
        """
        Applies PWM duty-cycle setpoints for Ch 1, Ch 2, and Ch 3.
        Returns a structured per-channel result list suitable for audit logging.
        """
        results: list[ActuatorCommandResult] = []
        for channel_id, raw_duty in setpoints.items():
            safe_duty = clamp_and_guard_duty(channel_id, raw_duty)
            if self.dry_run or self._conn is None:
                results.append(
                    ActuatorCommandResult(
                        channel_id=channel_id,
                        requested_duty_pct=float(raw_duty),
                        applied_duty_pct=safe_duty,
                        mode="SYNTHETIC",
                        ok=True,
                        detail=f"dry-run SET_PWM {channel_id}={safe_duty:.2f}%",
                    )
                )
                continue

            frame = f"SET_PWM,{channel_id},{safe_duty:.2f}\n".encode("ascii")
            try:
                self._conn.write(frame)
                self._conn.flush()
                results.append(
                    ActuatorCommandResult(
                        channel_id=channel_id,
                        requested_duty_pct=float(raw_duty),
                        applied_duty_pct=safe_duty,
                        mode="HARDWARE",
                        ok=True,
                        detail=f"transmitted {frame.decode('ascii').strip()}",
                    )
                )
            except Exception as exc:
                results.append(
                    ActuatorCommandResult(
                        channel_id=channel_id,
                        requested_duty_pct=float(raw_duty),
                        applied_duty_pct=0.0,
                        mode="HARDWARE",
                        ok=False,
                        detail=f"serial write error: {exc}",
                    )
                )

        return [asdict(r) for r in results]