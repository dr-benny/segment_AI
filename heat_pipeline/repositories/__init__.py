"""Repository layer — data access (job store / feature cache)."""

from __future__ import annotations

import threading

from ..config import CONFIG
from .job_store import InMemoryJobStore, JobStore, RedisJobStore

_job_store: JobStore | None = None
_lock = threading.Lock()


def get_job_store() -> JobStore:
    """singleton — Redis ถ้าตั้ง REDIS_URL ไม่งั้นเก็บใน memory ของ process นี้."""
    global _job_store
    with _lock:
        if _job_store is None:
            if CONFIG.redis_url:
                _job_store = RedisJobStore(CONFIG.redis_url, CONFIG.job_ttl_s)
            else:
                _job_store = InMemoryJobStore(CONFIG.job_ttl_s)
        return _job_store


__all__ = ["JobStore", "InMemoryJobStore", "RedisJobStore", "get_job_store"]
