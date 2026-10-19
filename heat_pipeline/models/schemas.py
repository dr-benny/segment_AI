"""API schemas (pydantic) — สัญญา (contract) ของ request/response ชั้น HTTP."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict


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


# --------------------------- segment ---------------------------
class SegmentParamsIn(BaseModel):
    """threshold ที่อยากเปลี่ยน — ไม่ใส่ = ใช้ค่าเริ่มต้นจาก .env."""

    shade_delta_threshold: float | None = None
    segment_signal_min: int | None = None
    min_segment_m: float | None = None
    max_segment_m: float | None = None


class ImageIn(BaseModel):
    """รูปหนึ่งรูปใน `images[]` ของผลลัพธ์ — ใช้ทั้งตอนตอบกลับและตอนส่งกลับมาที่ /segment/from-features."""

    model_config = ConfigDict(extra="allow")

    seq: int
    filename: str
    cum_distance_m: float
    timestamp: str | None = None
    ts_precision: str | None = None
    lat: float | None = None
    lon: float | None = None
    gps_source: str | None = None
    gps_interpolated: bool | None = None
    time_gap_s: float | None = None
    features: dict[str, Any] | None = None


class RouteImagesIn(BaseModel):
    """route ที่ส่งกลับมาแบ่งใหม่ — ส่ง `result.routes[i]` มาได้ทั้งก้อน (field อื่นถูกเก็บไว้/ข้าม)."""

    model_config = ConfigDict(extra="allow")

    route: str
    images: list[ImageIn]


class ResegmentRequest(BaseModel):
    params: SegmentParamsIn | None = None
    routes: list[RouteImagesIn]


class FailedImage(BaseModel):
    filename: str
    error: str


class SegmentOut(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    index: int
    n_images: int
    length_m: float
    filenames: list[str]
    start_reason: str
    end_reason: str
    avg: dict[str, float | None]
    mode: dict[str, str | None]
    start_time: str | None = None
    end_time: str | None = None
    reason_text: str


class RouteResult(BaseModel):
    route: str
    status: str  # ok | failed
    error: str | None = None
    n_images: int
    total_distance_m: float | None = None
    order_source: str | None = None
    warnings: list[str] = []
    failed_images: list[FailedImage] = []
    n_cache_hits: int = 0
    images: list[ImageIn] = []
    segments: list[SegmentOut] = []
    log: list[str] = []


class SegmentResult(BaseModel):
    n_routes: int
    params: dict[str, float | int]
    warnings: list[str] = []
    routes: list[RouteResult]
