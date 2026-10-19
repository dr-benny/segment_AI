import os
import uuid
from dataclasses import replace

import pytest

from heat_pipeline import repositories
from heat_pipeline.config import CONFIG
from heat_pipeline.repositories import InMemoryJobStore, RedisJobStore


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeRedis:
    """แค่ get / set(ex) / ttl พอสำหรับ RedisJobStore — เช็คชื่อ key กับ TTL โดยไม่ต้องมี Redis จริง."""

    def __init__(self) -> None:
        self.data: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.data[key] = value
        self.ttls[key] = ex

    def ttl(self, key):
        return self.ttls.get(key, -2)


def _job(job_id="abc"):
    return {"job_id": job_id, "status": "queued", "progress": {"done": 0, "total": 0, "by_route": {}}}


# ------------------------------------------------------------------ memory
def test_memory_put_get_update():
    store = InMemoryJobStore(ttl_s=60)
    store.put(_job())

    updated = store.update("abc", status="running")

    assert updated["status"] == "running"
    assert store.get("abc")["status"] == "running"
    assert store.update("missing", status="x") is None
    assert store.get("missing") is None


def test_memory_returns_copies():
    store = InMemoryJobStore(ttl_s=60)
    store.put(_job())

    store.get("abc")["progress"]["done"] = 99

    assert store.get("abc")["progress"]["done"] == 0


def test_memory_job_expires_after_ttl():
    clock = FakeClock()
    store = InMemoryJobStore(ttl_s=900, clock=clock)
    store.put(_job())

    clock.now += 899
    assert store.get("abc") is not None
    clock.now += 2
    assert store.get("abc") is None


def test_memory_update_refreshes_ttl():
    clock = FakeClock()
    store = InMemoryJobStore(ttl_s=900, clock=clock)
    store.put(_job())

    clock.now += 800
    store.update("abc", status="running")
    clock.now += 800  # 1600 s หลัง put แต่แค่ 800 s หลัง update

    assert store.get("abc")["status"] == "running"


# ------------------------------------------------------------------ redis (fake client)
def test_redis_key_format_and_ttl():
    fake = FakeRedis()
    store = RedisJobStore("redis://unused", ttl_s=900, client=fake)

    store.put(_job())

    assert list(fake.data) == ["job:abc"]
    assert fake.ttl("job:abc") == 900
    assert store.get("abc")["status"] == "queued"


def test_redis_update_rewrites_with_ttl():
    fake = FakeRedis()
    store = RedisJobStore("redis://unused", ttl_s=900, client=fake)
    store.put(_job())
    fake.ttls["job:abc"] = 5  # จำลองว่าใกล้หมดอายุ

    store.update("abc", status="succeeded", result={"n": 1})

    assert fake.ttl("job:abc") == 900
    assert store.get("abc")["result"] == {"n": 1}
    assert store.update("missing", status="x") is None


# ------------------------------------------------------------------ factory
@pytest.fixture
def fresh_factory(monkeypatch):
    monkeypatch.setattr(repositories, "_job_store", None)
    return monkeypatch


def test_factory_defaults_to_memory(fresh_factory):
    fresh_factory.setattr(repositories, "CONFIG", replace(CONFIG, redis_url=""))
    assert isinstance(repositories.get_job_store(), InMemoryJobStore)


def test_factory_uses_redis_when_url_set(fresh_factory):
    fresh_factory.setattr(repositories, "CONFIG", replace(CONFIG, redis_url="redis://localhost:6379/0"))
    store = repositories.get_job_store()
    assert isinstance(store, RedisJobStore)
    assert repositories.get_job_store() is store  # singleton


# ------------------------------------------------------------------ real Redis (optional)
@pytest.mark.skipif(not os.getenv("REDIS_URL"), reason="ตั้ง REDIS_URL เพื่อทดสอบกับ Redis จริง")
def test_real_redis_roundtrip():
    import redis

    client = redis.Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    store = RedisJobStore(os.environ["REDIS_URL"], ttl_s=60, client=client)
    job_id = f"test-{uuid.uuid4().hex[:8]}"
    try:
        store.put(_job(job_id))
        store.update(job_id, status="running")
        assert store.get(job_id)["status"] == "running"
        assert 0 < client.ttl(f"job:{job_id}") <= 60
    finally:
        client.delete(f"job:{job_id}")
