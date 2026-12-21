from __future__ import annotations

import os
import socket
from dataclasses import dataclass, asdict
from app.hal.preflight import run_hil_preflight

@app.get("/api/system/preflight")
async def get_hil_preflight():
    return run_hil_preflight()

from typing import Any


@dataclass
class CheckResult:
    name: str
    ok: bool
    detail: str


def check_tcp_port(name: str, host: str, port: int, timeout_s: float = 1.0) -> CheckResult:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return CheckResult(name=name, ok=True, detail=f"reachable at {host}:{port}")
    except OSError as exc:
        return CheckResult(name=name, ok=False, detail=f"unreachable at {host}:{port} ({exc})")


def check_serial_port(port_path: str | None) -> CheckResult:
    if not port_path:
        return CheckResult(
            name="serial_controller",
            ok=False,
            detail="SERIAL_PORT not configured (stay in SYNTHETIC mode)",
        )
    if os.path.exists(port_path) or port_path.upper().startswith("COM"):
        return CheckResult(name="serial_controller", ok=True, detail=f"configured: {port_path}")
    return CheckResult(name="serial_controller", ok=False, detail=f"device not found: {port_path}")


def run_hil_preflight() -> dict[str, Any]:
    """
    Runs non-destructive readiness checks before switching D5 from SYNTHETIC to HARDWARE mode.
    """
    mqtt_host = os.getenv("MQTT_HOST", "localhost")
    mqtt_port = int(os.getenv("MQTT_PORT", "1883"))
    pg_host = os.getenv("POSTGRES_HOST", "localhost")
    pg_port = int(os.getenv("POSTGRES_PORT", "5432"))
    serial_port = os.getenv("SERIAL_PORT")

    checks = [
        check_tcp_port("mosquitto_mqtt", mqtt_host, mqtt_port),
        check_tcp_port("postgres_db", pg_host, pg_port),
        check_serial_port(serial_port),
    ]
    ready_for_hardware = all(c.ok for c in checks)

    return {
        "ready_for_hardware": ready_for_hardware,
        "recommended_mode": "HARDWARE" if ready_for_hardware else "SYNTHETIC",
        "checks": [asdict(c) for c in checks],
    }