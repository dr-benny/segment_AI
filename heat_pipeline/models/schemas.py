"""API schemas (pydantic) — สัญญา (contract) ของ request/response ชั้น HTTP."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class Health(BaseModel):
    status: str
    vision_model: str


class JobRef(BaseModel):
    job_id: str
    status: str
    poll: str


class RouteProgress(BaseModel):
    done: int
    total: int


class Progress(BaseModel):
    done: int = 0
    total: int = 0
    by_route: dict[str, RouteProgress] = {}


class Job(BaseModel):
    job_id: str
    kind: str
    status: str
    created_at: str
    finished_at: str | None = None
    progress: Progress = Progress()
    result: Any | None = None
    error: str | None = None
