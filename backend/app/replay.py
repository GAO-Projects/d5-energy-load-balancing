from __future__ import annotations

import csv
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any, Callable


@dataclass
class ReplayFrame:
    step: int
    ch1_w: float
    ch2_w: float
    ch3_w: float
    hardware_limit_tripped: bool = False
    label: str = ""


BUILTIN_SCENARIOS: dict[str, list[ReplayFrame]] = {
    "balanced": [
        ReplayFrame(step=0, ch1_w=3.2, ch2_w=2.8, ch3_w=1.5, label="nominal"),
        ReplayFrame(step=1, ch1_w=3.4, ch2_w=2.9, ch3_w=1.6, label="nominal"),
        ReplayFrame(step=2, ch1_w=3.3, ch2_w=2.8, ch3_w=1.5, label="nominal"),
    ],
    "overload_shed": [
        ReplayFrame(step=0, ch1_w=4.5, ch2_w=4.5, ch3_w=6.0, label="peak_overload"),
        ReplayFrame(step=1, ch1_w=4.5, ch2_w=4.5, ch3_w=5.5, label="sustained_overload"),
        ReplayFrame(step=2, ch1_w=3.5, ch2_w=3.0, ch3_w=2.0, label="recovery"),
    ],
    "hw_limit": [
        ReplayFrame(step=0, ch1_w=4.0, ch2_w=3.0, ch3_w=2.0, label="pre_trip"),
        ReplayFrame(step=1, ch1_w=6.5, ch2_w=3.0, ch3_w=2.0, hardware_limit_tripped=True, label="trip"),
    ],
}


def load_frames_from_csv(csv_path: str | Path) -> list[ReplayFrame]:
    """
    Loads recorded telemetry frames from CSV with columns:
    ch1_w, ch2_w, ch3_w, optional hardware_limit_tripped, optional label.
    """
    path = Path(csv_path)
    frames: list[ReplayFrame] = []
    with path.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for idx, row in enumerate(reader):
            raw_trip = str(row.get("hardware_limit_tripped", "")).strip().lower()
            frames.append(
                ReplayFrame(
                    step=idx,
                    ch1_w=float(row.get("ch1_w", 0.0)),
                    ch2_w=float(row.get("ch2_w", 0.0)),
                    ch3_w=float(row.get("ch3_w", 0.0)),
                    hardware_limit_tripped=raw_trip in {"1", "true", "yes"},
                    label=str(row.get("label", "")),
                )
            )
    return frames


def run_replay(
    frames: list[ReplayFrame],
    handler: Callable[[ReplayFrame], dict[str, Any]],
) -> dict[str, Any]:
    """
    Deterministically replays a sequence of telemetry frames through a control handler
    and returns a structured summary report for acceptance verification.
    """
    results: list[dict[str, Any]] = []
    for frame in frames:
        outcome = handler(frame)
        results.append(
            {
                "frame": asdict(frame),
                "outcome": outcome,
            }
        )

    return {
        "total_frames": len(frames),
        "completed_frames": len(results),
        "results": results,
    }