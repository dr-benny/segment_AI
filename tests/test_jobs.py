import threading
import time

import pytest

from heat_pipeline import repositories
from heat_pipeline.repositories import InMemoryJobStore
from heat_pipeline.services import jobs


class CountingStore(InMemoryJobStore):
    def __init__(self) -> None:
        super().__init__(ttl_s=60)
        self.progress_writes = 0

    def update(self, job_id, **fields):
        if "progress" in fields:
            self.progress_writes += 1
        return super().update(job_id, **fields)


@pytest.fixture
def store(monkeypatch):
    s = CountingStore()
    monkeypatch.setattr(repositories, "_job_store", s)
    return s


def _wait_for(cond, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(0.01)
    raise AssertionError("timed out")


def test_job_succeeds_with_result(store):
    job = jobs.submit("test", lambda progress: {"answer": 42})

    done = _wait_for(lambda: (j := jobs.get(job["job_id"])) and j["status"] == "succeeded" and j)

    assert done["result"] == {"answer": 42}
    assert done["finished_at"] is not None


def test_job_failure_is_recorded(store):
    def boom(progress):
        raise RuntimeError("gemini quota exceeded")

    job = jobs.submit("test", boom)

    failed = _wait_for(lambda: (j := jobs.get(job["job_id"])) and j["status"] == "failed" and j)
    assert failed["error"] == "gemini quota exceeded"


def test_progress_visible_while_running(store, monkeypatch):
    monkeypatch.setattr(jobs, "PROGRESS_INTERVAL_S", 0)
    release = threading.Event()

    def work(progress):
        progress("sukhumvit", 1, 2)
        progress("silom", 0, 3)
        release.wait(5)
        progress("sukhumvit", 2, 2)
        progress("silom", 3, 3)
        return "ok"

    job = jobs.submit("test", work)

    running = _wait_for(lambda: (j := jobs.get(job["job_id"])) and "silom" in j["progress"]["by_route"] and j)
    assert running["status"] == "running"
    assert running["progress"] == {
        "done": 1,
        "total": 5,
        "by_route": {"sukhumvit": {"done": 1, "total": 2}, "silom": {"done": 0, "total": 3}},
    }

    release.set()
    finished = _wait_for(lambda: (j := jobs.get(job["job_id"])) and j["status"] == "succeeded" and j)
    assert finished["progress"]["done"] == finished["progress"]["total"] == 5


def test_progress_writes_are_throttled(store):
    release = threading.Event()

    def work(progress):
        for i in range(1, 50):
            progress("a", i, 100)  # ยิงถี่ภายใน 1 วินาที → เขียนจริงแค่ครั้งแรก
        progress("a", 100, 100)  # ครบ route → เขียนทันทีเสมอ
        release.wait(5)
        return None

    job = jobs.submit("test", work)
    _wait_for(lambda: jobs.get(job["job_id"])["progress"]["done"] == 100)

    assert store.progress_writes == 2
    release.set()
    _wait_for(lambda: jobs.get(job["job_id"])["status"] == "succeeded")
