from app.hal.preflight import check_serial_port, run_hil_preflight
from app.hal.serial_driver import MosfetSerialDriver, clamp_and_guard_duty
from app.replay import BUILTIN_SCENARIOS, run_replay


def test_ch2_deadband_and_clamping():
    assert clamp_and_guard_duty("node_5_ch1_essential", 120.0) == 100.0
    assert clamp_and_guard_duty("node_5_ch1_essential", -5.0) == 0.0
    # Unstable <25% duty on Ch 2 must shed cleanly to 0%
    assert clamp_and_guard_duty("node_5_ch2_flexible", 18.0) == 0.0
    assert clamp_and_guard_duty("node_5_ch2_flexible", 25.0) == 25.0
    assert clamp_and_guard_duty("node_5_ch3_aux", 18.0) == 18.0


def test_serial_driver_synthetic_mode():
    driver = MosfetSerialDriver(port=None, dry_run=True)
    assert driver.mode == "SYNTHETIC"
    assert driver.connect() is True

    results = driver.apply_setpoints(
        {
            "node_5_ch1_essential": 100.0,
            "node_5_ch2_flexible": 20.0,
            "node_5_ch3_aux": 50.0,
        }
    )
    by_ch = {r["channel_id"]: r for r in results}
    assert by_ch["node_5_ch1_essential"]["applied_duty_pct"] == 100.0
    assert by_ch["node_5_ch2_flexible"]["applied_duty_pct"] == 0.0
    assert by_ch["node_5_ch3_aux"]["applied_duty_pct"] == 50.0
    assert all(r["ok"] is True and r["mode"] == "SYNTHETIC" for r in results)


def test_preflight_structure():
    res = check_serial_port(None)
    assert res.ok is False

    report = run_hil_preflight()
    assert "ready_for_hardware" in report
    assert report["recommended_mode"] in {"HARDWARE", "SYNTHETIC"}
    assert len(report["checks"]) == 3


def test_builtin_replay_runner():
    frames = BUILTIN_SCENARIOS["overload_shed"]
    summary = run_replay(
        frames,
        lambda f: {"total_w": round(f.ch1_w + f.ch2_w + f.ch3_w, 2), "trip": f.hardware_limit_tripped},
    )
    assert summary["total_frames"] == 3
    assert summary["completed_frames"] == 3
    assert summary["results"][0]["outcome"]["total_w"] == 15.0