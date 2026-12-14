from __future__ import annotations

from dataclasses import dataclass


@dataclass
class ChannelAllocation:
    channel_id: str
    priority: int
    requested_w: float
    allocated_w: float
    duty_pct: float
    status: str  # "FULL" | "THROTTLED" | "SHED" | "FAULT_LOCKED"


@dataclass
class OptimizationDecision:
    target_state: str
    reason_code: str
    budget_watts: float
    effective_budget_watts: float
    allocated_total_w: float
    shed_watts: float
    ch1: ChannelAllocation
    ch2: ChannelAllocation
    ch3: ChannelAllocation
    setpoints: dict[str, float]


class PriorityLoadOptimizer:
    """
    Enforces D5 priority encoding rules:
      - Priority 1 (Ch 1 Essential Fan): 100% duty unless hardware limit tripped.
      - Priority 2 (Ch 2 Flexible Fan): Preserved ahead of LED; excludes unstable <25% duty (sheds to 0% if below minimum).
      - Priority 3 (Ch 3 LED Strip): Dimmed or shed first to stay within budget.
    """

    def __init__(
        self,
        ch1_nominal_w: float = 4.5,
        ch2_nominal_w: float = 4.5,
        ch3_nominal_w: float = 6.0,
        ch2_min_duty_pct: float = 25.0,
        policy_version: str = "d5_priority_v1",
    ) -> None:
        self.ch1_nominal_w = max(0.1, float(ch1_nominal_w))
        self.ch2_nominal_w = max(0.1, float(ch2_nominal_w))
        self.ch3_nominal_w = max(0.1, float(ch3_nominal_w))
        self.ch2_min_duty_pct = min(100.0, max(0.0, float(ch2_min_duty_pct)))
        self.policy_version = policy_version

    def optimize(
        self,
        budget_watts: float,
        ch1_w: float,
        ch2_w: float,
        ch3_w: float,
        latched_fault: bool = False,
        stale_telemetry: bool = False,
        hardware_limit_tripped: bool = False,
        margin_w: float = 0.0,
    ) -> OptimizationDecision:
        budget = max(0.0, float(budget_watts))
        effective_budget = max(0.0, budget - max(0.0, float(margin_w)))

        req_ch1 = max(0.0, float(ch1_w))
        req_ch2 = max(0.0, float(ch2_w))
        req_ch3 = max(0.0, float(ch3_w))
        total_requested = req_ch1 + req_ch2 + req_ch3

        if latched_fault:
            ch1 = ChannelAllocation("node_5_ch1_essential", 1, req_ch1, 0.0, 0.0, "FAULT_LOCKED")
            ch2 = ChannelAllocation("node_5_ch2_flexible", 2, req_ch2, 0.0, 0.0, "FAULT_LOCKED")
            ch3 = ChannelAllocation("node_5_ch3_aux", 3, req_ch3, 0.0, 0.0, "FAULT_LOCKED")
            return OptimizationDecision(
                target_state="LATCHED_FAULT",
                reason_code="ACTUATOR_FAULT_LATCHED",
                budget_watts=budget,
                effective_budget_watts=effective_budget,
                allocated_total_w=0.0,
                shed_watts=round(total_requested, 3),
                ch1=ch1,
                ch2=ch2,
                ch3=ch3,
                setpoints={"ch1_duty": 0.0, "ch2_duty": 0.0, "ch3_duty": 0.0},
            )

        if stale_telemetry:
            # Safe shed of non-essential loads while keeping essential fan if safe and non-tripped
            ch1_cap = 0.0 if hardware_limit_tripped else min(req_ch1 if req_ch1 > 0 else self.ch1_nominal_w, self.ch1_nominal_w)
            ch1_alloc = round(min(effective_budget, ch1_cap), 3)
            ch1_duty = 100.0 if ch1_alloc >= self.ch1_nominal_w * 0.95 else round((ch1_alloc / self.ch1_nominal_w) * 100.0, 1)
            ch1 = ChannelAllocation(
                "node_5_ch1_essential",
                1,
                req_ch1,
                ch1_alloc,
                ch1_duty,
                "FAULT_LOCKED" if hardware_limit_tripped else ("FULL" if ch1_duty >= 99.0 else "THROTTLED"),
            )
            ch2 = ChannelAllocation("node_5_ch2_flexible", 2, req_ch2, 0.0, 0.0, "SHED")
            ch3 = ChannelAllocation("node_5_ch3_aux", 3, req_ch3, 0.0, 0.0, "SHED")
            allocated = round(ch1_alloc, 3)
            return OptimizationDecision(
                target_state="STALE_SAFE_SHED",
                reason_code="TELEMETRY_STALE_SAFE_SHED",
                budget_watts=budget,
                effective_budget_watts=effective_budget,
                allocated_total_w=allocated,
                shed_watts=round(max(0.0, total_requested - allocated), 3),
                ch1=ch1,
                ch2=ch2,
                ch3=ch3,
                setpoints={"ch1_duty": ch1_duty, "ch2_duty": 0.0, "ch3_duty": 0.0},
            )

        remaining = effective_budget
        reasons: list[str] = []

        # Priority 1: Ch 1 Essential Fan -> 100% unless hardware limit tripped
        if hardware_limit_tripped:
            ch1_alloc = 0.0
            ch1_duty = 0.0
            ch1_status = "FAULT_LOCKED"
            reasons.append("CH1_HW_LIMIT_TRIP")
        else:
            desired_ch1 = max(req_ch1, self.ch1_nominal_w) if req_ch1 > 0 else self.ch1_nominal_w
            ch1_alloc = round(min(remaining, desired_ch1), 3)
            remaining = round(max(0.0, remaining - ch1_alloc), 3)
            ch1_duty = round(min(100.0, (ch1_alloc / self.ch1_nominal_w) * 100.0), 1)
            if ch1_duty >= 99.5:
                ch1_duty = 100.0
                ch1_status = "FULL"
            else:
                ch1_status = "THROTTLED"
                reasons.append("CH1_BUDGET_THROTTLED")

        # Priority 2: Ch 2 Flexible Fan -> ahead of LED; excludes unstable <25% PWM duty cycles
        min_ch2_w = (self.ch2_min_duty_pct / 100.0) * self.ch2_nominal_w
        desired_ch2 = req_ch2 if req_ch2 > 0 else min_ch2_w
        if remaining < min_ch2_w or desired_ch2 < min_ch2_w:
            ch2_alloc = 0.0
            ch2_duty = 0.0
            ch2_status = "SHED"
            reasons.append("CH2_BELOW_MIN_DUTY_SHED")
        else:
            ch2_cap = min(remaining, max(desired_ch2, min_ch2_w), self.ch2_nominal_w)
            duty_candidate = (ch2_cap / self.ch2_nominal_w) * 100.0
            if duty_candidate < self.ch2_min_duty_pct:
                ch2_alloc = 0.0
                ch2_duty = 0.0
                ch2_status = "SHED"
                reasons.append("CH2_BELOW_MIN_DUTY_SHED")
            else:
                ch2_alloc = round(ch2_cap, 3)
                remaining = round(max(0.0, remaining - ch2_alloc), 3)
                ch2_duty = round(min(100.0, duty_candidate), 1)
                ch2_status = "FULL" if ch2_duty >= 99.5 else "THROTTLED"
                if ch2_status == "THROTTLED":
                    reasons.append("CH2_PROPORTIONAL_THROTTLE")

        # Priority 3: Ch 3 LED Strip -> dimmed or shed first to stay within budget
        desired_ch3 = min(req_ch3 if req_ch3 > 0 else self.ch3_nominal_w, self.ch3_nominal_w)
        if remaining <= 0.05 or desired_ch3 <= 0.0:
            ch3_alloc = 0.0
            ch3_duty = 0.0
            ch3_status = "SHED"
            if req_ch3 > 0:
                reasons.append("CH3_LED_SHED")
        else:
            ch3_alloc = round(min(remaining, desired_ch3), 3)
            remaining = round(max(0.0, remaining - ch3_alloc), 3)
            ch3_duty = round(min(100.0, (ch3_alloc / self.ch3_nominal_w) * 100.0), 1)
            if ch3_alloc + 1e-6 < desired_ch3:
                ch3_status = "THROTTLED"
                reasons.append("CH3_LED_DIMMED")
            else:
                ch3_status = "FULL"

        allocated_total = round(ch1_alloc + ch2_alloc + ch3_alloc, 3)
        shed_total = round(max(0.0, total_requested - allocated_total), 3)

        if ch3_status == "SHED" and req_ch3 > 0:
            target_state = "SHED_AUX_LED"
        elif ch2_status == "SHED" or ch3_status == "THROTTLED" or ch2_status == "THROTTLED":
            target_state = "CONSTRAINED_BALANCE"
        else:
            target_state = "NORMAL_BALANCED"

        reason_code = ",".join(reasons) if reasons else "WITHIN_BUDGET_OPTIMAL"

        return OptimizationDecision(
            target_state=target_state,
            reason_code=reason_code,
            budget_watts=budget,
            effective_budget_watts=effective_budget,
            allocated_total_w=allocated_total,
            shed_watts=shed_total,
            ch1=ChannelAllocation("node_5_ch1_essential", 1, req_ch1, ch1_alloc, ch1_duty, ch1_status),
            ch2=ChannelAllocation("node_5_ch2_flexible", 2, req_ch2, ch2_alloc, ch2_duty, ch2_status),
            ch3=ChannelAllocation("node_5_ch3_aux", 3, req_ch3, ch3_alloc, ch3_duty, ch3_status),
            setpoints={
                "ch1_duty": ch1_duty,
                "ch2_duty": ch2_duty,
                "ch3_duty": ch3_duty,
            },
        )