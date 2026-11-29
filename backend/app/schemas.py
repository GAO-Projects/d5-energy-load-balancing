from datetime import datetime
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator


class SensorEventContract(BaseModel):
    event_id: str
    schema_version: str = "1.0.0"
    demo_id: str = "D5"
    asset_id: str = "station_5_microgrid"
    sensor_id: str
    session_id: str
    sequence: int
    device_time: Optional[datetime] = None
    received_time: datetime
    monotonic_rx: float = Field(exclude=True)
    clock_offset_note: str
    units: Literal["W"]
    values: dict[str, float]
    sample_rate: float = 5.0
    quality_flags: list[str]

    @field_validator("units")
    @classmethod
    def enforce_watts_only(cls, v: str) -> str:
        if v != "W":
            raise ValueError(f"Unsupported unit '{v}': D5 requires normalized 'W'")
        return v


class ModelInferenceContract(BaseModel):
    inference_id: str
    source_event_ids: list[str]
    raw_window_ref: str
    model_version: str
    feature_version: str
    forecast: dict[str, float]
    score_type: str = "UPPER_RESIDUAL_MARGIN_W"
    error_margin: float
    validity: Literal["VALID", "INSUFFICIENT_HISTORY", "STALE_INPUT", "SENSOR_FAULT"]
    inference_time: datetime


class DecisionContract(BaseModel):
    decision_id: str
    inference_id: str
    policy_version: str
    current_state: Literal[
        "NORMAL_BALANCED",
        "SHED_AUXILIARY",
        "SHED_FLEXIBLE",
        "STALE_SAFE_SHED",
        "LATCHED_FAULT",
    ]
    reason_code: str
    requested_action: str
    limits_used: dict[str, float | int | str]
    decision_time: datetime


class CommandContract(BaseModel):
    command_id: str
    decision_id: str
    target_controller: str
    action: Literal["SET_PWM"]
    setpoint: dict[str, int]
    units: Literal["pct"] = "pct"
    expiry_time: datetime
    monotonic_deadline: float = Field(exclude=True)
    expected_start_state: str


class FeedbackContract(BaseModel):
    command_id: str
    status: Literal["ACCEPTED", "COMPLETE", "REJECTED"]
    measured_watts: Optional[float] = None
    observed_state: str
    completion_time: datetime
    fault_code: str = "NONE"