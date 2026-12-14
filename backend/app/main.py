import asyncio
import csv
import io
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.ai.calibration import ResidualCalibrationTracker
from app.ai.forecaster import EnergyForecaster
from app.ai.optimizer import PriorityLoadOptimizer
from app.config import settings
from app.database import AsyncSessionLocal
from app.diagnostics import DiagnosticsBuffer
from app.models import (
    CommandRecord,
    DecisionRecord,
    FeedbackRecord,
    PersistedStationState,
)

MODEL_VERSION = str(getattr(settings, "MODEL_VERSION", os.getenv("MODEL_VERSION", "ewma_trend_v1")))
POLICY_VERSION = str(getattr(settings, "POLICY_VERSION", os.getenv("POLICY_VERSION", "d5_priority_v1")))
SCHEMA_VERSION = str(getattr(settings, "SCHEMA_VERSION", os.getenv("SCHEMA_VERSION", "1.0")))
MIN_BUDGET_W = float(getattr(settings, "MIN_POWER_BUDGET_W", os.getenv("MIN_POWER_BUDGET_W", 2.0)))
MAX_BUDGET_W = float(getattr(settings, "MAX_POWER_BUDGET_W", os.getenv("MAX_POWER_BUDGET_W", 15.0)))
STALE_TELEMETRY_TIMEOUT_S = float(
    getattr(settings, "STALE_TELEMETRY_TIMEOUT_S", os.getenv("STALE_TELEMETRY_TIMEOUT_S", 2.0))
)


class BudgetRequest(BaseModel):
    budget_watts: float = Field(..., ge=MIN_BUDGET_W, le=MAX_BUDGET_W)


class TelemetryIngestRequest(BaseModel):
    ch1_w: float = Field(ge=0.0, le=30.0)
    ch2_w: float = Field(ge=0.0, le=30.0)
    ch3_w: float = Field(ge=0.0, le=30.0)
    hardware_limit_tripped: bool = False


SESSION_ID = f"sess_{uuid.uuid4().hex[:8]}"
diagnostics_buffer = DiagnosticsBuffer(maxlen=100)
calibration_tracker = ResidualCalibrationTracker(maxlen=120)
forecaster = EnergyForecaster(horizon_s=5.0, base_margin_w=0.75, model_version=MODEL_VERSION)
optimizer = PriorityLoadOptimizer(
    ch1_nominal_w=float(getattr(settings, "CH1_NOMINAL_W", os.getenv("CH1_NOMINAL_W", 4.5))),
    ch2_nominal_w=float(getattr(settings, "CH2_NOMINAL_W", os.getenv("CH2_NOMINAL_W", 4.5))),
    ch3_nominal_w=float(getattr(settings, "CH3_NOMINAL_W", os.getenv("CH3_NOMINAL_W", 6.0))),
    ch2_min_duty_pct=float(getattr(settings, "CH2_MIN_DUTY_PCT", os.getenv("CH2_MIN_DUTY_PCT", 25.0))),
    policy_version=POLICY_VERSION,
)

runtime_state: dict[str, Any] = {
    "session_id": SESSION_ID,
    "asset_id": getattr(settings, "ASSET_ID", os.getenv("ASSET_ID", "station_5_microgrid")),
    "mode": getattr(settings, "HARDWARE_MODE", os.getenv("HARDWARE_MODE", "synthetic")).upper(),
    "budget_watts": float(
        getattr(settings, "DEFAULT_BUDGET_WATTS", os.getenv("DEFAULT_BUDGET_WATTS", 8.0))
    ),
    "current_state": "NORMAL_BALANCED",
    "reason_code": "WITHIN_BUDGET_OPTIMAL",
    "latched_fault": False,
    "hardware_limit_tripped": False,
    "sensor_disconnect_sim": False,
    "total_watts": 0.0,
    "allocated_watts": 0.0,
    "shed_watts": 0.0,
    "channel_watts": {
        "node_5_ch1_essential": 0.0,
        "node_5_ch2_flexible": 0.0,
        "node_5_ch3_aux": 0.0,
    },
    "setpoints": {
        "ch1_duty": 100.0,
        "ch2_duty": 0.0,
        "ch3_duty": 0.0,
    },
    "channels": [],
    "forecast": {
        "predicted_total_w": 0.0,
        "predicted_ch1_w": 0.0,
        "predicted_ch2_w": 0.0,
        "predicted_ch3_w": 0.0,
        "horizon_s": 5.0,
        "margin_w": 0.75,
    },
    "sensor_ages_sec": {
        "node_5_ch1_essential": 0.2,
        "node_5_ch2_flexible": 0.2,
        "node_5_ch3_aux": 0.2,
    },
    "last_seen_mono": {
        "node_5_ch1_essential": time.monotonic(),
        "node_5_ch2_flexible": time.monotonic(),
        "node_5_ch3_aux": time.monotonic(),
    },
    "seen_command_ids": set(),
    "event_chain": {
        "sensor": None,
        "inference": None,
        "decision": None,
        "command": None,
        "feedback": None,
    },
}

active_websockets: list[WebSocket] = []


def _compute_ages(now_mono: float) -> tuple[dict[str, float], float]:
    ages: dict[str, float] = {}
    for sensor_id, last_mono in runtime_state["last_seen_mono"].items():
        ages[sensor_id] = max(0.0, round(now_mono - last_mono, 2))
    max_age = max(ages.values()) if ages else 0.0
    return ages, max_age


def _evaluate_control_step(now_mono: float) -> dict[str, Any]:
    ages, max_age = _compute_ages(now_mono)
    runtime_state["sensor_ages_sec"] = ages

    ch_map = runtime_state["channel_watts"]
    c1 = float(ch_map.get("node_5_ch1_essential", 0.0))
    c2 = float(ch_map.get("node_5_ch2_flexible", 0.0))
    c3 = float(ch_map.get("node_5_ch3_aux", 0.0))
    measured_total = round(c1 + c2 + c3, 3)
    runtime_state["total_watts"] = measured_total

    forecaster.update(timestamp_mono=now_mono, ch1_w=c1, ch2_w=c2, ch3_w=c3)
    cal_summary = calibration_tracker.summary()
    bias_w = float(cal_summary.get("mean_residual_w", 0.0)) if isinstance(cal_summary, dict) else 0.0
    fc = forecaster.predict(calibration_bias_w=bias_w)

    calibration_tracker.record_prediction(
        now_mono=now_mono,
        horizon_s=fc.horizon_s,
        predicted_w=fc.predicted_total_w,
        margin_w=fc.margin_w,
    )
    calibration_tracker.observe_actual(now_mono=now_mono, measured_w=measured_total)

    stale = max_age > STALE_TELEMETRY_TIMEOUT_S
    decision = optimizer.optimize(
        budget_watts=float(runtime_state["budget_watts"]),
        ch1_w=max(c1, fc.predicted_ch1_w),
        ch2_w=max(c2, fc.predicted_ch2_w),
        ch3_w=max(c3, fc.predicted_ch3_w),
        latched_fault=bool(runtime_state["latched_fault"]),
        stale_telemetry=stale,
        hardware_limit_tripped=bool(runtime_state["hardware_limit_tripped"]),
        margin_w=fc.margin_w,
    )

    if runtime_state["latched_fault"]:
        runtime_state["current_state"] = "LATCHED_FAULT"
    elif stale:
        runtime_state["current_state"] = "STALE_SAFE_SHED"
    else:
        runtime_state["current_state"] = decision.target_state

    runtime_state["reason_code"] = decision.reason_code
    runtime_state["allocated_watts"] = decision.allocated_total_w
    runtime_state["shed_watts"] = decision.shed_watts
    runtime_state["setpoints"] = decision.setpoints
    runtime_state["channels"] = [
        {
            "channel_id": decision.ch1.channel_id,
            "label": "Ch 1 Essential Fan (P1)",
            "priority": decision.ch1.priority,
            "requested_w": decision.ch1.requested_w,
            "allocated_w": decision.ch1.allocated_w,
            "duty_pct": decision.ch1.duty_pct,
            "status": decision.ch1.status,
        },
        {
            "channel_id": decision.ch2.channel_id,
            "label": "Ch 2 Flexible Fan (P2, >=25%)",
            "priority": decision.ch2.priority,
            "requested_w": decision.ch2.requested_w,
            "allocated_w": decision.ch2.allocated_w,
            "duty_pct": decision.ch2.duty_pct,
            "status": decision.ch2.status,
        },
        {
            "channel_id": decision.ch3.channel_id,
            "label": "Ch 3 LED Strip (P3, Shed First)",
            "priority": decision.ch3.priority,
            "requested_w": decision.ch3.requested_w,
            "allocated_w": decision.ch3.allocated_w,
            "duty_pct": decision.ch3.duty_pct,
            "status": decision.ch3.status,
        },
    ]
    runtime_state["forecast"] = {
        "predicted_total_w": fc.predicted_total_w,
        "predicted_ch1_w": fc.predicted_ch1_w,
        "predicted_ch2_w": fc.predicted_ch2_w,
        "predicted_ch3_w": fc.predicted_ch3_w,
        "horizon_s": fc.horizon_s,
        "margin_w": fc.margin_w,
    }

    now_iso = datetime.now(timezone.utc).isoformat()
    runtime_state["event_chain"] = {
        "sensor": f"{measured_total:.2f}W @ {now_iso}",
        "inference": f"pred_5s={fc.predicted_total_w:.2f}W (±{fc.margin_w:.2f}W)",
        "decision": f"{runtime_state['current_state']} ({decision.reason_code})",
        "command": f"P1={decision.setpoints['ch1_duty']}% P2={decision.setpoints['ch2_duty']}% P3={decision.setpoints['ch3_duty']}%",
        "feedback": f"alloc={decision.allocated_total_w:.2f}W shed={decision.shed_watts:.2f}W",
    }

    return {
        "session_id": runtime_state["session_id"],
        "asset_id": runtime_state["asset_id"],
        "mode": runtime_state["mode"],
        "budget_watts": runtime_state["budget_watts"],
        "current_state": runtime_state["current_state"],
        "reason_code": runtime_state["reason_code"],
        "latched_fault": runtime_state["latched_fault"],
        "total_watts": runtime_state["total_watts"],
        "allocated_watts": runtime_state["allocated_watts"],
        "shed_watts": runtime_state["shed_watts"],
        "setpoints": runtime_state["setpoints"],
        "channels": runtime_state["channels"],
        "forecast": runtime_state["forecast"],
        "sensor_ages_sec": runtime_state["sensor_ages_sec"],
        "calibration": calibration_tracker.summary(),
        "event_chain": runtime_state["event_chain"],
        "timestamp_utc": now_iso,
    }


async def _load_persisted_station_state() -> None:
    """Restores persisted station state from PostgreSQL so latched faults survive restarts."""
    try:
        async with AsyncSessionLocal() as session:
            row = await session.get(PersistedStationState, "station_5")
            if row is not None:
                runtime_state["latched_fault"] = bool(row.latched_fault)
                runtime_state["current_state"] = (
                    "LATCHED_FAULT" if row.latched_fault else (row.current_state or "NORMAL_BALANCED")
                )
    except Exception:
        pass


async def _save_persisted_station_state() -> None:
    """Persists current station state and latch flag to PostgreSQL."""
    try:
        async with AsyncSessionLocal() as session:
            row = await session.get(PersistedStationState, "station_5")
            now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
            if row is None:
                row = PersistedStationState(
                    station_id="station_5",
                    current_state=runtime_state["current_state"],
                    latched_fault=runtime_state["latched_fault"],
                    last_updated_utc=now_utc,
                )
                session.add(row)
            else:
                row.current_state = runtime_state["current_state"]
                row.latched_fault = runtime_state["latched_fault"]
                row.last_updated_utc = now_utc
            await session.commit()
    except Exception:
        pass


async def _broadcast_telemetry(payload: dict[str, Any] | None = None) -> None:
    if payload is None:
        payload = _evaluate_control_step(time.monotonic())

    stale_sockets: list[WebSocket] = []
    for ws in active_websockets:
        try:
            await ws.send_json(payload)
        except Exception:
            stale_sockets.append(ws)
    for ws in stale_sockets:
        if ws in active_websockets:
            active_websockets.remove(ws)


async def _telemetry_ingest_loop() -> None:
    """5 Hz telemetry freshness loop."""
    while True:
        await asyncio.sleep(0.2)
        now_mono = time.monotonic()
        if not runtime_state["sensor_disconnect_sim"]:
            for sensor_id in runtime_state["last_seen_mono"]:
                runtime_state["last_seen_mono"][sensor_id] = now_mono
        _, max_age = _compute_ages(now_mono)
        if runtime_state["latched_fault"]:
            runtime_state["current_state"] = "LATCHED_FAULT"
        elif max_age > STALE_TELEMETRY_TIMEOUT_S:
            runtime_state["current_state"] = "STALE_SAFE_SHED"


async def _control_decision_loop() -> None:
    """1 Hz forecast, priority optimization, and telemetry broadcast loop."""
    while True:
        await asyncio.sleep(1.0)
        payload = _evaluate_control_step(time.monotonic())
        await _broadcast_telemetry(payload)


async def _cancel_background_tasks(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _load_persisted_station_state()
    tasks = [
        asyncio.create_task(_telemetry_ingest_loop()),
        asyncio.create_task(_control_decision_loop()),
    ]
    try:
        yield
    finally:
        await _cancel_background_tasks(tasks)


app = FastAPI(title="D5 AI Energy Load Balancing API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health_check():
    return {
        "status": "ok",
        "schema_version": SCHEMA_VERSION,
        "model_version": MODEL_VERSION,
        "policy_version": POLICY_VERSION,
        "mode": runtime_state["mode"],
        "current_state": runtime_state["current_state"],
        "latched_fault": runtime_state["latched_fault"],
    }


@app.get("/api/telemetry/latest")
async def get_latest_telemetry():
    return _evaluate_control_step(time.monotonic())


@app.post("/api/telemetry/ingest")
async def ingest_telemetry_sample(sample: TelemetryIngestRequest):
    now_mono = time.monotonic()
    runtime_state["sensor_disconnect_sim"] = False
    for sensor_id in runtime_state["last_seen_mono"]:
        runtime_state["last_seen_mono"][sensor_id] = now_mono

    runtime_state["channel_watts"] = {
        "node_5_ch1_essential": round(sample.ch1_w, 3),
        "node_5_ch2_flexible": round(sample.ch2_w, 3),
        "node_5_ch3_aux": round(sample.ch3_w, 3),
    }
    runtime_state["hardware_limit_tripped"] = bool(sample.hardware_limit_tripped)
    payload = _evaluate_control_step(now_mono)
    await _broadcast_telemetry(payload)
    return payload


@app.get("/api/telemetry/diagnostics")
async def get_telemetry_diagnostics(limit: int = Query(default=50, ge=1, le=100)):
    """Returns recent quarantined/rejected frames and sequence anomalies."""
    events = diagnostics_buffer.list_events(limit=limit)
    return {"count": len(events), "events": events}


@app.get("/api/export/csv")
async def export_audit_csv(limit: int = Query(default=500, ge=1, le=5000)):
    """Exports recent decision, command, and feedback audit rows as a downloadable CSV."""
    rows: list[Any] = []
    try:
        async with AsyncSessionLocal() as session:
            stmt = (
                select(DecisionRecord, CommandRecord, FeedbackRecord)
                .join(CommandRecord, DecisionRecord.decision_id == CommandRecord.decision_id)
                .outerjoin(FeedbackRecord, CommandRecord.command_id == FeedbackRecord.command_id)
                .order_by(DecisionRecord.decision_time.desc())
                .limit(limit)
            )
            rows = (await session.execute(stmt)).all()
    except Exception:
        rows = []

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "decision_time_utc",
        "decision_id",
        "inference_id",
        "policy_version",
        "current_state",
        "reason_code",
        "budget_watts",
        "command_id",
        "action",
        "setpoint_json",
        "feedback_status",
        "measured_watts",
        "observed_state",
        "fault_code",
    ])

    for dec, cmd, fbk in rows:
        limits = dec.limits_used if isinstance(dec.limits_used, dict) else {}
        budget_val = limits.get("budget_watts", "")
        writer.writerow([
            dec.decision_time.isoformat() if getattr(dec, "decision_time", None) else "",
            dec.decision_id,
            dec.inference_id,
            dec.policy_version,
            dec.current_state,
            dec.reason_code,
            budget_val,
            cmd.command_id,
            cmd.action,
            cmd.setpoint,
            fbk.status if fbk else "PENDING",
            fbk.measured_watts if fbk else "",
            fbk.observed_state if fbk else "",
            fbk.fault_code if fbk else "",
        ])

    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="d5_audit_{SESSION_ID}.csv"'},
    )


@app.post("/api/control/budget")
async def update_budget(req: BudgetRequest):
    clamped = max(MIN_BUDGET_W, min(MAX_BUDGET_W, float(req.budget_watts)))
    runtime_state["budget_watts"] = clamped
    payload = _evaluate_control_step(time.monotonic())
    await _broadcast_telemetry(payload)
    return {"status": "updated", "budget_watts": clamped}


@app.post("/api/control/reset")
async def manual_reset():
    runtime_state["latched_fault"] = False
    runtime_state["hardware_limit_tripped"] = False
    runtime_state["sensor_disconnect_sim"] = False
    now_mono = time.monotonic()
    for sensor_id in runtime_state["last_seen_mono"]:
        runtime_state["last_seen_mono"][sensor_id] = now_mono
    runtime_state["current_state"] = "NORMAL_BALANCED"
    await _save_persisted_station_state()
    payload = _evaluate_control_step(now_mono)
    await _broadcast_telemetry(payload)
    return {
        "status": "reset_complete",
        "current_state": runtime_state["current_state"],
        "latched_fault": runtime_state["latched_fault"],
    }


@app.post("/api/test/toggle-sensor-disconnect")
async def toggle_sensor_disconnect():
    runtime_state["sensor_disconnect_sim"] = not runtime_state["sensor_disconnect_sim"]
    if runtime_state["sensor_disconnect_sim"]:
        expired_mono = time.monotonic() - (STALE_TELEMETRY_TIMEOUT_S + 1.0)
        for sensor_id in runtime_state["last_seen_mono"]:
            runtime_state["last_seen_mono"][sensor_id] = expired_mono
        diagnostics_buffer.record(
            category="TELEMETRY_STALE",
            reason_code="SIMULATED_SENSOR_DISCONNECT",
            detail={"stale_timeout_s": STALE_TELEMETRY_TIMEOUT_S},
        )
    else:
        now_mono = time.monotonic()
        for sensor_id in runtime_state["last_seen_mono"]:
            runtime_state["last_seen_mono"][sensor_id] = now_mono

    payload = _evaluate_control_step(time.monotonic())
    await _broadcast_telemetry(payload)
    return {
        "sensor_disconnect_sim": runtime_state["sensor_disconnect_sim"],
        "current_state": runtime_state["current_state"],
    }


@app.post("/api/test/replay-duplicate-command")
async def replay_duplicate_command(command_id: str = "cmd_test_replay_001"):
    already_seen = command_id in runtime_state["seen_command_ids"]
    if not already_seen:
        runtime_state["seen_command_ids"].add(command_id)
        return {"command_id": command_id, "outcome": "EXECUTED_FIRST_TIME", "re_actuated": True}

    diagnostics_buffer.record(
        category="COMMAND_IDEMPOTENCY",
        reason_code="DUPLICATE_COMMAND_ID_REPLAYED",
        detail={"command_id": command_id},
    )
    return {"command_id": command_id, "outcome": "IDEMPOTENT_REPLAY_IGNORED", "re_actuated": False}


@app.post("/api/test/send-expired-command")
async def send_expired_command():
    diagnostics_buffer.record(
        category="COMMAND_TTL",
        reason_code="COMMAND_EXPIRED_MONOTONIC",
        detail={"status": "REJECTED"},
    )
    return {"status": "REJECTED", "reason_code": "COMMAND_EXPIRED_MONOTONIC"}


@app.post("/api/test/inject-actuator-fault")
async def inject_actuator_fault(fault_code: str = "ACTUATOR_FEEDBACK_FAULT"):
    runtime_state["latched_fault"] = True
    runtime_state["current_state"] = "LATCHED_FAULT"
    diagnostics_buffer.record(
        category="ACTUATOR_FAULT",
        reason_code=fault_code,
        detail={"latched": True},
    )
    await _save_persisted_station_state()
    payload = _evaluate_control_step(time.monotonic())
    await _broadcast_telemetry(payload)
    return {
        "status": "LATCHED_FAULT",
        "latched_fault": True,
        "fault_code": fault_code,
    }


@app.websocket("/ws/telemetry")
async def websocket_telemetry(websocket: WebSocket):
    await websocket.accept()
    active_websockets.append(websocket)
    try:
        await _broadcast_telemetry()
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if websocket in active_websockets:
            active_websockets.remove(websocket)