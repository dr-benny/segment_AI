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
from . import callback_service

# progress callback ที่ส่งให้งาน: (route, done, total)
ProgressFn = Callable[[str, int, int], None]

# เขียน progress ลง store ไม่ถี่กว่านี้ (วินาที) — กันยิง Redis ทุกรูป; route ที่ทำครบเขียนทันทีเสมอ
PROGRESS_INTERVAL_S = 1.0

# ให้ client ลองใหม่หลังจากนี้ (วินาที) เมื่อคิวเต็ม
RETRY_AFTER_S = 30

_executor = ThreadPoolExecutor(max_workers=CONFIG.job_workers)
_active = 0  # job ที่รอคิว + กำลังรันใน process นี้
_active_lock = threading.Lock()
_progress: dict[str, _Progress] = {}
_progress_lock = threading.Lock()


class JobQueueFull(RuntimeError):
    """มี job รอคิว/กำลังรันครบ MAX_QUEUED_JOBS แล้ว — ชั้น API แปลงเป็น 429."""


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


def submit(kind: str, fn: Callable[[ProgressFn], Any], callback_url: str | None = None) -> dict:
    """คิวงาน background → คืน record job (status=queued).

    fn ได้รับ progress callback `(route, done, total)` — เรียกได้บ่อยเท่าที่ต้องการ (throttle ให้เอง).
    คิวเต็ม (MAX_QUEUED_JOBS) → JobQueueFull — ไม่รับงานเพิ่มดีกว่ารับแล้ว RAM เต็ม.
    callback_url (ตรวจแล้วที่ชั้น API) ถูกยิง POST เมื่อ job จบ (succeeded/failed) — ไม่ส่ง result ไปด้วย.
    """
    global _active
    with _active_lock:
        if _active >= CONFIG.max_queued_jobs:
            raise JobQueueFull(f"มี job รอคิว/กำลังรันอยู่ {_active} งานแล้ว (สูงสุด {CONFIG.max_queued_jobs}) — ลองใหม่ภายหลัง")
        _active += 1
    job_id = uuid.uuid4().hex[:12]
    job = {
        "job_id": job_id, "kind": kind, "status": "queued",
        "created_at": _now(), "finished_at": None,
        "progress": {"done": 0, "total": 0, "by_route": {}},
        "result": None, "error": None, "callback_url": callback_url,
    }
    store = get_job_store()
    try:
        store.put(job)
    except Exception:
        _release()
        raise
    progress = _Progress(job_id)
    with _progress_lock:
        _progress[job_id] = progress

    def report(route: str, done: int, total: int) -> None:
        update_progress(job_id, route, done, total)

    def notify(final_status: str) -> None:
        if callback_url:
            threading.Thread(
                target=callback_service.send_callback, args=(callback_url, job_id, final_status), daemon=True
            ).start()

    def task() -> None:
        store.update(job_id, status="running")
        try:
            result = fn(report)
            store.update(job_id, status="succeeded", result=result, progress=progress.snapshot(), finished_at=_now())
            notify("succeeded")
        except Exception as e:  # noqa: BLE001 — เก็บ error ลง job ไม่ให้ service ล่ม
            store.update(job_id, status="failed", error=str(e), progress=progress.snapshot(), finished_at=_now())
            notify("failed")
            traceback.print_exc()
        finally:
            with _progress_lock:
                _progress.pop(job_id, None)
            _release()

    _executor.submit(task)
    return job


def _release() -> None:
    global _active
    with _active_lock:
        _active -= 1


def get(job_id: str) -> dict | None:
    return get_job_store().get(job_id)
