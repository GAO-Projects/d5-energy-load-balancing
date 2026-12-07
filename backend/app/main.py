import csv
import io
from fastapi.responses import StreamingResponse
import asyncio
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy import select
from app.config import settings
from app.database import engine, AsyncSessionLocal
from app.models import (
    Base,
    SensorEventRecord,
    InferenceRecord,
    DecisionRecord,
    CommandRecord,
    FeedbackRecord,
    PersistedStationState,
)
from app.schemas import ModelInferenceContract, CommandContract
from app.hal.gao_gateway import GatewayIngestionGuard
from app.ai.forecaster import PowerForecaster
from app.ai.optimizer import LoadBalancingStateMachine
from fastapi import Query
from app.diagnostics import DiagnosticsBuffer
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI


async def _cancel_background_tasks(tasks: list[asyncio.Task]) -> None:
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    background_tasks: list[asyncio.Task] = []
    # Example:
    # background_tasks.append(asyncio.create_task(telemetry_ingest_loop()))
    # background_tasks.append(asyncio.create_task(control_decision_loop()))
    try:
        yield
    finally:
        await _cancel_background_tasks(background_tasks)


# Pass `lifespan=lifespan` when constructing `app = FastAPI(lifespan=lifespan)`

diagnostics_buffer = DiagnosticsBuffer(maxlen=100)


@app.get("/api/telemetry/diagnostics")
async def get_telemetry_diagnostics(limit: int = Query(default=50, ge=1, le=100)):
    """Returns recent quarantined/rejected frames and sequence anomalies for debugging."""
    events = diagnostics_buffer.list_events(limit=limit)
    return {"count": len(events), "events": events}

SESSION_ID = f"sess_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
EXPECTED_SENSORS = [
    "node_5_ch1_essential",
    "node_5_ch2_flexible",
    "node_5_ch3_aux",
]

guard = GatewayIngestionGuard(session_id=SESSION_ID)
forecaster = PowerForecaster()
state_machine = LoadBalancingStateMachine()

runtime_config = {
    "budget_watts": settings.DEFAULT_BUDGET_WATTS,
    "simulate_sensor_disconnect": False,
    "inject_actuator_fault_next": False,
    "last_command": None,
}
latest_chain_snapshot: dict = {}
connected_clients: set[WebSocket] = set()


class BudgetRequest(BaseModel):
    budget_watts: float = Field(..., ge=settings.MIN_BUDGET_WATTS, le=settings.MAX_BUDGET_WATTS)


async def persist_station_state() -> None:
    async with AsyncSessionLocal() as session:
        row = await session.get(PersistedStationState, settings.ASSET_ID)
        if not row:
            row = PersistedStationState(asset_id=settings.ASSET_ID)
            session.add(row)
        row.current_state = state_machine.current_state
        row.latched_fault = state_machine.latched_fault
        row.last_fault_code = state_machine.last_fault_code
        row.budget_watts = runtime_config["budget_watts"]
        row.updated_at = datetime.now(timezone.utc)
        await session.commit()


async def synthetic_5hz_ingestion_loop() -> None:
    """Simulates 5 Hz BLE packets from the 3 enrolled nodes through GatewayIngestionGuard."""
    seq_counters = {
        "AA:BB:CC:DD:EE:01": 100,
        "AA:BB:CC:DD:EE:02": 200,
        "AA:BB:CC:DD:EE:03": 300,
    }
    base_loads = {
        "AA:BB:CC:DD:EE:01": 3.4,
        "AA:BB:CC:DD:EE:02": 3.1,
        "AA:BB:CC:DD:EE:03": 2.3,
    }
    while True:
        if not runtime_config["simulate_sensor_disconnect"]:
            sp = state_machine.STATE_SETPOINTS[state_machine.current_state]
            scales = {
                "AA:BB:CC:DD:EE:01": sp["ch1_pct"] / 100.0,
                "AA:BB:CC:DD:EE:02": sp["ch2_pct"] / 100.0,
                "AA:BB:CC:DD:EE:03": sp["ch3_pct"] / 100.0,
            }
            for mac, base_w in base_loads.items():
                seq_counters[mac] = (seq_counters[mac] + 1) & 0xFFFF
                ripple = 0.15 * ((seq_counters[mac] % 7) - 3) / 3.0
                power_w = max(0.05, base_w * scales[mac] + ripple)
                evt = guard.ingest_raw_packet(
                    {
                        "mac": mac,
                        "seq": seq_counters[mac],
                        "unit": "W",
                        "power_w": round(power_w, 4),
                    }
                )
                if evt:
                    forecaster.push_sample(evt)
        await asyncio.sleep(1.0 / settings.SAMPLE_RATE_HZ)


async def control_1hz_loop() -> None:
    """1 Hz closed-loop decision, command execution, audit persistence, and UI broadcast."""
    global latest_chain_snapshot
    while True:
        await asyncio.sleep(1.0 / settings.DECISION_CADENCE_HZ)

        fresh, ages = guard.seq_tracker.all_fresh(EXPECTED_SENSORS, settings.STALE_TIMEOUT_SEC)
        recent_events = forecaster.recent_events(limit=15)
        total_w = forecaster.current_total_watts()

        pred_5s, pred_10s, margin, validity = forecaster.predict(is_fresh=fresh)
        inference = ModelInferenceContract(
            inference_id=f"inf_{uuid.uuid4().hex[:10]}",
            source_event_ids=[e.event_id for e in recent_events[-3:]],
            raw_window_ref=f"pg://sensor_events/{SESSION_ID}?n=15",
            model_version=settings.MODEL_VERSION,
            feature_version=settings.FEATURE_VERSION,
            forecast={"pred_5s_w": round(pred_5s, 3), "pred_10s_w": round(pred_10s, 3)},
            score_type="UPPER_RESIDUAL_MARGIN_W",
            error_margin=round(margin, 3),
            validity=validity,
            inference_time=datetime.now(timezone.utc),
        )

        decision, command = state_machine.decide(
            inference=inference,
            budget_watts=runtime_config["budget_watts"],
            all_sensors_fresh=fresh,
            sensor_ages=ages,
        )

        inject_fault = runtime_config["inject_actuator_fault_next"]
        runtime_config["inject_actuator_fault_next"] = False

        feedback_list = state_machine.execute_command(
            cmd=command,
            measured_total_watts=round(total_w, 3),
            inject_actuator_fault=inject_fault,
        )
        runtime_config["last_command"] = command

        await persist_station_state()

        # Persist full chain in PostgreSQL
        async with AsyncSessionLocal() as session:
            session.add(
                InferenceRecord(
                    inference_id=inference.inference_id,
                    source_event_ids=inference.source_event_ids,
                    raw_window_ref=inference.raw_window_ref,
                    model_version=inference.model_version,
                    feature_version=inference.feature_version,
                    forecast=inference.forecast,
                    score_type=inference.score_type,
                    error_margin=inference.error_margin,
                    validity=inference.validity,
                    inference_time=inference.inference_time,
                )
            )
            session.add(
                DecisionRecord(
                    decision_id=decision.decision_id,
                    inference_id=decision.inference_id,
                    policy_version=decision.policy_version,
                    current_state=decision.current_state,
                    reason_code=decision.reason_code,
                    requested_action=decision.requested_action,
                    limits_used=decision.limits_used,
                    decision_time=decision.decision_time,
                )
            )
            session.add(
                CommandRecord(
                    command_id=command.command_id,
                    decision_id=command.decision_id,
                    target_controller=command.target_controller,
                    action=command.action,
                    setpoint=command.setpoint,
                    units=command.units,
                    expiry_time=command.expiry_time,
                    expected_start_state=command.expected_start_state,
                )
            )
            final_fb = feedback_list[-1]
            session.add(
                FeedbackRecord(
                    command_id=final_fb.command_id,
                    status=final_fb.status,
                    measured_watts=final_fb.measured_watts,
                    observed_state=final_fb.observed_state,
                    completion_time=final_fb.completion_time,
                    fault_code=final_fb.fault_code,
                )
            )
            await session.commit()

        latest_chain_snapshot = {
            "mode": settings.HARDWARE_MODE.upper(),
            "session_id": SESSION_ID,
            "asset_id": settings.ASSET_ID,
            "current_state": state_machine.current_state,
            "latched_fault": state_machine.latched_fault,
            "budget_watts": runtime_config["budget_watts"],
            "total_watts": round(total_w, 3),
            "sensor_ages_sec": ages,
            "rejected_packets": guard.rejected_count,
            "event_chain": {
                "sensor": recent_events[-1].model_dump(mode="json") if recent_events else None,
                "inference": inference.model_dump(mode="json"),
                "decision": decision.model_dump(mode="json"),
                "command": command.model_dump(mode="json"),
                "feedback": [fb.model_dump(mode="json") for fb in feedback_list],
            },
        }

        for ws in list(connected_clients):
            try:
                await ws.send_json(latest_chain_snapshot)
            except Exception:
                connected_clients.discard(ws)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Restore persisted state so a latched station never auto-restarts on reboot
    async with AsyncSessionLocal() as session:
        saved = await session.get(PersistedStationState, settings.ASSET_ID)
        if saved:
            state_machine.current_state = saved.current_state
            state_machine.latched_fault = saved.latched_fault
            state_machine.last_fault_code = saved.last_fault_code
            runtime_config["budget_watts"] = saved.budget_watts

    t1 = asyncio.create_task(synthetic_5hz_ingestion_loop())
    t2 = asyncio.create_task(control_1hz_loop())
    yield
    t1.cancel()
    t2.cancel()


app = FastAPI(title="D5 Energy Load Balancing API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "demo_id": settings.DEMO_ID,
        "model_version": settings.MODEL_VERSION,
        "policy_version": settings.POLICY_VERSION,
        "current_state": state_machine.current_state,
        "latched_fault": state_machine.latched_fault,
    }


@app.post("/api/control/budget")
async def update_budget(req: BudgetRequest):
    """Dashboard may request approved budget changes within controller envelope; cannot bypass limits."""
    runtime_config["budget_watts"] = req.budget_watts
    await persist_station_state()
    return {"accepted": True, "budget_watts": runtime_config["budget_watts"]}


@app.post("/api/control/reset")
async def manual_reset():
    """Explicit operator reset input for clearing LATCHED_FAULT."""
    state_machine.manual_reset()
    runtime_config["simulate_sensor_disconnect"] = False
    await persist_station_state()
    return {"reset": True, "current_state": state_machine.current_state}


@app.post("/api/test/toggle-sensor-disconnect")
async def test_sensor_disconnect():
    """Acceptance test: disconnect sensors to verify 2.0s stale safe-shed fallback."""
    runtime_config["simulate_sensor_disconnect"] = not runtime_config["simulate_sensor_disconnect"]
    return {"simulate_sensor_disconnect": runtime_config["simulate_sensor_disconnect"]}


@app.post("/api/test/replay-duplicate-command")
async def test_duplicate_command():
    """Acceptance test: replay last command_id to verify idempotent deduplication."""
    cmd: CommandContract | None = runtime_config["last_command"]
    if not cmd:
        raise HTTPException(status_code=400, detail="No command issued yet")
    result = state_machine.execute_command(cmd, measured_total_watts=forecaster.current_total_watts())
    return {"idempotent_replay": True, "feedback": [r.model_dump(mode="json") for r in result]}


@app.post("/api/test/send-expired-command")
async def test_expired_command():
    """Acceptance test: send an expired command to verify monotonic deadline rejection."""
    expired_cmd = CommandContract(
        command_id=f"cmd_exp_{uuid.uuid4().hex[:6]}",
        decision_id="dec_test_expired",
        target_controller=settings.TARGET_CONTROLLER,
        action="SET_PWM",
        setpoint={"ch1_pct": 100, "ch2_pct": 100, "ch3_pct": 100},
        units="pct",
        expiry_time=datetime.now(timezone.utc) - timedelta(seconds=5),
        monotonic_deadline=time.monotonic() - 5.0,
        expected_start_state=state_machine.current_state,
    )
    result = state_machine.execute_command(expired_cmd, measured_total_watts=forecaster.current_total_watts())
    return {"expired_test": True, "feedback": [r.model_dump(mode="json") for r in result]}


@app.post("/api/test/inject-actuator-fault")
async def test_actuator_fault():
    """Acceptance test: simulate actuator feedback failure -> LATCHED_FAULT."""
    runtime_config["inject_actuator_fault_next"] = True
    return {"scheduled_actuator_fault": True}


@app.websocket("/ws/telemetry")
async def telemetry_ws(ws: WebSocket):
    await ws.accept()
    connected_clients.add(ws)
    if latest_chain_snapshot:
        await ws.send_json(latest_chain_snapshot)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        connected_clients.discard(ws)

###CSV AUDIT EXPORT###
@app.get("/api/export/csv")
async def export_audit_csv(limit: int = 500):
    """Exports recent decision, command, and feedback audit rows as a downloadable CSV."""
    async with AsyncSessionLocal() as session:
        stmt = (
            select(DecisionRecord, CommandRecord, FeedbackRecord)
            .join(CommandRecord, DecisionRecord.decision_id == CommandRecord.decision_id)
            .outerjoin(FeedbackRecord, CommandRecord.command_id == FeedbackRecord.command_id)
            .order_by(DecisionRecord.decision_time.desc())
            .limit(limit)
        )
        rows = (await session.execute(stmt)).all()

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
        writer.writerow([
            dec.decision_time.isoformat() if dec.decision_time else "",
            dec.decision_id,
            dec.inference_id,
            dec.policy_version,
            dec.current_state,
            dec.reason_code,
            dec.limits_used.get("budget_watts") if isinstance(dec.limits_used, dict) else "",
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