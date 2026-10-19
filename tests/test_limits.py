import hashlib
import io
import json
import threading
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from heat_pipeline import repositories
from heat_pipeline.api import routes as api_routes
from heat_pipeline.api.app import app
from heat_pipeline.repositories import InMemoryFeatureCache, InMemoryJobStore
from heat_pipeline.services import analysis_service, jobs
from heat_pipeline.services.analysis_service import PreparedImage

client = TestClient(app, headers={"X-API-Key": "test-key"})


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(repositories, "_job_store", InMemoryJobStore(ttl_s=60))
    monkeypatch.setattr(repositories, "_feature_cache", InMemoryFeatureCache(ttl_s=60, max_items=1000))


def files_for(name, n, jpeg_bytes, lat0=13.70):
    raw = [jpeg_bytes(color=(i * 12 % 256, 0, 0)) for i in range(1, n + 1)]
    manifest = [{"file": f"{i:04d}.jpg", "lat": lat0 + i * 0.0002, "lng": 100.5} for i in range(1, n + 1)]
    files = [(name, (f"{i:04d}.jpg", data, "image/jpeg")) for i, data in enumerate(raw, 1)]
    files.append((f"{name}.manifest", ("manifest.json", json.dumps(manifest).encode(), "application/json")))
    return files


def wait_job(job_id, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in ("succeeded", "failed"):
            return job
        time.sleep(0.02)
    raise AssertionError(job)


def set_limit(monkeypatch, module, **values):
    monkeypatch.setattr(module, "CONFIG", replace(module.CONFIG, **values))


# ------------------------------------------------------------------ size limits
def test_file_over_max_image_mb_is_413_with_its_name(jpeg_bytes, monkeypatch):
    set_limit(monkeypatch, api_routes, max_image_mb=0.0001)  # ~100 bytes

    r = client.post("/segment", files=[("a", ("0001.jpg", jpeg_bytes(), "image/jpeg"))])

    assert r.status_code == 413
    assert "a/0001.jpg" in r.json()["detail"]


def test_request_over_max_request_mb_is_413_without_reading_the_body(jpeg_bytes, monkeypatch):
    set_limit(monkeypatch, api_routes, max_request_mb=0.0001)

    async def must_not_read(request):
        raise AssertionError("body must not be parsed")

    monkeypatch.setattr(api_routes, "_read_routes", must_not_read)

    r = client.post("/segment", files=[("a", ("0001.jpg", jpeg_bytes(), "image/jpeg"))])

    assert r.status_code == 413 and "MB" in r.json()["detail"]


def test_missing_content_length_is_411():
    def chunked():  # generator body → httpx ส่งแบบ chunked ไม่มี Content-Length
        yield b"--x\r\n"

    r = client.post("/segment", content=chunked(), headers={"content-type": "multipart/form-data; boundary=x"})

    assert r.status_code == 411


# ------------------------------------------------------------------ memory
def test_job_only_holds_resized_images(jpeg_bytes, monkeypatch):
    big = jpeg_bytes(size=(3000, 2000))
    captured = {}

    def fake_analyze(routes, **kwargs):
        captured["routes"] = routes
        return {"n_routes": len(routes), "params": {}, "warnings": [], "routes": []}

    monkeypatch.setattr(analysis_service, "analyze", fake_analyze)

    wait_job(client.post("/segment", files=[("a", ("0001.jpg", big, "image/jpeg"))]).json()["job_id"])

    (route,) = captured["routes"]
    (img,) = route.images
    assert isinstance(img, PreparedImage)
    assert {f for f in PreparedImage.__dataclass_fields__} == {"filename", "exif", "sha256", "resized"}
    assert img.sha256 == hashlib.sha256(big).hexdigest()
    with Image.open(io.BytesIO(img.resized)) as resized:
        assert max(resized.size) == api_routes.CONFIG.vision_max_edge_px
    assert len(img.resized) < len(big)


def test_unreadable_image_is_skipped_with_a_warning(jpeg_bytes):
    files = files_for("a", 4, jpeg_bytes) + [("a", ("0099.jpg", b"definitely not a jpeg", "image/jpeg"))]

    route = wait_job(client.post("/segment", params={"use_ai": "false"}, files=files).json()["job_id"])["result"]["routes"][0]

    assert route["status"] == "ok"
    assert len(route["images"]) == 4
    assert any("0099.jpg" in w and "อ่านรูปไม่ได้" in w for w in route["warnings"])


def test_upload_order_survives_batching(jpeg_bytes):
    names = [f"{i}.jpg" for i in (20, 3, 17, 1, 9, 12, 5, 8, 19, 2, 14, 7, 11, 4, 16, 6, 13, 10, 18, 15)]  # > 2 ชุด
    files = [("r", (n, jpeg_bytes(color=(i * 12, 0, 0)), "image/jpeg")) for i, n in enumerate(names)]

    route = wait_job(
        client.post("/segment", params={"use_ai": "false", "order": "upload", "spacing_m": 5}, files=files).json()["job_id"]
    )["result"]["routes"][0]

    assert [img["filename"] for img in route["images"]] == names


# ------------------------------------------------------------------ job queue
def test_full_queue_is_429_with_retry_after_and_recovers(jpeg_bytes, monkeypatch):
    set_limit(monkeypatch, jobs, max_queued_jobs=1)
    gate = threading.Event()

    def slow_analyze(routes, **kwargs):
        gate.wait(5)
        return {"n_routes": 0, "params": {}, "warnings": [], "routes": []}

    monkeypatch.setattr(analysis_service, "analyze", slow_analyze)
    files = [("a", ("0001.jpg", jpeg_bytes(), "image/jpeg"))]

    first = client.post("/segment", files=files)
    full = client.post("/segment", files=files)

    assert first.status_code == 202
    assert full.status_code == 429
    assert full.headers["retry-after"] == str(jobs.RETRY_AFTER_S)
    gate.set()
    wait_job(first.json()["job_id"])
    assert client.post("/segment", files=files).status_code == 202


def test_failed_job_frees_its_queue_slot(monkeypatch):
    set_limit(monkeypatch, jobs, max_queued_jobs=1)

    def boom(progress):
        raise RuntimeError("boom")

    job = jobs.submit("test", boom)
    deadline = time.monotonic() + 5
    while jobs.get(job["job_id"])["status"] != "failed" and time.monotonic() < deadline:
        time.sleep(0.01)

    jobs.submit("test", lambda progress: None)  # ต้องไม่ raise JobQueueFull


def test_queue_slot_released_when_store_write_fails(monkeypatch):
    set_limit(monkeypatch, jobs, max_queued_jobs=1)

    class BrokenStore(InMemoryJobStore):
        def put(self, job):
            raise repositories.JobStoreUnavailable("down")

    monkeypatch.setattr(repositories, "_job_store", BrokenStore(ttl_s=60))
    with pytest.raises(repositories.JobStoreUnavailable):
        jobs.submit("test", lambda progress: None)

    monkeypatch.setattr(repositories, "_job_store", InMemoryJobStore(ttl_s=60))
    jobs.submit("test", lambda progress: None)  # ช่องคิวต้องว่างแล้ว
