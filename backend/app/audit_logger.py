from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from app.database import AsyncSessionLocal
from app.models import (
    CommandRecord,
    DecisionRecord,
    FeedbackRecord,
    ModelInference,
    SensorEvent,
)


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def persist_control_cycle(
    *,
    session_id: str,
    asset_id: str,
    model_version: str,
    policy_version: str,
    schema_version: str,
    measured_total_w: float,
    channel_watts: dict[str, float],
    forecast: dict[str, Any],
    current_state: str,
    reason_code: str,
    budget_watts: float,
    allocated_watts: float,
    shed_watts: float,
    setpoints: dict[str, float],
    sequence: int = 0,
    fault_code: str | None = None,
) -> dict[str, str]:
    """
    Persists one traceable 5-stage control cycle to PostgreSQL:
    SensorEvent -> ModelInference -> DecisionRecord -> CommandRecord -> FeedbackRecord.
    Returns generated stage IDs even if the database is temporarily unavailable.
    """
    now = _utc_now_naive()
    event_id = f"evt_{uuid.uuid4().hex[:10]}"
    inference_id = f"inf_{uuid.uuid4().hex[:10]}"
    decision_id = f"dec_{uuid.uuid4().hex[:10]}"
    command_id = f"cmd_{uuid.uuid4().hex[:10]}"
    feedback_id = f"fbk_{uuid.uuid4().hex[:10]}"

    try:
        async with AsyncSessionLocal() as session:
            sensor_row = SensorEvent(
                event_id=event_id,
                schema_version=schema_version,
                demo_id="D5",
                asset_id=asset_id,
                sensor_id="station_5_aggregate",
                session_id=session_id,
                sequence=sequence & 0xFFFF,
                device_time=now,
                received_time=now,
                value_watts=round(measured_total_w, 3),
                units="W",
                sample_rate=5.0,
                quality_flags={"channels": channel_watts},
            )
            inference_row = ModelInference(
                inference_id=inference_id,
                source_event_ids=[event_id],
                model_version=model_version,
                feature_version="v1",
                predicted_5s_w=float(forecast.get("predicted_total_w", 0.0)),
                error_margin_w=float(forecast.get("margin_w", 0.75)),
                score_type="UPPER_RESIDUAL_MARGIN_W",
                validity="VALID",
                inference_time=now,
            )
            decision_row = DecisionRecord(
                decision_id=decision_id,
                inference_id=inference_id,
                policy_version=policy_version,
                current_state=current_state,
                reason_code=reason_code,
                limits_used={
                    "budget_watts": budget_watts,
                    "allocated_watts": allocated_watts,
                    "shed_watts": shed_watts,
                },
                decision_time=now,
            )
            command_row = CommandRecord(
                command_id=command_id,
                decision_id=decision_id,
                target_controller="station_5_mosfet_pwm",
                action="SET_PWM",
                setpoint=setpoints,
                expected_start_state=current_state,
                expiry_time=now,
            )
            feedback_row = FeedbackRecord(
                feedback_id=feedback_id,
                command_id=command_id,
                status="COMPLETE" if not fault_code else "REJECTED",
                measured_watts=round(measured_total_w, 3),
                observed_state=current_state,
                completion_time=now,
                fault_code=fault_code,
            )

            session.add_all([sensor_row, inference_row, decision_row, command_row, feedback_row])
            await session.commit()
    except Exception:
        # Keep control loop non-blocking in offline/unit-test environments
        pass

    return {
        "event_id": event_id,
        "inference_id": inference_id,
        "decision_id": decision_id,
        "command_id": command_id,
        "feedback_id": feedback_id,
    }