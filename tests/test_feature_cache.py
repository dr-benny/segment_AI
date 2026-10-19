import hashlib
import logging
import os
import uuid
from dataclasses import replace

import pytest
import redis

from heat_pipeline import repositories
from heat_pipeline.config import CONFIG
from heat_pipeline.repositories import (
    InMemoryFeatureCache,
    RedisFeatureCache,
    feature_key,
    image_sha256,
)

FEAT = {"shade_ratio_visible": 0.4, "landmark_detected": "none"}
KEY_ARGS = {"model": "gemini-2.5-flash", "prompt": "system prompt", "max_edge": 1568, "temperature": 0.1}


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakePipeline:
    def __init__(self, fake):
        self.fake, self.ops = fake, []

    def set(self, key, value, ex=None):
        self.ops.append((key, value, ex))

    def execute(self):
        for key, value, ex in self.ops:
            self.fake.data[key], self.fake.ttls[key] = value, ex


class FakeRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def mget(self, keys):
        return [self.data.get(k) for k in keys]

    def pipeline(self, transaction=True):
        return FakePipeline(self)


# ------------------------------------------------------------------ keys
def test_image_sha256():
    assert image_sha256(b"abc") == hashlib.sha256(b"abc").hexdigest()


def test_key_format():
    key = feature_key("deadbeef", **KEY_ARGS)
    assert key.startswith("feat:gemini-2.5-flash:")
    assert key.endswith(":deadbeef")
    assert len(key.split(":")[2]) == 12


@pytest.mark.parametrize(
    "change",
    [{"model": "gemini-2.5-pro"}, {"prompt": "edited prompt"}, {"max_edge": 1024}, {"temperature": 0.2}],
)
def test_any_setting_change_gives_a_different_key(change):
    assert feature_key("deadbeef", **{**KEY_ARGS, **change}) != feature_key("deadbeef", **KEY_ARGS)


def test_different_image_gives_a_different_key():
    assert feature_key(image_sha256(b"a"), **KEY_ARGS) != feature_key(image_sha256(b"b"), **KEY_ARGS)


# ------------------------------------------------------------------ memory
def test_memory_set_then_get():
    cache = InMemoryFeatureCache(ttl_s=60, max_items=10)
    cache.set_many({"k1": FEAT})

    assert cache.get_many(["k1", "unknown"]) == {"k1": FEAT}


def test_memory_returns_copies():
    cache = InMemoryFeatureCache(ttl_s=60, max_items=10)
    cache.set_many({"k1": FEAT})

    cache.get_many(["k1"])["k1"]["shade_ratio_visible"] = 0.99

    assert cache.get_many(["k1"])["k1"]["shade_ratio_visible"] == 0.4


def test_memory_entries_expire():
    clock = FakeClock()
    cache = InMemoryFeatureCache(ttl_s=604800, max_items=10, clock=clock)
    cache.set_many({"k1": FEAT})

    clock.now += 604799
    assert "k1" in cache.get_many(["k1"])
    clock.now += 2
    assert cache.get_many(["k1"]) == {}


def test_memory_evicts_least_recently_used():
    cache = InMemoryFeatureCache(ttl_s=60, max_items=2)
    cache.set_many({"a": FEAT, "b": FEAT})
    cache.get_many(["a"])  # a ถูกใช้ล่าสุด → b เก่าสุด

    cache.set_many({"c": FEAT})

    assert set(cache.get_many(["a", "b", "c"])) == {"a", "c"}


# ------------------------------------------------------------------ redis (fake client)
def test_redis_set_then_get_with_ttl():
    fake = FakeRedis()
    cache = RedisFeatureCache("redis://unused", ttl_s=604800, client=fake)

    cache.set_many({"feat:m:s:abc": FEAT})

    assert fake.ttls["feat:m:s:abc"] == 604800
    assert cache.get_many(["feat:m:s:abc", "feat:m:s:missing"]) == {"feat:m:s:abc": FEAT}


def test_redis_ignores_corrupt_entries():
    fake = FakeRedis()
    fake.data["bad"] = "{not json"
    cache = RedisFeatureCache("redis://unused", ttl_s=60, client=fake)

    assert cache.get_many(["bad"]) == {}


# ------------------------------------------------------------------ redis down (real client, nothing listening)
def test_redis_down_is_a_miss_and_never_raises(caplog):
    client = redis.Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2, decode_responses=True)
    cache = RedisFeatureCache("redis://127.0.0.1:1/0", ttl_s=60, client=client)

    with caplog.at_level(logging.WARNING):
        assert cache.get_many(["k1"]) == {}
        cache.set_many({"k1": FEAT})  # ต้องไม่ raise

    assert "read failed" in caplog.text and "write failed" in caplog.text


# ------------------------------------------------------------------ factory
@pytest.fixture
def fresh_factory(monkeypatch):
    monkeypatch.setattr(repositories, "_feature_cache", None)
    return monkeypatch


def test_factory_defaults_to_memory(fresh_factory):
    fresh_factory.setattr(repositories, "CONFIG", replace(CONFIG, redis_url=""))
    assert isinstance(repositories.get_feature_cache(), InMemoryFeatureCache)


def test_factory_uses_redis_when_url_set(fresh_factory):
    fresh_factory.setattr(repositories, "CONFIG", replace(CONFIG, redis_url="redis://localhost:6379/0"))
    cache = repositories.get_feature_cache()
    assert isinstance(cache, RedisFeatureCache)
    assert repositories.get_feature_cache() is cache


# ------------------------------------------------------------------ real Redis (optional)
@pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="ตั้ง REDIS_URL เพื่อทดสอบกับ Redis จริง")
def test_real_redis_roundtrip():
    client = redis.Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    cache = RedisFeatureCache(os.environ["REDIS_URL"], ttl_s=60, client=client)
    key = f"feat:test:{uuid.uuid4().hex[:8]}"
    try:
        cache.set_many({key: FEAT})
        assert cache.get_many([key]) == {key: FEAT}
        assert 0 < client.ttl(key) <= 60
    finally:
        client.delete(key)
