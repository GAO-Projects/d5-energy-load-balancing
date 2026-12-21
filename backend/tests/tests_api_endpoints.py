from fastapi.testclient import TestClient

from app.main import app


def test_health_and_latest_telemetry():
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        h_body = health.json()
        assert h_body["status"] == "ok"
        assert "current_state" in h_body

        latest = client.get("/api/telemetry/latest")
        assert latest.status_code == 200
        l_body = latest.json()
        assert "channels" in l_body
        assert len(l_body["channels"]) == 3


def test_budget_bounds_validation():
    with TestClient(app) as client:
        ok_res = client.post("/api/control/budget", json={"budget_watts": 9.5})
        assert ok_res.status_code == 200
        assert ok_res.json()["budget_watts"] == 9.5

        low_res = client.post("/api/control/budget", json={"budget_watts": 0.5})
        assert low_res.status_code == 422

        high_res = client.post("/api/control/budget", json={"budget_watts": 25.0})
        assert high_res.status_code == 422


def test_telemetry_ingest_priority_shedding():
    with TestClient(app) as client:
        client.post("/api/control/reset")
        client.post("/api/control/budget", json={"budget_watts": 8.0})
        ingest = client.post(
            "/api/telemetry/ingest",
            json={"ch1_w": 4.5, "ch2_w": 4.5, "ch3_w": 6.0, "hardware_limit_tripped": False},
        )
        assert ingest.status_code == 200
        body = ingest.json()
        ch_map = {c["channel_id"]: c for c in body["channels"]}
        assert ch_map["node_5_ch1_essential"]["priority"] == 1
        assert ch_map["node_5_ch2_flexible"]["priority"] == 2
        assert ch_map["node_5_ch3_aux"]["priority"] == 3
        assert ch_map["node_5_ch3_aux"]["status"] in {"THROTTLED", "SHED"}


def test_diagnostics_and_fault_reset_lifecycle():
    with TestClient(app) as client:
        inj = client.post("/api/test/inject-actuator-fault")
        assert inj.status_code == 200
        assert inj.json()["latched_fault"] is True

        diag = client.get("/api/telemetry/diagnostics?limit=20")
        assert diag.status_code == 200
        assert diag.json()["count"] >= 1

        rst = client.post("/api/control/reset")
        assert rst.status_code == 200
        assert rst.json()["latched_fault"] is False