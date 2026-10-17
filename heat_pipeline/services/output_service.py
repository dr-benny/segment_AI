"""Phase 5 — Output: จัดระเบียบผลลง S3 (segments/ + reason.txt + features.json)."""

from __future__ import annotations

import json

from ..config import CONFIG
from ..models import Segment
from ..repositories import s3_repo, store
from . import segmentation_service, vision_service


def _reason_text(seg: Segment) -> str:
    lines = [
        f"segment: {seg.name()}",
        f"รูปที่ครอบคลุม: {seg.filenames[0]} → {seg.filenames[-1]} ({len(seg.rows)} รูป)",
        f"ระยะทางโดยประมาณ: ~{seg.length_m} เมตร",
        f"เหตุผลจุดตัดต้น: {seg.start_reason}",
        f"เหตุผลจุดตัดท้าย: {seg.end_reason}",
        "",
        "ค่าเฉลี่ย/mode features สำคัญ:",
        f"  shade_ratio_visible : {seg.avg('shade_ratio_visible')}",
        f"  sky_view_factor_proxy: {seg.avg('sky_view_factor_proxy')}",
        f"  greenery_level      : {seg.avg('greenery_level')}",
        f"  surface_type        : {seg.mode('surface_type')}",
        f"  path_width          : {seg.mode('path_width_class')}",
        f"  boundary_type       : {seg.mode('boundary_type')}",
        f"  drainage            : {seg.mode('drainage')}",
        f"  land_use            : {seg.mode('land_use')}",
        f"  risk_pattern        : {seg.mode('risk_pattern')}",
    ]
    return "\n".join(lines) + "\n"


def _features_json(seg: Segment) -> str:
    payload = {
        "segment": seg.name(),
        "n_images": len(seg.rows),
        "length_m": seg.length_m,
        "avg": {
            "shade_ratio_visible": seg.avg("shade_ratio_visible"),
            "sky_view_factor_proxy": seg.avg("sky_view_factor_proxy"),
            "greenery_level": seg.avg("greenery_level"),
        },
        "start_time": str(seg.rows[0].get("timestamp")),
        "end_time": str(seg.rows[-1].get("timestamp")),
        "per_image": [
            {
                "filename": r["filename"],
                "shade_ratio_visible": r.get("shade_ratio_visible"),
                "sky_view_factor_proxy": r.get("sky_view_factor_proxy"),
                "surface_type": r.get("surface_type"),
                "path_width_class": r.get("path_width_class"),
                "boundary_type": r.get("boundary_type"),
                "drainage": r.get("drainage"),
                "land_use": r.get("land_use"),
                "risk_pattern": r.get("risk_pattern"),
                "landmark_detected": r.get("landmark_detected"),
                "greenery_level": r.get("greenery_level"),
            }
            for r in seg.rows
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def organize(segments: list[Segment], log: list[str], versioned: str | None = None) -> None:
    base = CONFIG.segments_prefix if not versioned else f"{CONFIG.survey_prefix}/segments_{versioned}/"
    s3_repo.delete_prefix(base)  # ล้างผลรอบเก่าก่อน (กันปนกัน)
    for seg in segments:
        seg_prefix = f"{base}{seg.name()}/"
        for r in seg.rows:
            s3_repo.copy_object(r["key"], f"{seg_prefix}{r['filename']}")  # copy ไม่ move
        s3_repo.put_text(f"{seg_prefix}reason.txt", _reason_text(seg))
        s3_repo.put_text(f"{seg_prefix}features.json", _features_json(seg), "application/json")
    store.save_segmentation_log(log)


def run(versioned: str | None = None, use_ai: bool = True) -> list[Segment]:
    """use_ai=False: แบ่งจาก manifest.csv อย่างเดียว (ไม่ต้องมี features จาก Gemini) —
    landmark/physical-change cut จะ no-op เอง เหลือแค่กติกาความยาว (ตัดทุก MAX_SEGMENT_M)."""
    df = vision_service.merged_dataframe() if use_ai else store.load_manifest()
    segments, log = segmentation_service.segment(df)
    organize(segments, log, versioned=versioned)
    return segments
