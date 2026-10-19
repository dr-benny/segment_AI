"""Domain model — entity `Segment` และค่าคงที่เชิงโดเมนของการแบ่ง segment.

ชั้นนี้ไม่รู้จัก S3, HTTP หรือ vision provider — เก็บเฉพาะ "ความรู้ของโดเมน".
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from datetime import datetime
from typing import Any

from ..config import CONFIG

# feature ที่สกัดต่อรูป (เกณฑ์การแบ่ง segment §7.2 — 8 สัญญาณ)
FEATURE_SCHEMA = {
    "shade_ratio_visible": 0.0,
    "sky_view_factor_proxy": 0.0,
    "path_width_class": "narrow|medium|wide",
    "boundary_type": "enclosed|semi_open|open",
    "surface_type": "asphalt|concrete|soil|broken|grass|mixed",
    "drainage": "present|none|unknown",
    "land_use": "residential|commercial|market|vacant|institutional|mixed",
    "risk_pattern": "heat_dominant|flood_dominant|mixed|none",
    "landmark_detected": "intersection|turn|bridge|alley_entrance|bus_stop|canal_edge|none",
    "obstruction": False,
    "greenery_level": 0.0,
}

# landmark ที่ถือเป็น "จุดเปลี่ยนเชิงพื้นที่ชัดเจน" → ตัด segment เสมอ
HARD_CUT_LANDMARKS = {"intersection", "turn", "bridge", "alley_entrance", "bus_stop", "canal_edge"}

# สัญญาณ categorical — เปลี่ยนพร้อมกันหลายอันแปลว่าบริบทเปลี่ยนชัด
CATEGORICAL_SIGNALS = ("path_width_class", "boundary_type", "surface_type", "drainage", "land_use", "risk_pattern")


@dataclass(frozen=True)
class SegmentParams:
    """threshold ของการแบ่ง segment ต่อการเรียกหนึ่งครั้ง — แต่ละ request ได้ชุดของตัวเอง ไม่แชร์กัน."""

    shade_delta_threshold: float
    segment_signal_min: int
    min_segment_m: float
    max_segment_m: float

    def __post_init__(self) -> None:
        if self.shade_delta_threshold < 0 or self.min_segment_m < 0:
            raise ValueError("shade_delta_threshold และ min_segment_m ต้องไม่ติดลบ")
        if self.segment_signal_min < 1:
            raise ValueError("segment_signal_min ต้อง ≥ 1")
        if self.min_segment_m >= self.max_segment_m:
            raise ValueError(f"min_segment_m ({self.min_segment_m}) ต้องน้อยกว่า max_segment_m ({self.max_segment_m})")

    @classmethod
    def from_config(cls) -> SegmentParams:
        """ค่าเริ่มต้นจาก .env (CONFIG)."""
        return cls(
            shade_delta_threshold=CONFIG.shade_delta_threshold,
            segment_signal_min=CONFIG.segment_signal_min,
            min_segment_m=CONFIG.min_segment_m,
            max_segment_m=CONFIG.max_segment_m,
        )

    def with_overrides(self, **changes) -> SegmentParams:
        """copy ที่เปลี่ยนเฉพาะค่าที่ส่งมา — ค่า None ถูกข้าม (ใช้ค่าเดิม) เพื่อส่ง query param ที่ไม่ได้ใส่มาตรงๆ ได้."""
        return replace(self, **{k: v for k, v in changes.items() if v is not None})


@dataclass
class ImageRecord:
    """รูปหนึ่งรูปใน route ที่เรียงลำดับแล้ว — ค่าที่ไม่มีเป็น None เสมอ (ไม่มี NaN/NaT)."""

    seq: int
    filename: str
    timestamp: datetime | None = None
    ts_precision: str | None = None  # "second" = EXIF, "month" = manifest/ชื่อไฟล์
    lat: float | None = None
    lon: float | None = None
    gps_source: str = "none"  # exif | manifest_json | filename | assumed_spacing | none
    gps_interpolated: bool = False
    cum_distance_m: float = 0.0
    time_gap_s: float | None = None  # ห่างจากรูปก่อนหน้า (เฉพาะเวลา EXIF ทั้งสองรูป)
    features: dict[str, Any] | None = None  # ผลจาก Gemini (None = ยังไม่มี / โหมดไม่ใช้ AI)

    def get(self, key: str, default: Any = None) -> Any:
        """อ่าน field หรือ feature ด้วยชื่อเดียวกัน (เช่น "filename", "shade_ratio_visible")."""
        if key in _IMAGE_FIELDS:
            return getattr(self, key)
        return (self.features or {}).get(key, default)


_IMAGE_FIELDS = {f.name for f in fields(ImageRecord)}


@dataclass
class RouteManifest:
    """ผล ingest ของ route หนึ่ง: รูปที่เรียงแล้ว + ข้อมูลที่ใช้ทั้ง route."""

    images: list[ImageRecord]
    order_source: str  # manifest | exif_time | filename | upload
    spacing_m: float | None = None  # ตั้งค่าเมื่อใช้ระยะสมมติแทนพิกัดจริง

    @property
    def total_distance_m(self) -> float:
        return float(self.images[-1].cum_distance_m) if self.images else 0.0


@dataclass
class Segment:
    """ช่วงเส้นทางหนึ่งช่วง = รูปต่อเนื่องกันที่บริบทใกล้เคียงกัน."""

    index: int
    rows: list[ImageRecord] = field(default_factory=list)
    start_reason: str = "survey start"
    end_reason: str = ""

    @property
    def filenames(self) -> list[str]:
        return [r.filename for r in self.rows]

    @property
    def length_m(self) -> float:
        if not self.rows:
            return 0.0
        return round(self.rows[-1].cum_distance_m - self.rows[0].cum_distance_m, 1)

    def avg(self, key: str) -> float | None:
        vals = [v for r in self.rows if (v := r.get(key)) is not None]
        return round(sum(vals) / len(vals), 3) if vals else None

    def mode(self, key: str) -> str | None:
        vals = [v for r in self.rows if (v := r.get(key))]
        return max(set(vals), key=vals.count) if vals else None

    def name(self) -> str:
        """ตั้งชื่อ segment อัตโนมัติจากลักษณะเด่น."""
        for r in self.rows:  # landmark ชนะก่อน
            lm = r.get("landmark_detected")
            if lm and lm != "none":
                return f"segment_{self.index:02d}_{lm}"
        if not any(r.get("shade_ratio_visible") is not None for r in self.rows):
            # ไม่มี features จาก vision เลย (โหมดปิด AI) — แบ่งตามระยะทางอย่างเดียว
            return f"segment_{self.index:02d}_by_distance"
        shade = self.avg("shade_ratio_visible") or 0
        sky = self.avg("sky_view_factor_proxy") or 0
        if self.mode("risk_pattern") == "flood_dominant":
            tag = "flood_prone"
        elif shade > 0.6:
            tag = "shaded_treeline"
        elif sky > 0.7:
            tag = "open_exposed"
        elif self.mode("land_use") == "market":
            tag = "market"
        elif self.mode("path_width_class") == "narrow":
            tag = "narrow_alley"
        else:
            tag = self.mode("surface_type") or "mixed"
        return f"segment_{self.index:02d}_{tag}"

    def to_dict(self) -> dict:
        """สรุป segment เป็น dict สำหรับ API/JSON."""
        return {
            "name": self.name(),
            "index": self.index,
            "n_images": len(self.rows),
            "length_m": self.length_m,
            "first_image": self.filenames[0] if self.rows else None,
            "last_image": self.filenames[-1] if self.rows else None,
            "start_reason": self.start_reason,
            "end_reason": self.end_reason,
            "avg": {
                "shade_ratio_visible": self.avg("shade_ratio_visible"),
                "sky_view_factor_proxy": self.avg("sky_view_factor_proxy"),
                "greenery_level": self.avg("greenery_level"),
            },
            "mode": {k: self.mode(k) for k in CATEGORICAL_SIGNALS},
        }
