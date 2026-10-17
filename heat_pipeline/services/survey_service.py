"""รายชื่อ survey ทั้งหมดใน bucket + สถานะความคืบหน้าของแต่ละ survey ต่อเฟส pipeline.

ไม่ผูกกับ survey ที่ scope ไว้ (ContextVar) — สแกนทั้ง bucket ในคราวเดียว.
"""

from __future__ import annotations

from ..config import CONFIG
from ..repositories import s3_repo


def _segment_breakdown(survey: str) -> list[dict]:
    folders = s3_repo.list_subfolders(f"{survey}/segments/")  # เรียงตามชื่อ = segment_01, 02, ... เรียงลำดับถูกต้อง
    return [
        {"name": f.rstrip("/").rsplit("/", 1)[-1], "n_images": s3_repo.count_images(f)}
        for f in folders
    ]


def list_surveys() -> list[dict]:
    """สแกน bucket หา survey ทั้งหมด พร้อมสถานะแต่ละเฟส (ingest/features/segment)."""
    names = s3_repo.list_survey_prefixes()
    results = []
    for name in names:
        segments = _segment_breakdown(name)
        results.append(
            {
                "survey": name,
                "n_raw_images": s3_repo.count_images(f"{name}/raw_images/"),
                "ingested": s3_repo.exists(f"{name}/_pipeline_outputs/manifest.csv"),
                "features_extracted": s3_repo.exists(f"{name}/_pipeline_outputs/features_raw.json"),
                "segmented": len(segments) > 0,
                "segments": segments,
            }
        )
    return results


def validate_bucket() -> None:
    if not CONFIG.bucket:
        raise SystemExit("ขาดค่า config: S3_BUCKET — ตั้งใน .env ก่อน")


def images_with_urls(prefix: str) -> list[dict]:
    """รูปทั้งหมดใต้ prefix (raw_images/ หรือ segment ใดก็ได้) พร้อม URL เปิดดูได้ชั่วคราว."""
    keys = s3_repo.list_images_under(prefix)
    return [
        {"filename": k.rsplit("/", 1)[-1], "key": k, "url": s3_repo.presigned_url(k)}
        for k in keys
    ]
