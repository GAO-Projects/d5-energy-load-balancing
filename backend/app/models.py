from datetime import datetime, timezone
from sqlalchemy import Column, String, Float, Integer, Boolean, DateTime, JSON
from sqlalchemy.orm import declarative_base

Base = declarative_base()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SensorEventRecord(Base):
    __tablename__ = "sensor_events"

    event_id = Column(String, primary_key=True)
    schema_version = Column(String, nullable=False)
    demo_id = Column(String, nullable=False)
    asset_id = Column(String, nullable=False)
    sensor_id = Column(String, nullable=False, index=True)
    session_id = Column(String, nullable=False, index=True)
    sequence = Column(Integer, nullable=False)
    device_time = Column(DateTime(timezone=True), nullable=True)
    received_time = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    clock_offset_note = Column(String, nullable=False)
    units = Column(String, nullable=False)
    values = Column(JSON, nullable=False)
    sample_rate = Column(Float, nullable=False)
    quality_flags = Column(JSON, nullable=False)


class InferenceRecord(Base):
    __tablename__ = "model_inferences"

    inference_id = Column(String, primary_key=True)
    source_event_ids = Column(JSON, nullable=False)
    raw_window_ref = Column(String, nullable=False)
    model_version = Column(String, nullable=False)
    feature_version = Column(String, nullable=False)
    forecast = Column(JSON, nullable=False)  # {"pred_5s_w": float, "pred_10s_w": float}
    score_type = Column(String, nullable=False)
    error_margin = Column(Float, nullable=False)
    validity = Column(String, nullable=False)
    inference_time = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class DecisionRecord(Base):
    __tablename__ = "decisions"

    decision_id = Column(String, primary_key=True)
    inference_id = Column(String, nullable=False, index=True)
    policy_version = Column(String, nullable=False)
    current_state = Column(String, nullable=False)
    reason_code = Column(String, nullable=False)
    requested_action = Column(String, nullable=False)
    limits_used = Column(JSON, nullable=False)
    decision_time = Column(DateTime(timezone=True), nullable=False, default=utc_now)


class CommandRecord(Base):
    __tablename__ = "commands"

    command_id = Column(String, primary_key=True)
    decision_id = Column(String, nullable=False, index=True)
    target_controller = Column(String, nullable=False)
    action = Column(String, nullable=False)
    setpoint = Column(JSON, nullable=False)  # {"ch1_pct": int, "ch2_pct": int, "ch3_pct": int}
    units = Column(String, nullable=False)
    expiry_time = Column(DateTime(timezone=True), nullable=False)
    expected_start_state = Column(String, nullable=False)


class FeedbackRecord(Base):
    __tablename__ = "command_feedback"

    command_id = Column(String, primary_key=True)
    status = Column(String, nullable=False)  # ACCEPTED | COMPLETE | REJECTED
    measured_watts = Column(Float, nullable=True)
    observed_state = Column(String, nullable=False)
    completion_time = Column(DateTime(timezone=True), nullable=False, default=utc_now)
    fault_code = Column(String, nullable=False, default="NONE")


class PersistedStationState(Base):
    """Survives host reboot so a LATCHED_FAULT never auto-restarts without operator reset."""
    __tablename__ = "station_state"

    asset_id = Column(String, primary_key=True)
    current_state = Column(String, nullable=False, default="NORMAL_BALANCED")
    latched_fault = Column(Boolean, nullable=False, default=False)
    last_fault_code = Column(String, nullable=False, default="NONE")
    budget_watts = Column(Float, nullable=False, default=8.0)
    updated_at = Column(DateTime(timezone=True), nullable=False, default=utc_now)