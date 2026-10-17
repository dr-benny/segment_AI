"""Background job manager — งานยาว (features/organize/run) รันในเธรด คืน job_id ให้ poll.

แยกจากชั้น HTTP โดยสิ้นเชิง (ไม่ import FastAPI) — controller ใดก็เรียกได้.
"""

from __future__ import annotations

import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable

from .. import config

_executor = ThreadPoolExecutor(max_workers=2)
_JOBS: dict[str, dict[str, Any]] = {}
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def submit(survey: str, kind: str, fn: Callable[[], Any]) -> dict:
    """คิวงาน background → คืน record job (status=queued)."""
    job_id = uuid.uuid4().hex[:12]
    with _LOCK:
        _JOBS[job_id] = {
            "job_id": job_id, "kind": kind, "survey": survey, "status": "queued",
            "created_at": _now(), "finished_at": None, "result": None, "error": None,
        }

    def task() -> None:
        config.set_survey(survey)  # ตั้ง survey context ในเธรดของ job เอง
        _set(job_id, status="running")
        try:
            _set(job_id, status="succeeded", result=fn(), finished_at=_now())
        except Exception as e:  # noqa: BLE001 — เก็บ error ลง job ไม่ให้ service ล่ม
            _set(job_id, status="failed", error=str(e), finished_at=_now())
            traceback.print_exc()

    _executor.submit(task)
    return get(job_id)  # type: ignore[return-value]


def _set(job_id: str, **fields) -> None:
    with _LOCK:
        _JOBS[job_id].update(fields)


def get(job_id: str) -> dict | None:
    with _LOCK:
        job = _JOBS.get(job_id)
        return dict(job) if job else None
