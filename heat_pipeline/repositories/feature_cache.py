"""Feature cache — เก็บผล Gemini ต่อรูป (JSON เท่านั้น ไม่เก็บตัวรูป) ส่งรูปเดิมซ้ำจะได้ไม่ต้องจ่าย API ใหม่.

มี 2 backend: memory ใน process (LRU + TTL, default) และ Redis (ใช้ร่วมกันหลาย worker, รอด restart).
cache เป็นแค่ตัวช่วย — Redis ล่มหรือมีปัญหา ต้องไม่ทำให้ job พัง: อ่านไม่ได้ = miss, เขียนไม่ได้ = ข้าม.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Callable, Protocol

log = logging.getLogger(__name__)


def image_sha256(data: bytes) -> str:
    """hash ของ bytes รูปต้นฉบับ (ก่อนย่อ)."""
    return hashlib.sha256(data).hexdigest()


def feature_key(image_hash: str, *, model: str, prompt: str, max_edge: int, temperature: float) -> str:
    """`feat:{model}:{settings}:{image_hash}` — settings = hash ของทุกอย่างที่มีผลกับคำตอบของ Gemini.

    prompt: ส่งข้อความทั้งหมดที่ใช้ถาม (system prompt + user prompt + schema ถ้ามี) — แก้อะไรก็ตาม key เปลี่ยน
    ผลเก่าจึงไม่ถูกหยิบมาใช้ผิดๆ.
    """
    settings = hashlib.sha256(f"{prompt}\0{max_edge}\0{temperature}".encode()).hexdigest()[:12]
    return f"feat:{model}:{settings}:{image_hash}"


class FeatureCache(Protocol):
    def get_many(self, keys: list[str]) -> dict[str, dict]:
        """คืนเฉพาะ key ที่มีใน cache (key ที่ไม่มี/หมดอายุจะไม่อยู่ใน dict)."""

    def set_many(self, items: dict[str, dict]) -> None: ...


class InMemoryFeatureCache:
    """OrderedDict เรียงตามการใช้ล่าสุด — เต็มแล้วไล่อันที่ไม่ได้ใช้นานที่สุดออก; หมดอายุตาม TTL."""

    def __init__(self, ttl_s: float, max_items: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl_s = ttl_s
        self._max_items = max_items
        self._clock = clock
        self._items: OrderedDict[str, tuple[dict, float]] = OrderedDict()
        self._lock = threading.Lock()

    def get_many(self, keys: list[str]) -> dict[str, dict]:
        out: dict[str, dict] = {}
        with self._lock:
            now = self._clock()
            for key in keys:
                entry = self._items.get(key)
                if entry is None:
                    continue
                value, expires_at = entry
                if expires_at <= now:
                    del self._items[key]
                    continue
                self._items.move_to_end(key)
                out[key] = copy.deepcopy(value)
        return out

    def set_many(self, items: dict[str, dict]) -> None:
        with self._lock:
            expires_at = self._clock() + self._ttl_s
            for key, value in items.items():
                self._items[key] = (copy.deepcopy(value), expires_at)
                self._items.move_to_end(key)
            while len(self._items) > self._max_items:
                self._items.popitem(last=False)


class RedisFeatureCache:
    """`MGET` อ่านทีเดียวหลาย key, เขียนด้วย pipeline `SET … EX` — error ของ Redis ถูก log แล้วข้าม."""

    def __init__(self, url: str, ttl_s: float, client: Any = None) -> None:
        import redis  # lazy — ใช้เฉพาะตอนตั้ง REDIS_URL

        self._redis = client if client is not None else redis.Redis.from_url(url, decode_responses=True)
        self._ttl_s = int(ttl_s)
        self._errors: tuple[type[BaseException], ...] = (redis.exceptions.RedisError, OSError)

    def get_many(self, keys: list[str]) -> dict[str, dict]:
        if not keys:
            return {}
        try:
            values = self._redis.mget(keys)
        except self._errors as e:
            log.warning("feature cache read failed, treating as miss: %s", e)
            return {}
        out: dict[str, dict] = {}
        for key, raw in zip(keys, values):
            if raw is None:
                continue
            try:
                out[key] = json.loads(raw)
            except json.JSONDecodeError:
                log.warning("feature cache entry %s is not valid JSON, ignoring", key)
        return out

    def set_many(self, items: dict[str, dict]) -> None:
        if not items:
            return
        try:
            pipe = self._redis.pipeline(transaction=False)
            for key, value in items.items():
                pipe.set(key, json.dumps(value), ex=self._ttl_s)
            pipe.execute()
        except self._errors as e:
            log.warning("feature cache write failed, skipping: %s", e)
