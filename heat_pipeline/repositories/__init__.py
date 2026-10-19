"""Repository layer — data access (job store / feature cache)."""

from __future__ import annotations

import threading

from ..config import CONFIG
from .feature_cache import FeatureCache, InMemoryFeatureCache, RedisFeatureCache, feature_key, image_sha256
from .job_store import InMemoryJobStore, JobStore, JobStoreUnavailable, RedisJobStore

_job_store: JobStore | None = None
_feature_cache: FeatureCache | None = None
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


def get_feature_cache() -> FeatureCache:
    """singleton — Redis ถ้าตั้ง REDIS_URL ไม่งั้นเก็บใน memory ของ process นี้ (เลือกแบบเดียวกับ job store)."""
    global _feature_cache
    with _lock:
        if _feature_cache is None:
            if CONFIG.redis_url:
                _feature_cache = RedisFeatureCache(CONFIG.redis_url, CONFIG.feature_cache_ttl_s)
            else:
                _feature_cache = InMemoryFeatureCache(CONFIG.feature_cache_ttl_s, CONFIG.feature_cache_max_items)
        return _feature_cache


__all__ = [
    "JobStore", "InMemoryJobStore", "RedisJobStore", "JobStoreUnavailable", "get_job_store",
    "FeatureCache", "InMemoryFeatureCache", "RedisFeatureCache", "get_feature_cache",
    "feature_key", "image_sha256",
]
