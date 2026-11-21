"""HTTP controllers — thin: แปลง request เป็น input ของ service, เรียก service, แปลงผลเป็น schema.

ไม่มี business logic ในนี้ (อยู่ที่ services/) — ชั้นนี้จัดการเฉพาะเรื่อง HTTP.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..config import CONFIG
from ..models import SegmentParams, schemas
from ..repositories import JobStoreUnavailable
from ..services import analysis_service, jobs
from ..services.analysis_service import RouteInput
from ..services.callback_service import DisallowedCallbackHost, validate_callback_url
from ..services.jobs import JobQueueFull
from .security import require_api_key

# /health เปิดให้เรียกได้เสมอ (load balancer / uptime check) — ที่เหลือต้องมี API key
router = APIRouter()
protected = APIRouter(dependencies=[Depends(require_api_key)])

_ROUTE_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MANIFEST_SUFFIX = ".manifest"
# PIL เปิดได้ทั้งหมด (HEIC ต้องมี plugin เพิ่ม จึงไม่รับ)
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
# อ่าน EXIF + ย่อรูปทีละชุด ใน thread pool — RAM มีรูปต้นฉบับค้างพร้อมกันไม่เกินเท่านี้
_PREPARE_BATCH = 8
_MB = 1024 * 1024


def _params(**overrides: float | int | None) -> SegmentParams:
    try:
        return SegmentParams.from_config().with_overrides(**overrides)
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)) from e


def _route_name(field: str) -> str:
    if not _ROUTE_NAME.match(field):
        raise HTTPException(
            status_code=400,
            detail=f"ชื่อ route {field!r} ไม่ถูกต้อง — ใช้ได้แค่ A-Z a-z 0-9 _ - ยาวไม่เกิน 64 ตัว (และห้ามมีจุด)",
        )
    return field


def _too_large(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=detail)


def _check_content_length(request: Request) -> None:
    """เช็คขนาด request ก่อนอ่าน body — ไม่มี Content-Length → 411, ใหญ่เกิน MAX_REQUEST_MB → 413."""
    raw = request.headers.get("content-length")
    if raw is None:
        raise HTTPException(status_code=status.HTTP_411_LENGTH_REQUIRED, detail="ต้องมี header Content-Length")
    try:
        length = int(raw)
    except ValueError as e:
        raise HTTPException(status_code=400, detail="Content-Length ไม่ใช่ตัวเลข") from e
    if length > CONFIG.max_request_mb * _MB:
        raise _too_large(f"request ใหญ่เกิน {CONFIG.max_request_mb:g} MB ({length / _MB:.1f} MB)")


async def _prepare_batch(batch: list[tuple[RouteInput, str, bytes]]) -> None:
    """อ่าน EXIF + ย่อรูปของชุดนี้พร้อมกันใน thread pool → ต่อท้าย route ตามลำดับเดิม; รูปเปิดไม่ได้ = warning."""
    results = await asyncio.gather(
        *(run_in_threadpool(analysis_service.prepare_upload, filename, data) for _, filename, data in batch),
        return_exceptions=True,
    )
    for (route, filename, _), result in zip(batch, results):
        if isinstance(result, Exception):
            route.warnings.append(f"ข้าม {filename}: อ่านรูปไม่ได้ ({result})")
        else:
            route.images.append(result)
    batch.clear()


async def _read_routes(request: Request) -> tuple[list[RouteInput], list[str]]:
    """multipart → [RouteInput] ตามลำดับที่ route ปรากฏ + คำเตือนระดับ job.

    field `<route>` = รูป (ส่งซ้ำได้หลายครั้ง), `<route>.manifest` = manifest.json ของ route นั้น.
    อ่านไฟล์เป็น bytes แล้วปิดทันที, อ่าน EXIF + ย่อรูปเป็นชุดๆ แล้วทิ้ง bytes ต้นฉบับ — RouteInput ถือแค่รูปที่ย่อแล้ว.
    ลำดับรูปใน RouteInput = ลำดับที่ client ส่ง (ใช้กับ order=upload).
    """
    try:
        form = await request.form(
            max_files=CONFIG.max_images + CONFIG.max_routes + 1, max_fields=CONFIG.max_images + CONFIG.max_routes + 1
        )
    except StarletteHTTPException as e:
        if "Too many" in str(e.detail):
            raise _too_large(f"รับได้ไม่เกิน {CONFIG.max_images} รูป / {CONFIG.max_routes} route ต่อ request") from e
        raise

    routes: dict[str, RouteInput] = {}
    manifests: dict[str, str] = {}
    job_warnings: list[str] = []
    seen: dict[str, set[str]] = {}
    batch: list[tuple[RouteInput, str, bytes]] = []
    n_images = 0
    try:
        for field, value in form.multi_items():
            if not isinstance(value, UploadFile):
                job_warnings.append(f"field {field!r} ไม่ใช่ไฟล์ — ข้าม")
                continue
            data = await value.read()
            await value.close()

            if field.endswith(_MANIFEST_SUFFIX):
                name = _route_name(field[: -len(_MANIFEST_SUFFIX)])
                if name in manifests:
                    job_warnings.append(f"{name}: ส่ง manifest มาซ้ำ — ใช้อันแรก")
                    continue
                try:
                    manifests[name] = data.decode("utf-8-sig")
                except UnicodeDecodeError:
                    job_warnings.append(f"{name}: manifest ไม่ใช่ข้อความ UTF-8 — ข้าม")
                continue

            name = _route_name(field)
            route = routes.get(name)
            if route is None:
                if len(routes) >= CONFIG.max_routes:
                    raise _too_large(f"รับได้ไม่เกิน {CONFIG.max_routes} route ต่อ request")
                route = routes[name] = RouteInput(name, [])
                seen[name] = set()
            filename = PurePosixPath((value.filename or "").replace("\\", "/")).name
            if not filename.lower().endswith(_IMAGE_EXTS):
                route.warnings.append(f"ข้าม {filename or '(ไม่มีชื่อไฟล์)'}: ไม่ใช่ไฟล์รูป ({', '.join(_IMAGE_EXTS)})")
                continue
            if filename in seen[name]:
                route.warnings.append(f"ข้าม {filename}: ชื่อไฟล์ซ้ำใน route เดียวกัน (ใช้ไฟล์แรก)")
                continue
            if len(data) > CONFIG.max_image_mb * _MB:
                raise _too_large(f"{name}/{filename} ใหญ่เกิน {CONFIG.max_image_mb:g} MB ({len(data) / _MB:.1f} MB)")
            n_images += 1
            if n_images > CONFIG.max_images:
                raise _too_large(f"รับได้ไม่เกิน {CONFIG.max_images} รูปต่อ request (รวมทุก route)")
            seen[name].add(filename)
            batch.append((route, filename, data))
            del data
            if len(batch) >= _PREPARE_BATCH:
                await _prepare_batch(batch)
        await _prepare_batch(batch)
    finally:
        await form.close()

    for name, raw in manifests.items():
        if name in routes:
            routes[name].manifest_raw = raw
        else:
            job_warnings.append(f"{name}.manifest ไม่มีรูปของ route {name} — ข้าม")

    if n_images == 0:
        raise HTTPException(
            status_code=400,
            detail="ไม่มีรูปใน request — ส่งแบบ multipart โดยใช้ชื่อ field เป็นชื่อ route เช่น -F 'sukhumvit=@0001.jpg'",
        )
    # route ที่มีแต่ไฟล์ที่ถูกข้ามหมด ยังส่งต่อเพื่อให้ผลลัพธ์บอกว่า route นั้นไม่มีรูป
    return list(routes.values()), job_warnings


# --------------------------- meta ---------------------------
@router.get("/health", response_model=schemas.Health, tags=["meta"])
def health() -> schemas.Health:
    return schemas.Health(status="ok", vision_model=CONFIG.vision_model)


@protected.get("/jobs/{job_id}", response_model=schemas.Job, tags=["segment"])
def get_job(job_id: str) -> dict:
    """สถานะของ job: `queued` → `running` → `succeeded` | `failed` พร้อม progress (รวม/ต่อ route) และ `result` เมื่อเสร็จ."""
    try:
        job = jobs.get(job_id)
    except JobStoreUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    if not job:
        raise HTTPException(status_code=404, detail="ไม่พบ job นี้ (ไม่มีอยู่ หรือหมดอายุแล้ว)")
    return job


# --------------------------- segment ---------------------------
_SEGMENT_DOC = """\
ส่งรูปหลาย route ใน request เดียว → ได้ `job_id` กลับมา (202) แล้ว poll `GET /jobs/{job_id}` จนเสร็จ.
ทุก request ต้องมี header `X-API-Key` (ค่าจาก API_KEYS ของ server) — ไม่มี/ผิด → 401.

**multipart/form-data**
- field `<route>` = ไฟล์รูปของ route นั้น ส่งซ้ำได้ตามจำนวนรูป (`.jpg` `.jpeg` `.png` `.webp`)
- field `<route>.manifest` = manifest.json ของ route นั้น (ไม่บังคับ) `[{"file", "lat", "lng", "date", "seq"?}]`
- ชื่อ route: `A-Z a-z 0-9 _ -` ยาวไม่เกิน 64 ตัว · ชื่อไฟล์ซ้ำข้าม route ได้

```bash
curl 'localhost:8000/segment?use_ai=true' -H 'X-API-Key: <key>' \\
  -F 'sukhumvit=@0001.jpg' -F 'sukhumvit=@0002.jpg' -F 'sukhumvit.manifest=@manifest.json' \\
  -F 'silom=@0001.jpg'
```

แต่ละ route ถูกประมวลผลแยกกัน (ลำดับ, ระยะ, segment) — route ไหนพัง route นั้นได้ `status: "failed"` ใน result.
"""


@protected.post(
    "/segment",
    response_model=schemas.JobRef,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["segment"],
    description=_SEGMENT_DOC,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "additionalProperties": {"type": "array", "items": {"type": "string", "format": "binary"}},
                    }
                }
            },
        }
    },
)
async def segment(
    request: Request,
    use_ai: bool = Query(True, description="false = ไม่เรียก Gemini แบ่งตามระยะทางอย่างเดียว"),
    shade_delta_threshold: float | None = Query(None),
    segment_signal_min: int | None = Query(None),
    min_segment_m: float | None = Query(None),
    max_segment_m: float | None = Query(None),
    concurrency: int | None = Query(None, ge=1, le=50, description="จำนวนรูปที่ส่ง Gemini พร้อมกัน"),
    spacing_m: float | None = Query(None, gt=0, description="ระยะสมมติต่อรูป (เมตร) สำหรับ route ที่ไม่มีพิกัด"),
    order: Literal["auto", "upload", "filename", "timestamp"] = Query("auto"),
    no_cache: bool = Query(False, description="true = ไม่ใช้ผล Gemini ที่ cache ไว้ (ยังเขียนผลใหม่ลง cache)"),
    callback_url: str | None = Query(
        None, description="ยิง POST กลับไปที่นี่เมื่อ job จบ (succeeded/failed) — host ต้องอยู่ใน CALLBACK_ALLOWED_HOSTS"
    ),
) -> schemas.JobRef:
    params = _params(
        shade_delta_threshold=shade_delta_threshold,
        segment_signal_min=segment_signal_min,
        min_segment_m=min_segment_m,
        max_segment_m=max_segment_m,
    )
    if callback_url is not None:
        try:
            validate_callback_url(callback_url)
        except DisallowedCallbackHost as e:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(e)) from e
    _check_content_length(request)
    routes, job_warnings = await _read_routes(request)

    def work(progress: jobs.ProgressFn) -> dict:
        return analysis_service.analyze(
            routes,
            use_ai=use_ai,
            params=params,
            spacing_m=spacing_m,
            order=order,
            concurrency=concurrency,
            use_cache=not no_cache,
            on_progress=progress,
            warnings=job_warnings,
        )

    try:
        job = jobs.submit("segment", work, callback_url=callback_url)
    except JobQueueFull as e:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(e), headers={"Retry-After": str(jobs.RETRY_AFTER_S)}
        ) from e
    except JobStoreUnavailable as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    return schemas.JobRef(job_id=job["job_id"], status=job["status"], poll=f"/jobs/{job['job_id']}")


@protected.post("/segment/from-features", response_model=schemas.SegmentResult, tags=["segment"])
def segment_from_features(body: schemas.ResegmentRequest) -> dict:
    """แบ่ง segment ใหม่จาก `result.routes` ของรอบก่อนด้วย threshold ใหม่ — ไม่เรียก Gemini, ตอบทันที.

    ใช้จูน threshold: ส่ง `{"params": {"min_segment_m": 10}, "routes": result.routes}`.
    """
    p = body.params or schemas.SegmentParamsIn()
    params = _params(**p.model_dump())
    return analysis_service.resegment([r.model_dump() for r in body.routes], params)
