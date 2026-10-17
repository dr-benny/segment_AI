"""API schemas (pydantic) — สัญญา (contract) ของ request/response ชั้น HTTP."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class Health(BaseModel):
    status: str
    bucket: str
    vision_model: str


class JobRef(BaseModel):
    job_id: str
    status: str
    poll: str


class Job(BaseModel):
    job_id: str
    kind: str
    survey: str
    status: str
    created_at: str
    finished_at: str | None = None
    result: Any | None = None
    error: str | None = None


class IngestResult(BaseModel):
    survey: str
    n_images: int
    total_distance_m: float
    warnings: list[str]
    manifest_key: str


class SegmentsPreview(BaseModel):
    survey: str
    n_segments: int
    n_cut_events: int
    segments: list[dict]
    log: list[str]


class SummaryTable(BaseModel):
    survey: str
    n_segments: int
    rows: list[dict]


class SurveyStatus(BaseModel):
    survey: str
    n_raw_images: int
    ingested: bool
    features_extracted: bool
    segmented: bool
    segments: list[dict]


class UploadResult(BaseModel):
    survey: str
    n_uploaded: int
    uploaded: list[str]
    skipped: list[str]


class ImageRef(BaseModel):
    filename: str
    key: str
    url: str


class SegmentReason(BaseModel):
    survey: str
    segment: str
    text: str | None  # None ถ้ายังไม่เคย organize (ไม่มี reason.txt)
