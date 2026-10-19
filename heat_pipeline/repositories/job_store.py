"""Job store — เก็บ record ของ background job (status / progress / result) ไว้ให้ client poll.

มี 2 backend: memory ใน process (default, ใช้ได้กับ uvicorn worker เดียว) และ Redis (หลาย worker/instance
เห็น job ชุดเดียวกัน). ทุก record มี TTL — ต่ออายุทุกครั้งที่ update แล้วหายเองเมื่อไม่มีใครแตะเกิน TTL.
"""

from __future__ import annotations

import copy
import json
import threading
import time
from typing import Any, Callable, Protocol


class JobStoreUnavailable(RuntimeError):
    """backend ของ job store ใช้ไม่ได้ (เช่น Redis ล่ม) — ชั้น API แปลงเป็น 503."""


class JobStore(Protocol):
    def get(self, job_id: str) -> dict[str, Any] | None: ...

    def put(self, job: dict[str, Any]) -> None:
        """บันทึก record ใหม่ (ต้องมี key `job_id`) พร้อมเริ่มนับ TTL."""

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        """แก้บาง field + ต่ออายุ TTL → คืน record ใหม่ (None ถ้า job ไม่มีอยู่/หมดอายุแล้ว)."""


class InMemoryJobStore:
    """dict + lock + expiry — record ที่หมดอายุถูกลบตอนมีการเรียก (ไม่มีเธรดกวาดแยก)."""

    def __init__(self, ttl_s: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl_s = ttl_s
        self._clock = clock
        self._jobs: dict[str, tuple[dict[str, Any], float]] = {}
        self._lock = threading.Lock()

    def _purge(self, now: float) -> None:
        for job_id in [k for k, (_, expires_at) in self._jobs.items() if expires_at <= now]:
            del self._jobs[job_id]

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            self._purge(self._clock())
            entry = self._jobs.get(job_id)
            return copy.deepcopy(entry[0]) if entry else None

    def put(self, job: dict[str, Any]) -> None:
        with self._lock:
            now = self._clock()
            self._purge(now)
            self._jobs[job["job_id"]] = (copy.deepcopy(job), now + self._ttl_s)

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        with self._lock:
            now = self._clock()
            self._purge(now)
            entry = self._jobs.get(job_id)
            if entry is None:
                return None
            job = {**entry[0], **copy.deepcopy(fields)}
            self._jobs[job_id] = (job, now + self._ttl_s)
            return copy.deepcopy(job)


class RedisJobStore:
    """เก็บเป็น JSON ที่ key `job:{job_id}` ด้วย `SET … EX` — update = อ่าน แก้ เขียนกลับ (ต่อ TTL ใหม่).

    แต่ละ job ถูกเขียนจากเธรดของ job นั้นเท่านั้น จึงไม่ต้องกัน race ระหว่างผู้เขียนหลายคน.
    """

    def __init__(self, url: str, ttl_s: float, client: Any = None) -> None:
        if client is None:
            import redis  # lazy — ติดตั้ง/ใช้เฉพาะตอนตั้ง REDIS_URL

            client = redis.Redis.from_url(url, decode_responses=True)
        import redis

        self._redis = client
        self._ttl_s = int(ttl_s)
        self._errors: tuple[type[BaseException], ...] = (redis.exceptions.RedisError, OSError)

    @staticmethod
    def key(job_id: str) -> str:
        return f"job:{job_id}"

    def get(self, job_id: str) -> dict[str, Any] | None:
        try:
            raw = self._redis.get(self.key(job_id))
        except self._errors as e:
            raise JobStoreUnavailable(f"อ่าน job จาก Redis ไม่ได้: {e}") from e
        return json.loads(raw) if raw else None

    def put(self, job: dict[str, Any]) -> None:
        try:
            self._redis.set(self.key(job["job_id"]), json.dumps(job, default=str), ex=self._ttl_s)
        except self._errors as e:
            raise JobStoreUnavailable(f"เขียน job ลง Redis ไม่ได้: {e}") from e

    def update(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        job = self.get(job_id)
        if job is None:
            return None
        job.update(fields)
        self.put(job)
        return json.loads(json.dumps(job, default=str))
