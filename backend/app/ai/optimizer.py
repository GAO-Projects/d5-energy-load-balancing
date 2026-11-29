import time
import uuid
from datetime import datetime, timedelta, timezone
from app.config import settings
from app.schemas import (
    ModelInferenceContract,
    DecisionContract,
    CommandContract,
    FeedbackContract,
)


class LoadBalancingStateMachine:
    """
    Explicit state machine for Station 5:
      - NORMAL_BALANCED : Ch1=100%, Ch2=100%, Ch3=100%
      - SHED_AUXILIARY  : Ch1=100%, Ch2=100%, Ch3=20%
      - SHED_FLEXIBLE   : Ch1=100%, Ch2=25%,  Ch3=0%
      - STALE_SAFE_SHED : Ch1=100%, Ch2=0%,   Ch3=0%  (triggered when telemetry age > 2.0s)
      - LATCHED_FAULT   : Ch1=100%, Ch2=0%,   Ch3=0%  (requires explicit operator reset)
    """

    STATE_SETPOINTS: dict[str, dict[str, int]] = {
        "NORMAL_BALANCED": {"ch1_pct": 100, "ch2_pct": 100, "ch3_pct": 100},
        "SHED_AUXILIARY": {"ch1_pct": 100, "ch2_pct": 100, "ch3_pct": 20},
        "SHED_FLEXIBLE": {"ch1_pct": 100, "ch2_pct": 25, "ch3_pct": 0},
        "STALE_SAFE_SHED": {"ch1_pct": 100, "ch2_pct": 0, "ch3_pct": 0},
        "LATCHED_FAULT": {"ch1_pct": 100, "ch2_pct": 0, "ch3_pct": 0},
    }

    def __init__(self, initial_state: str = "NORMAL_BALANCED", latched_fault: bool = False) -> None:
        self.current_state = "LATCHED_FAULT" if latched_fault else initial_state
        self.latched_fault = latched_fault
        self.last_fault_code = "PERSISTED_LATCH" if latched_fault else "NONE"
        self.command_cache: dict[str, FeedbackContract] = {}

    def decide(
        self,
        inference: ModelInferenceContract,
        budget_watts: float,
        all_sensors_fresh: bool,
        sensor_ages: dict[str, float],
    ) -> tuple[DecisionContract, CommandContract]:
        now_utc = datetime.now(timezone.utc)
        now_mono = time.monotonic()
        expected_start = self.current_state

        # 1. Latched fault overrides everything until manual operator reset
        if self.latched_fault:
            target_state = "LATCHED_FAULT"
            reason = f"LATCHED_FAULT_ACTIVE ({self.last_fault_code})"
        # 2. D5 Freshness Rule: > 2.0 s stale data sheds flexible & auxiliary loads
        elif not all_sensors_fresh or inference.validity == "STALE_INPUT":
            target_state = "STALE_SAFE_SHED"
            reason = f"STALE_TELEMETRY_EXCEEDED_{settings.STALE_TIMEOUT_SEC}S"
        # 3. Uncertain/insufficient model history falls back conservatively
        elif inference.validity != "VALID":
            target_state = "SHED_AUXILIARY"
            reason = f"MODEL_VALIDITY_{inference.validity}"
        # 4. Constrained Priority Policy using forecast + upper residual error margin
        else:
            worst_case_w = max(
                inference.forecast["pred_5s_w"],
                inference.forecast["pred_10s_w"],
            ) + inference.error_margin

            if worst_case_w <= budget_watts * 0.92:
                target_state = "NORMAL_BALANCED"
                reason = "WITHIN_SAFE_POWER_ENVELOPE"
            elif worst_case_w <= budget_watts * 1.15:
                target_state = "SHED_AUXILIARY"
                reason = "PREDICTED_OVER_BUDGET_SHED_CH3"
            else:
                target_state = "SHED_FLEXIBLE"
                reason = "SEVERE_OVER_BUDGET_SHED_CH2_CH3"

        setpoint = self.STATE_SETPOINTS[target_state].copy()
        decision_id = f"dec_{uuid.uuid4().hex[:10]}"
        command_id = f"cmd_{uuid.uuid4().hex[:10]}"

        decision = DecisionContract(
            decision_id=decision_id,
            inference_id=inference.inference_id,
            policy_version=settings.POLICY_VERSION,
            current_state=expected_start,  # state at decision time
            reason_code=reason,
            requested_action=f"TRANSITION_TO_{target_state}",
            limits_used={
                "budget_watts": round(budget_watts, 2),
                "error_margin_w": round(inference.error_margin, 3),
                "stale_timeout_sec": settings.STALE_TIMEOUT_SEC,
                "max_sensor_age_sec": max(sensor_ages.values()) if sensor_ages else 999.0,
            },
            decision_time=now_utc,
        )

        command = CommandContract(
            command_id=command_id,
            decision_id=decision_id,
            target_controller=settings.TARGET_CONTROLLER,
            action="SET_PWM",
            setpoint=setpoint,
            units="pct",
            expiry_time=now_utc + timedelta(seconds=settings.COMMAND_TTL_SEC),
            monotonic_deadline=now_mono + settings.COMMAND_TTL_SEC,
            expected_start_state=expected_start,
        )

        return decision, command

    def execute_command(
        self,
        cmd: CommandContract,
        measured_total_watts: float,
        inject_actuator_fault: bool = False,
    ) -> list[FeedbackContract]:
        """
        Enforces:
          1. Idempotency: re-sending an existing command_id returns recorded feedback without re-actuating.
          2. Monotonic expiry check: rejects stale commands.
          3. Start-state guard: rejects commands whose expected_start_state != current_state.
          4. Distinct ACCEPTED -> COMPLETE lifecycle.
        """
        # 1. Idempotent replay check
        if cmd.command_id in self.command_cache:
            return [self.command_cache[cmd.command_id]]

        now_mono = time.monotonic()
        now_utc = datetime.now(timezone.utc)

        # 2. Monotonic expiration guard
        if now_mono > cmd.monotonic_deadline:
            rejected = FeedbackContract(
                command_id=cmd.command_id,
                status="REJECTED",
                measured_watts=measured_total_watts,
                observed_state=self.current_state,
                completion_time=now_utc,
                fault_code="COMMAND_EXPIRED",
            )
            self.command_cache[cmd.command_id] = rejected
            return [rejected]

        # 3. Start-state guard
        if cmd.expected_start_state != self.current_state:
            rejected = FeedbackContract(
                command_id=cmd.command_id,
                status="REJECTED",
                measured_watts=measured_total_watts,
                observed_state=self.current_state,
                completion_time=now_utc,
                fault_code=f"START_STATE_MISMATCH (expected={cmd.expected_start_state}, actual={self.current_state})",
            )
            self.command_cache[cmd.command_id] = rejected
            return [rejected]

        # 4. Unsupported setpoint range guard
        for ch, pct in cmd.setpoint.items():
            if pct < 0 or pct > 100:
                rejected = FeedbackContract(
                    command_id=cmd.command_id,
                    status="REJECTED",
                    measured_watts=measured_total_watts,
                    observed_state=self.current_state,
                    completion_time=now_utc,
                    fault_code=f"UNSUPPORTED_SETPOINT_{ch}_{pct}",
                )
                self.command_cache[cmd.command_id] = rejected
                return [rejected]

        # Stage A: ACCEPTED by controller
        accepted = FeedbackContract(
            command_id=cmd.command_id,
            status="ACCEPTED",
            measured_watts=measured_total_watts,
            observed_state=self.current_state,
            completion_time=datetime.now(timezone.utc),
            fault_code="NONE",
        )

        # Simulated or hardware actuator feedback fault -> latch safely
        if inject_actuator_fault:
            self.latched_fault = True
            self.current_state = "LATCHED_FAULT"
            self.last_fault_code = "ACTUATOR_FEEDBACK_TIMEOUT"
            failed = FeedbackContract(
                command_id=cmd.command_id,
                status="REJECTED",
                measured_watts=measured_total_watts,
                observed_state="LATCHED_FAULT",
                completion_time=datetime.now(timezone.utc),
                fault_code="ACTUATOR_FEEDBACK_TIMEOUT",
            )
            self.command_cache[cmd.command_id] = failed
            return [accepted, failed]

        # Map executed setpoint back to observed state
        next_state = self.current_state
        for state_name, sp in self.STATE_SETPOINTS.items():
            if sp == cmd.setpoint and state_name != "LATCHED_FAULT":
                next_state = state_name
                break

        self.current_state = next_state

        # Stage B: COMPLETE after measured PWM settling
        completed = FeedbackContract(
            command_id=cmd.command_id,
            status="COMPLETE",
            measured_watts=measured_total_watts,
            observed_state=self.current_state,
            completion_time=datetime.now(timezone.utc),
            fault_code="NONE",
        )
        self.command_cache[cmd.command_id] = completed
        return [accepted, completed]

    def manual_reset(self) -> None:
        self.latched_fault = False
        self.last_fault_code = "NONE"
        self.current_state = "NORMAL_BALANCED"