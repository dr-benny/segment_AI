"""HTTP controllers — thin: ตั้ง survey context, เรียก service, แปลงผลเป็น schema.

ไม่มี business logic ในนี้ (อยู่ที่ services/) — ชั้นนี้จัดการเฉพาะเรื่อง HTTP.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, File, HTTPException, UploadFile

from .. import config
from ..config import CONFIG
from ..models import schemas
from ..services import jobs

_FOLDER_PATTERN = re.compile(r"^(raw_images|segments/[^/]+)$")

router = APIRouter()


def _scope(survey: str) -> None:
    """ตั้ง survey prefix ต่อ request + validate config (400 ถ้าไม่ครบ)."""
    config.set_survey(survey)
    try:
        CONFIG.validate()
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e))


def _run_sync(fn):
    """เรียก service แบบ sync + แปลง error โดเมนเป็น HTTP status."""
    try:
        return fn()
    except FileNotFoundError as e:
        raise HTTPException(status_code=409, detail=str(e))  # ยังไม่ได้รันเฟสก่อนหน้า


# --------------------------- meta ---------------------------
@router.get("/health", response_model=schemas.Health, tags=["meta"])
def health() -> schemas.Health:
    return schemas.Health(status="ok", bucket=CONFIG.bucket, vision_model=CONFIG.vision_model)


@router.get("/jobs/{job_id}", response_model=schemas.Job, tags=["meta"])
def get_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="ไม่พบ job นี้")
    return job


@router.get("/surveys", response_model=list[schemas.SurveyStatus], tags=["meta"])
def list_surveys() -> list[dict]:
    """สแกน bucket หา survey ทั้งหมด พร้อมสถานะแต่ละเฟส (ไม่ผูกกับ survey ที่เลือกไว้)."""
    from ..services import survey_service

    try:
        survey_service.validate_bucket()
    except SystemExit as e:
        raise HTTPException(status_code=400, detail=str(e))
    return survey_service.list_surveys()


@router.get("/surveys/{survey}/browse", response_model=list[schemas.ImageRef], tags=["pipeline"])
def browse(survey: str, folder: str = "raw_images") -> list[dict]:
    """ดูรูปในโฟลเดอร์ใดโฟลเดอร์หนึ่งของ survey นี้ (raw_images/ หรือ segments/<name>) พร้อม URL เปิดดูชั่วคราว."""
    _scope(survey)
    if not _FOLDER_PATTERN.match(folder):
        raise HTTPException(status_code=400, detail="folder ไม่ถูกต้อง (raw_images หรือ segments/<name> เท่านั้น)")
    from ..services import survey_service

    prefix = f"{CONFIG.survey_prefix}/{folder}/"
    return survey_service.images_with_urls(prefix)


@router.get("/surveys/{survey}/segments/{name}/reason", response_model=schemas.SegmentReason, tags=["pipeline"])
def segment_reason(survey: str, name: str) -> dict:
    """อ่าน reason.txt ของ segment นี้ — เหตุผลจุดตัดต้น/ท้าย + ค่าเฉลี่ย features (เขียนไว้ตอน organize)."""
    _scope(survey)
    from ..repositories import s3_repo

    key = f"{CONFIG.segments_prefix}{name}/reason.txt"
    return {"survey": survey, "segment": name, "text": s3_repo.read_text(key)}


@router.post("/surveys/{survey}/upload", response_model=schemas.UploadResult, tags=["pipeline"])
async def upload_images(survey: str, files: list[UploadFile] = File(...)) -> schemas.UploadResult:
    """อัปโหลดรูปเข้า <survey>/raw_images/ ตรงๆ — ใช้สร้าง survey ใหม่ หรือเพิ่มรูปเข้า survey เดิม."""
    _scope(survey)
    from ..repositories import s3_repo

    uploaded, skipped = [], []
    for f in files:
        name = f.filename or ""
        if not name.lower().endswith(s3_repo.IMAGE_EXTS):
            skipped.append(name)
            continue
        data = await f.read()
        s3_repo.put_bytes(f"{CONFIG.raw_prefix}{name}", data, f.content_type or "image/jpeg")
        uploaded.append(name)
    return schemas.UploadResult(survey=survey, n_uploaded=len(uploaded), uploaded=uploaded, skipped=skipped)


# --------------------------- pipeline ---------------------------
@router.post("/surveys/{survey}/ingest", response_model=schemas.IngestResult, tags=["pipeline"])
def ingest(survey: str) -> schemas.IngestResult:
    """Phase 2 (sync): EXIF+GPS → manifest.csv."""
    _scope(survey)
    from ..services import ingest_service

    df, warnings = _run_sync(ingest_service.run)
    return schemas.IngestResult(
        survey=survey,
        n_images=len(df),
        total_distance_m=float(df["cum_distance_m"].iloc[-1]) if len(df) else 0.0,
        warnings=warnings,
        manifest_key=CONFIG.manifest_key,
    )


@router.post("/surveys/{survey}/features", response_model=schemas.JobRef, tags=["pipeline"])
def features(survey: str, sync_every: int = 5, concurrency: int | None = None) -> schemas.JobRef:
    """Phase 3 (background): สกัด features ด้วย Gemini แบบยิงขนานกัน (resumable)."""
    _scope(survey)
    from ..services import vision_service

    def work() -> dict:
        features, n_attempted, n_succeeded = vision_service.run(sync_every=sync_every, concurrency=concurrency)
        return {"n_features": len(features), "n_attempted": n_attempted, "n_succeeded": n_succeeded}

    job = jobs.submit(survey, "features", work)
    return schemas.JobRef(job_id=job["job_id"], status=job["status"], poll=f"/jobs/{job['job_id']}")


@router.get("/surveys/{survey}/segments/preview", response_model=schemas.SegmentsPreview, tags=["pipeline"])
def preview(survey: str, use_ai: bool = True) -> schemas.SegmentsPreview:
    """Phase 4 (sync, dry-run): แบ่ง segment เป็น JSON โดยยังไม่แตะ S3.

    use_ai=False: แบ่งจาก manifest.csv อย่างเดียว (ไม่ต้องมี features จาก Gemini) —
    เหลือแค่กติกาความยาว (ตัดทุก MAX_SEGMENT_M) เพราะ landmark/physical-change no-op เอง.
    """
    _scope(survey)
    from ..repositories import store
    from ..services import segmentation_service, vision_service

    def work():
        df = vision_service.merged_dataframe() if use_ai else store.load_manifest()
        segments, log = segmentation_service.segment(df)
        return segments, log

    segments, log = _run_sync(work)
    return schemas.SegmentsPreview(
        survey=survey,
        n_segments=len(segments),
        n_cut_events=len(log),
        segments=[s.to_dict() for s in segments],
        log=log,
    )


@router.post("/surveys/{survey}/organize", response_model=schemas.JobRef, tags=["pipeline"])
def organize(survey: str, version: str | None = None, use_ai: bool = True) -> schemas.JobRef:
    """Phase 5 (background): เขียน segments/ ลง S3. use_ai=False: แบ่งจาก manifest.csv อย่างเดียว."""
    _scope(survey)
    from ..services import output_service

    job = jobs.submit(
        survey, "organize", lambda: {"n_segments": len(output_service.run(versioned=version, use_ai=use_ai))}
    )
    return schemas.JobRef(job_id=job["job_id"], status=job["status"], poll=f"/jobs/{job['job_id']}")


@router.get("/surveys/{survey}/summary", response_model=schemas.SummaryTable, tags=["pipeline"])
def summary(survey: str, use_ai: bool = True) -> schemas.SummaryTable:
    """Phase 6 (sync): ตารางสรุป features ต่อ segment."""
    _scope(survey)
    from ..services import summary_service

    table = _run_sync(lambda: summary_service.build_table(use_ai=use_ai))
    return schemas.SummaryTable(survey=survey, n_segments=len(table), rows=table.to_dict(orient="records"))


@router.post("/surveys/{survey}/run", response_model=schemas.JobRef, tags=["pipeline"])
def run_all(
    survey: str,
    sync_every: int = 5,
    concurrency: int | None = None,
    version: str | None = None,
    use_ai: bool = True,
) -> schemas.JobRef:
    """รัน Phase 2→5 รวดเดียว (background). use_ai=False: ข้าม Phase 3 (Gemini) ไปเลย
    แบ่ง segment จาก manifest.csv อย่างเดียว (ตามระยะทาง)."""
    _scope(survey)

    def pipeline() -> dict:
        from ..services import ingest_service, output_service, vision_service

        ingest_service.run()
        n_feat = len(vision_service.run(sync_every=sync_every, concurrency=concurrency)[0]) if use_ai else 0
        segments = output_service.run(versioned=version, use_ai=use_ai)
        return {"n_features": n_feat, "n_segments": len(segments)}

    job = jobs.submit(survey, "run-all", pipeline)
    return schemas.JobRef(job_id=job["job_id"], status=job["status"], poll=f"/jobs/{job['job_id']}")
