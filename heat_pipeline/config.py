"""โหลด config จาก .env — แหล่งความจริงเดียวของค่าตั้งทั้ง pipeline."""

from __future__ import annotations

import os
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# override survey prefix ต่อ request (ใช้ตอนรันเป็น API หลาย survey);
# ถ้าไม่ตั้ง จะ fallback ไป env SURVEY_PREFIX (ใช้ตอนรัน CLI)
_survey_override: ContextVar[str | None] = ContextVar("survey_prefix", default=None)


def set_survey(prefix: str | None) -> None:
    _survey_override.set(prefix.rstrip("/") if prefix else None)


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class Config:
    bucket: str = os.getenv("S3_BUCKET", "")
    region: str = os.getenv("AWS_DEFAULT_REGION", "ap-southeast-1")

    @property
    def survey_prefix(self) -> str:
        """override ต่อ request (API) ก่อน แล้วค่อย fallback env (CLI)."""
        return (_survey_override.get() or os.getenv("SURVEY_PREFIX", "")).rstrip("/")

    vision_model: str = os.getenv("VISION_MODEL", "gemini-2.5-flash")
    vision_temperature: float = _f("VISION_TEMPERATURE", 0.1)
    vision_max_edge_px: int = _i("VISION_MAX_EDGE_PX", 1568)
    # จำนวนรูปที่ยิงเข้า Gemini พร้อมกัน (async) — สูงไป = ชน rate limit
    vision_concurrency: int = _i("VISION_CONCURRENCY", 5)
    # path ไฟล์ prompt (system) — ว่าง = ใช้ default ที่ prompts/feature_extraction.md
    vision_prompt_file: str = os.getenv("VISION_PROMPT_FILE", "")

    shade_delta_threshold: float = _f("SHADE_DELTA_THRESHOLD", 0.25)
    # จำนวนสัญญาณ categorical (boundary/surface/drainage/land_use/width/risk)
    # ที่เปลี่ยนพร้อมกันแล้วถือว่า "บริบทเปลี่ยนชัด" → ตัด segment
    segment_signal_min: int = _i("SEGMENT_SIGNAL_MIN", 2)
    min_segment_m: float = _f("MIN_SEGMENT_M", 20)
    max_segment_m: float = _f("MAX_SEGMENT_M", 100)

    local_cache_dir: Path = Path(os.getenv("LOCAL_CACHE_DIR", "./.cache"))

    # --- prefix helpers (S3 key = prefix ของ object) ---
    # ตามแผนเดิม: รูปดิบอยู่ใต้ <survey>/raw_images/ เสมอ — แต่ข้อมูลจริงบาง survey
    # อัปโหลดรูปไว้ตรง root ของ survey (ไม่มีโฟลเดอร์ย่อย) จึง "จัดเข้า raw_images/" ให้อัตโนมัติ
    # ทุกครั้งที่ ingest (copy ไม่ลบต้นฉบับ) ก่อนอ่านต่อ — ดู ingest_service.migrate_loose_images()
    @property
    def root_prefix(self) -> str:
        return f"{self.survey_prefix}/"

    @property
    def raw_prefix(self) -> str:
        return f"{self.survey_prefix}/raw_images/"

    @property
    def pipeline_prefix(self) -> str:
        return f"{self.survey_prefix}/_pipeline_outputs/"

    @property
    def segments_prefix(self) -> str:
        return f"{self.survey_prefix}/segments/"

    def is_reserved_key(self, key: str) -> bool:
        """key นี้อยู่ใต้โฟลเดอร์ที่ pipeline จัดการเองแล้ว (raw_images/, segments/, _pipeline_outputs/) ไหม.

        ใช้กรองตอนหารูป "ตกค้าง" อยู่ตรง root ของ survey ที่ยังไม่ถูกจัดเข้า raw_images/.
        """
        rel = key[len(self.root_prefix):] if key.startswith(self.root_prefix) else key
        return rel.startswith("raw_images/") or rel.startswith("segments") or rel.startswith("_pipeline_outputs/")

    @property
    def manifest_key(self) -> str:
        return f"{self.pipeline_prefix}manifest.csv"

    @property
    def features_raw_key(self) -> str:
        return f"{self.pipeline_prefix}features_raw.json"

    @property
    def segmentation_log_key(self) -> str:
        return f"{self.pipeline_prefix}segmentation_log.txt"

    @property
    def cache_raw_dir(self) -> Path:
        return self.local_cache_dir / self.survey_prefix / "raw_images"

    def validate(self) -> None:
        missing = [k for k, v in {"S3_BUCKET": self.bucket, "SURVEY_PREFIX": self.survey_prefix}.items() if not v]
        if missing:
            raise SystemExit(f"ขาดค่า config: {', '.join(missing)} — ตั้งใน .env ก่อน")


CONFIG = Config()
