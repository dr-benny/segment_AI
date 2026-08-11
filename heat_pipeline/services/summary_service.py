"""Phase 6 — Segment summary: สรุป features เฉลี่ย/mode ต่อ segment เป็นตาราง.

service นี้ทำแค่แบ่ง segment ของภาพ — ไม่มี sensor. ตารางนี้คือ image-indicator
ต่อ segment ที่เอาไปวิเคราะห์ heat risk ต่อได้.
"""

from __future__ import annotations

from io import StringIO

import pandas as pd

from ..config import CONFIG
from ..repositories import s3_repo, store
from . import segmentation_service, vision_service


def build_table(use_ai: bool = True) -> pd.DataFrame:
    """ตารางหนึ่งแถวต่อ segment — ค่าเฉลี่ย/mode ของ features จาก Gemini (ถ้า use_ai)."""
    df = vision_service.merged_dataframe() if use_ai else store.load_manifest()
    segments, _ = segmentation_service.segment(df)

    records = [
        {
            "segment": seg.name(),
            "n_images": len(seg.rows),
            "length_m": seg.length_m,
            "shade_ratio_visible": seg.avg("shade_ratio_visible"),
            "sky_view_factor_proxy": seg.avg("sky_view_factor_proxy"),
            "greenery_level": seg.avg("greenery_level"),
            "surface_type": seg.mode("surface_type"),
            "path_width_class": seg.mode("path_width_class"),
            "boundary_type": seg.mode("boundary_type"),
            "drainage": seg.mode("drainage"),
            "land_use": seg.mode("land_use"),
            "risk_pattern": seg.mode("risk_pattern"),
            "start_time": seg.rows[0].get("timestamp"),
            "end_time": seg.rows[-1].get("timestamp"),
        }
        for seg in segments
    ]
    return pd.DataFrame(records)


def run(use_ai: bool = True) -> pd.DataFrame:
    table = build_table(use_ai=use_ai)
    buf = StringIO()
    table.to_csv(buf, index=False)
    s3_repo.put_text(f"{CONFIG.pipeline_prefix}segment_summary.csv", buf.getvalue(), "text/csv; charset=utf-8")
    return table
