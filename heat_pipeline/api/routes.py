"""HTTP controllers — thin: เรียก service, แปลงผลเป็น schema.

ไม่มี business logic ในนี้ (อยู่ที่ services/) — ชั้นนี้จัดการเฉพาะเรื่อง HTTP.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException

from ..config import CONFIG
from ..models import schemas
from ..services import jobs

router = APIRouter()


# --------------------------- meta ---------------------------
@router.get("/health", response_model=schemas.Health, tags=["meta"])
def health() -> schemas.Health:
    return schemas.Health(status="ok", vision_model=CONFIG.vision_model)


@router.get("/jobs/{job_id}", response_model=schemas.Job, tags=["meta"])
def get_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="ไม่พบ job นี้")
    return job
