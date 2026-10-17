"""Artifact store — persistence ของ manifest.csv และ features_raw.json บน S3.

เป็นชั้น data-access ระดับโดเมน (สูงกว่า s3_repo) — service เรียกผ่านนี้
โดยไม่ต้องรู้ key/รูปแบบไฟล์.
"""

from __future__ import annotations

import json
from io import StringIO

import pandas as pd

from ..config import CONFIG
from . import s3_repo

MANIFEST_COLS = ["filename", "key", "timestamp", "lat", "lon", "cum_distance_m", "gps_source", "gps_interpolated"]


def save_manifest(df: pd.DataFrame) -> None:
    s3_repo.put_text(CONFIG.manifest_key, df[MANIFEST_COLS].to_csv(index=False), "text/csv; charset=utf-8")


def load_manifest() -> pd.DataFrame:
    csv = s3_repo.read_text(CONFIG.manifest_key)
    if csv is None:
        raise FileNotFoundError("ยังไม่มี manifest.csv — รัน ingest ก่อน")
    return pd.read_csv(StringIO(csv), parse_dates=["timestamp"])


def load_features() -> dict:
    raw = s3_repo.read_text(CONFIG.features_raw_key)
    return json.loads(raw) if raw else {}


def save_features(features: dict) -> None:
    s3_repo.put_text(
        CONFIG.features_raw_key, json.dumps(features, ensure_ascii=False, indent=2), "application/json"
    )


def save_segmentation_log(log: list[str]) -> None:
    s3_repo.put_text(CONFIG.segmentation_log_key, "\n".join(log) + "\n")
