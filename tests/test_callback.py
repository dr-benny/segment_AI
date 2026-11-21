import json
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from heat_pipeline import repositories
from heat_pipeline.api import routes as api_routes
from heat_pipeline.api.app import app
from heat_pipeline.repositories import InMemoryJobStore
from heat_pipeline.services import callback_service, jobs

client = TestClient(app, headers={"X-API-Key": "test-key"})


class _Server:
    """ThreadingHTTPServer บน 127.0.0.1 port สุ่ม — เก็บทุก request ที่รับไว้ใน `received`."""

    def __init__(self, status: int = 200) -> None:
        received = self.received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 — ชื่อ method กำหนดโดย BaseHTTPRequestHandler
                length = int(self.headers.get("Content-Length", 0))
                body = self.rfile.read(length)
                received.append({"headers": dict(self.headers), "body": json.loads(body)})
                self.send_response(status)
                self.end_headers()

            def log_message(self, fmt, *args) -> None:  # เงียบ — กัน stdout ท่วม
                pass

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self._httpd.server_port
        self.url = f"http://127.0.0.1:{self.port}/callback"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()


@pytest.fixture
def callback_server():
    server = _Server()
    yield server
    server.close()


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(repositories, "_job_store", InMemoryJobStore(ttl_s=60))
    monkeypatch.setattr(jobs, "PROGRESS_INTERVAL_S", 0)
    monkeypatch.setattr(
        api_routes, "CONFIG", replace(api_routes.CONFIG, callback_allowed_hosts=("127.0.0.1",))
    )
    monkeypatch.setattr(
        callback_service,
        "CONFIG",
        replace(callback_service.CONFIG, callback_allowed_hosts=("127.0.0.1",), callback_secret="shh", callback_max_retries=1),
    )
    monkeypatch.setattr(callback_service.time, "sleep", lambda s: None)  # ไม่ต้องรอ backoff จริงใน test


def wait_job(job_id, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError(job)


def _wait_for(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("timed out waiting for callback")


def test_callback_fires_on_succeeded(callback_server):
    job = jobs.submit("test", lambda progress: {"ok": True}, callback_url=callback_server.url)
    finished = wait_job(job["job_id"])
    assert finished["status"] == "succeeded"

    received = _wait_for(lambda: callback_server.received or None)
    assert len(received) == 1
    assert received[0]["body"] == {"job_id": job["job_id"], "status": "succeeded"}
    assert received[0]["headers"]["X-Callback-Secret"] == "shh"


def test_callback_fires_on_failed(callback_server):
    def boom(progress):
        raise RuntimeError("boom")

    job = jobs.submit("test", boom, callback_url=callback_server.url)
    finished = wait_job(job["job_id"])
    assert finished["status"] == "failed"

    received = _wait_for(lambda: callback_server.received or None)
    assert received[0]["body"] == {"job_id": job["job_id"], "status": "failed"}


def test_disallowed_callback_host_rejected_with_422(jpeg_bytes):
    r = client.post(
        "/segment",
        params={"callback_url": "http://evil.example.com/hook"},
        files=[("a", ("0001.jpg", jpeg_bytes(), "image/jpeg"))],
    )
    assert r.status_code == 422
    assert "evil.example.com" in r.json()["detail"]


def test_callback_failure_does_not_change_job_status():
    """ปลายทางไม่มีใครฟัง → callback ยิงไม่ติดแม้ retry แล้ว แต่ job ยัง succeeded ตามปกติ."""
    job = jobs.submit("test", lambda progress: {"ok": True}, callback_url="http://127.0.0.1:1/callback")
    finished = wait_job(job["job_id"])
    assert finished["status"] == "succeeded"
    assert finished["result"] == {"ok": True}


def test_request_without_callback_url_behaves_as_before(jpeg_bytes, monkeypatch):
    monkeypatch.setattr(jobs, "PROGRESS_INTERVAL_S", 0)
    r = client.post(
        "/segment",
        params={"use_ai": "false", "spacing_m": 10},
        files=[("a", ("0001.jpg", jpeg_bytes(), "image/jpeg"))],
    )
    assert r.status_code == 202
    job = wait_job(r.json()["job_id"])
    assert job["status"] == "succeeded"
