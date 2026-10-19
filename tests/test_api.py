from fastapi.testclient import TestClient

from heat_pipeline.api.app import app

client = TestClient(app, headers={"X-API-Key": "test-key"})


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_unknown_job_returns_404():
    assert client.get("/jobs/does-not-exist").status_code == 404
