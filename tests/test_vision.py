import asyncio
import json
from collections import Counter
from types import SimpleNamespace

import pandas as pd
import pytest

from heat_pipeline import repositories
from heat_pipeline.repositories import InMemoryFeatureCache
from heat_pipeline.services import vision_service as vision

FEAT = {"shade_ratio_visible": 0.5, "landmark_detected": "none"}


class FakeGemini:
    """แทน client.aio.models.generate_content — นับจำนวนครั้งที่ถูกเรียก และสั่งให้บางรูป fail ได้."""

    def __init__(self, fail: set[bytes] = frozenset(), delay: float = 0) -> None:
        self.calls: Counter[bytes] = Counter()
        self.fail = fail
        self.delay = delay
        self.active = 0
        self.max_active = 0
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._generate))

    async def _generate(self, model, contents, config):
        img = contents[0].inline_data.data
        self.calls[img] += 1
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.sleep(self.delay)
            if img in self.fail:
                raise ValueError("quota exceeded")
            return SimpleNamespace(text=json.dumps({**FEAT, "size": len(img)}))
        finally:
            self.active -= 1

    @property
    def total_calls(self) -> int:
        return sum(self.calls.values())


@pytest.fixture(autouse=True)
def fresh_cache(monkeypatch):
    cache = InMemoryFeatureCache(ttl_s=60, max_items=1000)
    monkeypatch.setattr(repositories, "_feature_cache", cache)
    return cache


@pytest.fixture
def images(jpeg_bytes):
    """route a: 3 รูปต่างกัน, route b: 2 รูป → (route, filename) -> (sha, resized)."""
    raw = {
        ("a", "0001.jpg"): jpeg_bytes(color=(10, 0, 0)),
        ("a", "0002.jpg"): jpeg_bytes(color=(20, 0, 0)),
        ("a", "0003.jpg"): jpeg_bytes(color=(30, 0, 0)),
        ("b", "0001.jpg"): jpeg_bytes(color=(40, 0, 0)),
        ("b", "0002.jpg"): jpeg_bytes(color=(50, 0, 0)),
    }
    return {ref: vision.prepare_image(data) for ref, data in raw.items()}


def run(images, gemini, **kw):
    return vision.extract_all(images, client=gemini, system_prompt="test prompt", retries=1, **kw)


def test_prepare_image_hashes_original_and_resizes(jpeg_bytes, monkeypatch):
    data = jpeg_bytes(size=(3000, 2000))
    sha, resized = vision.prepare_image(data)

    assert sha == repositories.image_sha256(data)
    from PIL import Image
    import io

    with Image.open(io.BytesIO(resized)) as img:
        assert max(img.size) == vision.CONFIG.vision_max_edge_px


def test_extracts_every_image(images):
    gemini = FakeGemini()

    features, failed, cached = run(images, gemini)

    assert set(features) == set(images)
    assert failed == {} and cached == set()
    assert gemini.total_calls == 5


def test_second_run_is_all_cache_hits_without_gemini(images, monkeypatch):
    run(images, FakeGemini())
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    # client=None + ไม่มี API key: ถ้าต้องเรียก Gemini จะ error — hit หมดจึงต้องไม่สร้าง client เลย
    features, failed, cached = vision.extract_all(images, system_prompt="test prompt")

    assert set(features) == set(images) == cached
    assert failed == {}


def test_same_image_in_two_routes_calls_gemini_once(jpeg_bytes):
    same = vision.prepare_image(jpeg_bytes(color=(1, 2, 3)))
    images = {("a", "0001.jpg"): same, ("b", "0007.jpg"): same}
    gemini = FakeGemini()

    features, _, _ = run(images, gemini)

    assert gemini.total_calls == 1
    assert features[("a", "0001.jpg")] == features[("b", "0007.jpg")]


def test_failing_image_is_reported_and_not_cached(images):
    bad = images[("a", "0002.jpg")][1]
    gemini = FakeGemini(fail={bad})

    features, failed, _ = run(images, gemini)

    assert set(failed) == {("a", "0002.jpg")}
    assert "quota exceeded" in failed[("a", "0002.jpg")]
    assert len(features) == 4

    retry = FakeGemini()
    run(images, retry)
    assert retry.calls == Counter({bad: 1})  # รอบสอง เรียกเฉพาะรูปที่ fail (ที่เหลือ hit cache)


def test_no_cache_reads_skip_cache_but_still_write(images, fresh_cache):
    run(images, FakeGemini())
    gemini = FakeGemini()

    _, _, cached = run(images, gemini, use_cache=False)

    assert gemini.total_calls == 5 and cached == set()


def test_prompt_change_misses_cache(images):
    run(images, FakeGemini())
    gemini = FakeGemini()

    vision.extract_all(images, client=gemini, system_prompt="edited prompt", retries=1)

    assert gemini.total_calls == 5


def test_progress_per_image_and_route(images):
    calls = []

    run(images, FakeGemini(), on_progress=lambda route, done, total: calls.append((route, done, total)))

    assert ("a", 0, 3) in calls and ("b", 0, 2) in calls  # ยอดรวมต่อ route ตั้งแต่เริ่ม
    assert [c for c in calls if c[0] == "a" and c[1] > 0] == [("a", 1, 3), ("a", 2, 3), ("a", 3, 3)]
    assert [c for c in calls if c[0] == "b" and c[1] > 0] == [("b", 1, 2), ("b", 2, 2)]


def test_one_semaphore_for_all_routes(images):
    gemini = FakeGemini(delay=0.02)

    run(images, gemini, concurrency=2)

    assert gemini.max_active == 2  # 2 route รวมกันไม่เกิน concurrency


def test_missing_api_key_raises_runtime_error(images, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        vision.extract_all(images, system_prompt="test prompt")


def test_merge_drops_failed_images_and_keeps_order_and_attrs():
    df = pd.DataFrame({"filename": ["0001.jpg", "0002.jpg", "0003.jpg"], "seq": [1, 2, 3]})
    df.attrs["order_source"] = "filename"

    out = vision.merge(df, {"0003.jpg": FEAT, "0001.jpg": FEAT})

    assert list(out["filename"]) == ["0001.jpg", "0003.jpg"]
    assert out["shade_ratio_visible"].tolist() == [0.5, 0.5]
    assert out.attrs["order_source"] == "filename"
