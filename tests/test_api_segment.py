import asyncio
import json
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from heat_pipeline import repositories
from heat_pipeline.api import routes as api_routes
from heat_pipeline.api.app import app
from heat_pipeline.repositories import InMemoryFeatureCache, InMemoryJobStore, JobStoreUnavailable
from heat_pipeline.services import jobs
from heat_pipeline.services import vision_service as vision

client = TestClient(app, headers={"X-API-Key": "test-key"})

FEAT = {
    "shade_ratio_visible": 0.5, "sky_view_factor_proxy": 0.3, "path_width_class": "medium",
    "boundary_type": "semi_open", "surface_type": "concrete", "drainage": "present",
    "land_use": "residential", "risk_pattern": "heat_dominant", "landmark_detected": "none",
    "obstruction": False, "greenery_level": 0.2,
}


class FakeGemini:
    """features ต่อรูปมาจาก `by_image` (resized bytes → dict); `gate` ใช้หยุดรูปที่ 2 ไว้กลางทาง."""

    def __init__(self, by_image=None, gate: threading.Event | None = None) -> None:
        self.calls = 0
        self.by_image = by_image or {}
        self.gate = gate
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._generate))

    async def _generate(self, model, contents, config):
        self.calls += 1
        if self.gate is not None and self.calls == 2:
            await asyncio.to_thread(self.gate.wait, 5)
        img = contents[0].inline_data.data
        return SimpleNamespace(text=json.dumps({**FEAT, **self.by_image.get(img, {})}))


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    monkeypatch.setattr(repositories, "_job_store", InMemoryJobStore(ttl_s=60))
    monkeypatch.setattr(repositories, "_feature_cache", InMemoryFeatureCache(ttl_s=60, max_items=1000))
    monkeypatch.setattr(jobs, "PROGRESS_INTERVAL_S", 0)


def route_files(name, n, lat0, jpeg_bytes, shade=0, step=0.0002):
    """(files สำหรับ multipart, raw bytes) — ชื่อไฟล์ 0001.jpg… พิกัดอยู่ใน manifest."""
    raw = [jpeg_bytes(color=(shade, i * 15, 0)) for i in range(1, n + 1)]
    manifest = [{"file": f"{i:04d}.jpg", "lat": lat0 + i * step, "lng": 100.5} for i in range(1, n + 1)]
    files = [(name, (f"{i:04d}.jpg", data, "image/jpeg")) for i, data in enumerate(raw, 1)]
    files.append((f"{name}.manifest", ("manifest.json", json.dumps(manifest).encode(), "application/json")))
    return files, raw


def wait_job(job_id, until=lambda j: j["status"] in ("succeeded", "failed"), timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if until(job):
            return job
        time.sleep(0.02)
    raise AssertionError(f"job did not reach the expected state: {job}")


def submit(files, **query):
    r = client.post("/segment", params=query, files=files)
    assert r.status_code == 202, r.text
    assert r.json()["poll"] == f"/jobs/{r.json()['job_id']}"
    return r.json()["job_id"]


# ------------------------------------------------------------------ happy path
def test_two_routes_same_filenames_without_ai(jpeg_bytes, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(vision, "_client", lambda: pytest.fail("Gemini must not be called"))
    a, _ = route_files("sukhumvit", 8, 13.70, jpeg_bytes, shade=1)
    b, _ = route_files("silom", 5, 13.80, jpeg_bytes, shade=2)

    job = wait_job(submit(a + b, use_ai="false"))

    assert job["status"] == "succeeded"
    result = job["result"]
    assert [r["route"] for r in result["routes"]] == ["sukhumvit", "silom"]
    for route, n in zip(result["routes"], (8, 5)):
        assert route["status"] == "ok"
        assert route["images"][0]["cum_distance_m"] == 0
        assert len(route["images"]) == n
    assert not (tmp_path / ".cache").exists()  # ไม่มีรูปถูกเขียนลง disk


def test_progress_by_route_changes_while_running(jpeg_bytes, monkeypatch):
    gate = threading.Event()
    fake = FakeGemini(gate=gate)
    monkeypatch.setattr(vision, "_client", lambda: fake)
    files, _ = route_files("a", 3, 13.70, jpeg_bytes)

    job_id = submit(files, concurrency=1)
    running = wait_job(job_id, until=lambda j: j["progress"]["by_route"].get("a", {}).get("done") == 1)

    assert running["status"] == "running"
    assert running["progress"]["by_route"]["a"] == {"done": 1, "total": 3}
    gate.set()
    done = wait_job(job_id)
    assert done["progress"]["by_route"]["a"] == {"done": 3, "total": 3}


def test_from_features_with_lower_min_length_gives_finer_segments(jpeg_bytes, monkeypatch):
    # รูปห่างกัน ~11 m, landmark ทุกรูปคู่ (สลับชนิด) → min 20 m ตัดได้ทุก 2 landmark, min 10 m ตัดได้ทุก landmark
    files, raw = route_files("a", 12, 13.70, jpeg_bytes, step=0.0001)
    marks = ["intersection", "bridge"]
    by_image = {
        vision.prepare_image(data)[1]: {"landmark_detected": marks[(i // 2) % 2] if i % 2 == 0 else "none"}
        for i, data in enumerate(raw)
    }
    fake = FakeGemini(by_image=by_image)
    monkeypatch.setattr(vision, "_client", lambda: fake)
    result = wait_job(submit(files))["result"]
    calls_after_job = fake.calls

    r = client.post("/segment/from-features", json={"params": {"min_segment_m": 10}, "routes": result["routes"]})

    assert r.status_code == 200, r.text
    finer = r.json()
    assert finer["params"]["min_segment_m"] == 10
    assert len(finer["routes"][0]["segments"]) > len(result["routes"][0]["segments"])
    assert fake.calls == calls_after_job  # ไม่เรียก Gemini


def test_from_features_same_params_is_identical(jpeg_bytes, monkeypatch):
    monkeypatch.setattr(vision, "_client", lambda: FakeGemini())
    files, _ = route_files("a", 10, 13.70, jpeg_bytes)
    result = wait_job(submit(files))["result"]

    r = client.post("/segment/from-features", json={"routes": result["routes"]})

    assert r.json()["routes"][0]["segments"] == result["routes"][0]["segments"]


# ------------------------------------------------------------------ warnings
def test_skipped_files_and_orphan_manifest_are_warned(jpeg_bytes, monkeypatch):
    monkeypatch.setattr(vision, "_client", lambda: FakeGemini())
    files, raw = route_files("a", 3, 13.70, jpeg_bytes)
    files += [
        ("a", ("notes.txt", b"hello", "text/plain")),
        ("a", ("0001.jpg", raw[0], "image/jpeg")),  # ชื่อซ้ำใน route
        ("ghost.manifest", ("manifest.json", b"[]", "application/json")),
    ]

    result = wait_job(submit(files))["result"]

    route_warnings = " | ".join(result["routes"][0]["warnings"])
    assert "notes.txt" in route_warnings and "ชื่อไฟล์ซ้ำ" in route_warnings
    assert any("ghost.manifest" in w for w in result["warnings"])
    assert len(result["routes"][0]["images"]) == 3


def test_route_without_coordinates_fails_alone(jpeg_bytes, monkeypatch):
    monkeypatch.setattr(vision, "_client", lambda: FakeGemini())
    ok, _ = route_files("ok", 4, 13.70, jpeg_bytes)
    no_gps = [("nogps", (f"{i}.jpg", jpeg_bytes(color=(200, i * 20, 0)), "image/jpeg")) for i in range(4)]

    routes = {r["route"]: r for r in wait_job(submit(ok + no_gps))["result"]["routes"]}

    assert routes["nogps"]["status"] == "failed" and "spacing_m" in routes["nogps"]["error"]
    assert routes["ok"]["status"] == "ok"


def test_spacing_m_and_order_are_passed_through(jpeg_bytes):
    files = [("r", (name, jpeg_bytes(color=(i * 30, 0, 0)), "image/jpeg")) for i, name in enumerate(["10.jpg", "1.jpg", "2.jpg"])]

    route = wait_job(submit(files, use_ai="false", spacing_m=15, order="upload"))["result"]["routes"][0]

    assert [img["filename"] for img in route["images"]] == ["10.jpg", "1.jpg", "2.jpg"]
    assert [img["cum_distance_m"] for img in route["images"]] == [0, 15, 30]
    assert route["order_source"] == "upload"


# ------------------------------------------------------------------ errors
def test_bad_route_name_is_400(jpeg_bytes):
    r = client.post("/segment", files=[("bad name!", ("0001.jpg", jpeg_bytes(), "image/jpeg"))])
    assert r.status_code == 400 and "route" in r.json()["detail"]


def test_no_images_is_400():
    r = client.post("/segment", files=[("a", ("notes.txt", b"x", "text/plain"))])
    assert r.status_code == 400


@pytest.mark.parametrize("limits, n_routes, n_images", [({"max_images": 2}, 1, 3), ({"max_routes": 1}, 2, 1)])
def test_too_many_images_or_routes_is_413(jpeg_bytes, monkeypatch, limits, n_routes, n_images):
    monkeypatch.setattr(api_routes, "CONFIG", replace(api_routes.CONFIG, **limits))
    files = [
        (f"r{r}", (f"{i:04d}.jpg", jpeg_bytes(color=(r * 50, i * 20, 0)), "image/jpeg"))
        for r in range(n_routes)
        for i in range(n_images)
    ]

    assert client.post("/segment", files=files).status_code == 413


@pytest.mark.parametrize(
    "query",
    [{"min_segment_m": 200, "max_segment_m": 100}, {"segment_signal_min": 0}, {"concurrency": 0}, {"order": "random"}, {"spacing_m": -1}],
)
def test_invalid_query_is_422(jpeg_bytes, query):
    r = client.post("/segment", params=query, files=[("a", ("0001.jpg", jpeg_bytes(), "image/jpeg"))])
    assert r.status_code == 422


def test_invalid_params_in_from_features_is_422():
    r = client.post("/segment/from-features", json={"params": {"min_segment_m": 500}, "routes": []})
    assert r.status_code == 422


def test_unknown_job_is_404():
    assert client.get("/jobs/nope").status_code == 404


def test_job_store_unavailable_is_503(jpeg_bytes, monkeypatch):
    class DownStore:
        def get(self, job_id):
            raise JobStoreUnavailable("redis down")

        put = update = get

    monkeypatch.setattr(repositories, "_job_store", DownStore())

    assert client.get("/jobs/abc").status_code == 503
    files, _ = route_files("a", 2, 13.70, jpeg_bytes)
    assert client.post("/segment", files=files).status_code == 503
