import asyncio
import json
from types import SimpleNamespace

import pytest

from heat_pipeline import repositories
from heat_pipeline.models import SegmentParams
from heat_pipeline.repositories import InMemoryFeatureCache
from heat_pipeline.services import analysis_service as analysis
from heat_pipeline.services import vision_service as vision
from heat_pipeline.services.analysis_service import RouteInput

FEAT = {
    "shade_ratio_visible": 0.5, "sky_view_factor_proxy": 0.3, "path_width_class": "medium",
    "boundary_type": "semi_open", "surface_type": "concrete", "drainage": "present",
    "land_use": "residential", "risk_pattern": "heat_dominant", "landmark_detected": "none",
    "obstruction": False, "greenery_level": 0.2,
}


class FakeGemini:
    def __init__(self, fail: set[bytes] = frozenset()) -> None:
        self.calls = 0
        self.fail = fail
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._generate))

    async def _generate(self, model, contents, config):
        self.calls += 1
        await asyncio.sleep(0)
        if contents[0].inline_data.data in self.fail:
            raise ValueError("quota exceeded")
        return SimpleNamespace(text=json.dumps(FEAT))


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    monkeypatch.setattr(repositories, "_feature_cache", InMemoryFeatureCache(ttl_s=60, max_items=1000))


@pytest.fixture
def gemini(monkeypatch):
    fake = FakeGemini()
    monkeypatch.setattr(vision, "_client", lambda: fake)
    return fake


@pytest.fixture
def make_route(jpeg_bytes):
    """route ที่ชื่อไฟล์ 0001.jpg… (ซ้ำกันข้าม route ได้) และพิกัดอยู่ใน manifest — ห่างกันรูปละ ~22 m."""

    def make(name: str, n: int, lat0: float, shade: int = 0) -> RouteInput:
        # สีห่างกันพอให้ JPEG ไม่ออกมาเป็น bytes เดียวกัน (ไม่งั้นถูก dedupe เป็นรูปเดียว)
        images = [(f"{i:04d}.jpg", jpeg_bytes(color=(shade, i * 15, 0))) for i in range(1, n + 1)]
        manifest = [{"file": f"{i:04d}.jpg", "lat": lat0 + i * 0.0002, "lng": 100.5} for i in range(1, n + 1)]
        return RouteInput(name, prepared(images), json.dumps(manifest))

    return make


def prepared(images):
    return [analysis.prepare_upload(name, data) for name, data in images]


def by_route(result):
    return {r["route"]: r for r in result["routes"]}


def test_two_routes_with_same_filenames_are_separate(make_route, gemini):
    result = analysis.analyze([make_route("sukhumvit", 10, 13.70, shade=10), make_route("silom", 6, 13.72, shade=20)])

    routes = by_route(result)
    assert result["n_routes"] == 2
    for name, n in [("sukhumvit", 10), ("silom", 6)]:
        route = routes[name]
        assert route["status"] == "ok"
        assert route["images"][0]["cum_distance_m"] == 0
        assert [img["filename"] for img in route["images"]] == [f"{i:04d}.jpg" for i in range(1, n + 1)]
        assert route["order_source"] == "manifest"
    assert routes["sukhumvit"]["total_distance_m"] > routes["silom"]["total_distance_m"]


def test_no_segment_spans_two_routes(make_route, gemini):
    result = analysis.analyze([make_route("a", 12, 13.70, shade=1), make_route("b", 12, 13.80, shade=2)])

    for route in result["routes"]:
        own = {img["filename"] for img in route["images"]}
        covered = [f for seg in route["segments"] for f in seg["filenames"]]
        assert set(covered) == own and len(covered) == len(own)  # ทุกรูปอยู่ segment เดียว ใน route ตัวเอง


def test_failed_route_does_not_affect_others(make_route, gemini, jpeg_bytes):
    no_gps = RouteInput("no_gps", prepared([(f"{i}.jpg", jpeg_bytes(color=(99, i * 40, 0))) for i in range(5)]))

    routes = by_route(analysis.analyze([no_gps, make_route("ok", 5, 13.70)]))

    assert routes["no_gps"]["status"] == "failed"
    assert "spacing_m" in routes["no_gps"]["error"]
    assert routes["ok"]["status"] == "ok" and routes["ok"]["segments"]


def test_resegment_same_params_gives_same_segments(make_route, gemini):
    result = analysis.analyze([make_route("a", 15, 13.70)])

    again = analysis.resegment(result["routes"], SegmentParams.from_config())

    assert again["routes"][0]["segments"] == result["routes"][0]["segments"]
    assert gemini.calls == 15  # resegment ไม่เรียก Gemini เพิ่ม


def test_resegment_with_new_params_changes_segments(make_route, gemini):
    result = analysis.analyze([make_route("a", 15, 13.70)])  # ~310 m

    finer = analysis.resegment(result["routes"], SegmentParams.from_config().with_overrides(max_segment_m=50))

    assert len(finer["routes"][0]["segments"]) > len(result["routes"][0]["segments"])
    assert finer["params"]["max_segment_m"] == 50


def test_use_ai_false_works_without_gemini(make_route, monkeypatch):
    def no_gemini():
        raise AssertionError("Gemini must not be called")

    monkeypatch.setattr(vision, "_client", no_gemini)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    route = analysis.analyze([make_route("a", 10, 13.70)], use_ai=False)["routes"][0]

    assert route["status"] == "ok"
    assert all(img["features"] is None for img in route["images"])
    assert route["segments"][0]["name"].endswith("_by_distance")


def test_failed_image_is_listed_and_left_out(make_route, monkeypatch):
    route = make_route("a", 6, 13.70)
    bad = route.images[2].resized
    monkeypatch.setattr(vision, "_client", lambda: FakeGemini(fail={bad}))
    monkeypatch.setattr(vision, "_extract_one_async", _no_retry(vision._extract_one_async))

    result = analysis.analyze([route])["routes"][0]

    assert result["status"] == "ok"
    assert [f["filename"] for f in result["failed_images"]] == ["0003.jpg"]
    assert "0003.jpg" not in {img["filename"] for img in result["images"]}
    assert result["n_images"] == 6 and len(result["images"]) == 5


def test_all_images_failing_marks_route_failed(make_route, monkeypatch):
    route = make_route("a", 3, 13.70)
    every = {img.resized for img in route.images}
    monkeypatch.setattr(vision, "_client", lambda: FakeGemini(fail=every))
    monkeypatch.setattr(vision, "_extract_one_async", _no_retry(vision._extract_one_async))

    result = analysis.analyze([route])["routes"][0]

    assert result["status"] == "failed"
    assert len(result["failed_images"]) == 3


def test_cache_hits_are_counted(make_route, gemini):
    analysis.analyze([make_route("a", 5, 13.70)])

    again = analysis.analyze([make_route("a", 5, 13.70)])["routes"][0]

    assert again["n_cache_hits"] == 5 and gemini.calls == 5


def test_result_is_strict_json(make_route, gemini):
    result = analysis.analyze([make_route("a", 8, 13.70)])

    json.dumps(result, allow_nan=False)  # ไม่มี NaN / NaT / numpy หลุดออกไป
    route = result["routes"][0]
    assert route["images"][0]["time_gap_s"] is None
    assert isinstance(route["segments"][0]["reason_text"], str)
    assert route["segments"][0]["name"] in route["segments"][0]["reason_text"]


def test_progress_is_reported_per_route(make_route, gemini):
    calls = []

    analysis.analyze(
        [make_route("a", 3, 13.70, shade=1), make_route("b", 2, 13.80, shade=2)],
        on_progress=lambda route, done, total: calls.append((route, done, total)),
    )

    assert ("a", 3, 3) in calls and ("b", 2, 2) in calls


def _no_retry(fn):
    async def wrapper(client, img, name, sem, system_prompt, retries=4):
        return await fn(client, img, name, sem, system_prompt, retries=1)

    return wrapper
