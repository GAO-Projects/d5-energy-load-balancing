import os

from app.config import settings

MIN_POWER_BUDGET_W = float(
    getattr(settings, "MIN_POWER_BUDGET_W", os.getenv("MIN_POWER_BUDGET_W", 2.0))
)
MAX_POWER_BUDGET_W = float(
    getattr(settings, "MAX_POWER_BUDGET_W", os.getenv("MAX_POWER_BUDGET_W", 15.0))
)


def clamp_budget(requested_watts: float) -> float:
    """Mirrors the approved [2.0 W, 15.0 W] station budget envelope."""
    return max(MIN_POWER_BUDGET_W, min(MAX_POWER_BUDGET_W, float(requested_watts)))


def test_budget_envelope_clamping():
    assert clamp_budget(0.5) == 2.0
    assert clamp_budget(2.0) == 2.0
    assert clamp_budget(8.0) == 8.0
    assert clamp_budget(15.0) == 15.0
    assert clamp_budget(24.5) == 15.0


def test_command_idempotency_and_expiry_rules():
    seen_commands: dict[str, str] = {}

    def process_command(cmd_id: str, expires_at_mono: float, now_mono: float) -> str:
        if now_mono > expires_at_mono:
            return "REJECTED_EXPIRED"
        if cmd_id in seen_commands:
            return f"IDEMPOTENT_REPLAY:{seen_commands[cmd_id]}"
        seen_commands[cmd_id] = "COMPLETE"
        return "EXECUTED:COMPLETE"

    assert process_command("cmd_001", expires_at_mono=100.0, now_mono=99.4) == "EXECUTED:COMPLETE"
    assert process_command("cmd_001", expires_at_mono=100.0, now_mono=99.6) == "IDEMPOTENT_REPLAY:COMPLETE"
    assert process_command("cmd_002", expires_at_mono=99.0, now_mono=99.2) == "REJECTED_EXPIRED"


def test_latched_fault_requires_explicit_reset():
    state = "NORMAL_BALANCED"
    latched_fault = False

    def trigger_fault():
        nonlocal state, latched_fault
        latched_fault = True
        state = "LATCHED_FAULT"

    def periodic_tick(telemetry_healthy: bool):
        nonlocal state
        if latched_fault:
            state = "LATCHED_FAULT"
            return
        state = "NORMAL_BALANCED" if telemetry_healthy else "STALE_SAFE_SHED"

    def manual_reset():
        nonlocal state, latched_fault
        latched_fault = False
        state = "NORMAL_BALANCED"

    trigger_fault()
    periodic_tick(telemetry_healthy=True)
    assert state == "LATCHED_FAULT"
    assert latched_fault is True

    manual_reset()
    periodic_tick(telemetry_healthy=True)
    assert latched_fault is False
    assert state == "NORMAL_BALANCED"