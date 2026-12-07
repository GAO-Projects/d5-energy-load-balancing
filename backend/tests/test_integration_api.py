def test_health_endpoint(client):
    res = client.get("/api/health")
    assert res.status_code == 200


def test_csv_export_endpoint(client):
    res = client.get("/api/export/csv?limit=20")
    assert res.status_code == 200
    assert "text/csv" in res.headers.get("content-type", "")
    assert "decision_id" in res.text


def test_fault_and_replay_acceptance_endpoints(client):
    # Toggle disconnect on then off to leave station in a clean state
    on_res = client.post("/api/test/toggle-sensor-disconnect")
    assert on_res.status_code == 200

    off_res = client.post("/api/test/toggle-sensor-disconnect")
    assert off_res.status_code == 200

    replay_res = client.post("/api/test/replay-duplicate-command")
    assert replay_res.status_code == 200

    expired_res = client.post("/api/test/send-expired-command")
    assert expired_res.status_code == 200