"""Background job manager — งานยาวรันในเธรด คืน job_id ให้ poll.

แยกจากชั้น HTTP โดยสิ้นเชิง (ไม่ import FastAPI) — controller ใดก็เรียกได้.
record ของ job อยู่ใน JobStore (memory หรือ Redis — ดู `repositories.get_job_store`).
"""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from ..config import CONFIG
from ..repositories import get_job_store

# progress callback ที่ส่งให้งาน: (route, done, total)
ProgressFn = Callable[[str, int, int], None]

# เขียน progress ลง store ไม่ถี่กว่านี้ (วินาที) — กันยิง Redis ทุกรูป; route ที่ทำครบเขียนทันทีเสมอ
PROGRESS_INTERVAL_S = 1.0

_executor = ThreadPoolExecutor(max_workers=CONFIG.job_workers)
_progress: dict[str, _Progress] = {}
_progress_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class _Progress:
    """สะสม progress ต่อ route ของ job หนึ่ง แล้วเขียนลง store แบบ throttle."""

    def __init__(self, job_id: str) -> None:
        self.job_id = job_id
        self.by_route: dict[str, dict[str, int]] = {}
        self._last_write = float("-inf")
        self._lock = threading.Lock()

    def snapshot(self) -> dict[str, Any]:
        by_route = {route: dict(p) for route, p in self.by_route.items()}
        return {
            "done": sum(p["done"] for p in by_route.values()),
            "total": sum(p["total"] for p in by_route.values()),
            "by_route": by_route,
        }

    def update(self, route: str, done: int, total: int) -> None:
        with self._lock:
            self.by_route[route] = {"done": done, "total": total}
            now = time.monotonic()
            if done < total and now - self._last_write < PROGRESS_INTERVAL_S:
                return
            self._last_write = now
            snapshot = self.snapshot()
        get_job_store().update(self.job_id, progress=snapshot)


def update_progress(job_id: str, route: str, done: int, total: int) -> None:
    """รายงานว่า route นี้ทำไปแล้ว done จาก total รูป (ข้ามเงียบๆ ถ้า job จบไปแล้ว)."""
    with _progress_lock:
        progress = _progress.get(job_id)
    if progress is not None:
        progress.update(route, done, total)


def submit(kind: str, fn: Callable[[ProgressFn], Any]) -> dict:
    """คิวงาน background → คืน record job (status=queued).

    fn ได้รับ progress callback `(route, done, total)` — เรียกได้บ่อยเท่าที่ต้องการ (throttle ให้เอง).
    """
    job_id = uuid.uuid4().hex[:12]
    job = {
        "job_id": job_id, "kind": kind, "status": "queued",
        "created_at": _now(), "finished_at": None,
        "progress": {"done": 0, "total": 0, "by_route": {}},
        "result": None, "error": None,
    }
    store = get_job_store()
    store.put(job)
    progress = _Progress(job_id)
    with _progress_lock:
        _progress[job_id] = progress

    def report(route: str, done: int, total: int) -> None:
        update_progress(job_id, route, done, total)

    def task() -> None:
        store.update(job_id, status="running")
        try:
            result = fn(report)
            store.update(job_id, status="succeeded", result=result, progress=progress.snapshot(), finished_at=_now())
        except Exception as e:  # noqa: BLE001 — เก็บ error ลง job ไม่ให้ service ล่ม
            store.update(job_id, status="failed", error=str(e), progress=progress.snapshot(), finished_at=_now())
            traceback.print_exc()
        finally:
            with _progress_lock:
                _progress.pop(job_id, None)

    _executor.submit(task)
    return job


def get(job_id: str) -> dict | None:
    return get_job_store().get(job_id)
