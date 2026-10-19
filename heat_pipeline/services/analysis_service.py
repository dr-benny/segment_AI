"""ประกอบทั้ง flow ต่อ route: ingest → vision → segmentation → ผลลัพธ์ JSON.

business logic ของ API ใหม่อยู่ที่นี่ทั้งหมด (routes บางที่สุด). กติกาหลัก:
- แต่ละ route ประมวลผลแยกกัน (ลำดับ, ระยะ, segment) — ไม่มี segment คร่อม route
- route หนึ่งพัง (เช่น ไม่มีพิกัด) → route นั้น `failed` ส่วน route อื่นได้ผลปกติ
- Gemini ถูกเรียกครั้งเดียวต่อ job (`extract_all`) ทุก route ใช้คิวร่วมกัน
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any

import pandas as pd

from ..models import FEATURE_SCHEMA, Segment, SegmentParams
from . import ingest_service, segmentation_service
from . import vision_service as vision

# คอลัมน์ของรูปใน `images[]` ของผลลัพธ์ (features แยกไปอยู่ใน key `features`)
_IMAGE_FIELDS = (
    "seq", "filename", "timestamp", "ts_precision", "lat", "lon",
    "gps_source", "gps_interpolated", "cum_distance_m", "time_gap_s",
)


@dataclass
class RouteInput:
    """รูปของ route หนึ่งตามลำดับที่ client ส่งมา (bytes ต้นฉบับ) + manifest.json ถ้ามี."""

    name: str
    images: list[tuple[str, bytes]]
    manifest_raw: str | None = None
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ JSON helpers
def _jsonable(value: Any) -> Any:
    """แปลงค่าจาก pandas/numpy ให้เป็น JSON ล้วน: NaN/NaT → None, เวลา → ISO string, numpy → Python."""
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if value is None or value is pd.NaT:
        return None
    if isinstance(value, (pd.Timestamp, datetime, date)):
        return value.isoformat()
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):  # numpy scalar
        value = value.item()
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _image_record(row: dict) -> dict:
    features = {k: row[k] for k in FEATURE_SCHEMA if k in row}
    record = {k: row.get(k) for k in _IMAGE_FIELDS}
    record["features"] = features or None
    return record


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


def _segment_record(seg: Segment) -> dict:
    return {
        **seg.to_dict(),
        "filenames": seg.filenames,
        "start_time": seg.rows[0].get("timestamp") if seg.rows else None,
        "end_time": seg.rows[-1].get("timestamp") if seg.rows else None,
        "reason_text": _reason_text(seg),
    }


def _failed_route(name: str, error: str, n_images: int, warnings: list[str]) -> dict:
    return {
        "route": name, "status": "failed", "error": error, "n_images": n_images,
        "total_distance_m": None, "order_source": None, "warnings": warnings,
        "failed_images": [], "n_cache_hits": 0, "images": [], "segments": [], "log": [],
    }


def build_route_result(
    name: str,
    df: pd.DataFrame,
    params: SegmentParams,
    *,
    n_images: int,
    total_distance_m: float | None,
    order_source: str | None,
    warnings: list[str],
    failed_images: list[dict] | None = None,
    n_cache_hits: int = 0,
) -> dict:
    """segment route ที่พร้อมแล้ว (แถว = รูปที่ใช้ได้, เรียงแล้ว) → ผลลัพธ์ของ route นั้น."""
    segments, log = segmentation_service.segment(df, params)
    return {
        "route": name, "status": "ok", "error": None, "n_images": n_images,
        "total_distance_m": total_distance_m, "order_source": order_source, "warnings": warnings,
        "failed_images": failed_images or [], "n_cache_hits": n_cache_hits,
        "images": [_image_record(row) for row in df.to_dict("records")],
        "segments": [_segment_record(seg) for seg in segments],
        "log": log,
    }


def _result(routes: list[dict], params: SegmentParams, warnings: list[str] | None) -> dict:
    return _jsonable({"n_routes": len(routes), "params": asdict(params), "warnings": warnings or [], "routes": routes})


# ------------------------------------------------------------------ analyze
def analyze(
    routes: list[RouteInput],
    use_ai: bool = True,
    params: SegmentParams | None = None,
    spacing_m: float | None = None,
    order: str = "auto",
    concurrency: int | None = None,
    use_cache: bool = True,
    on_progress: vision.ProgressFn | None = None,
    warnings: list[str] | None = None,
) -> dict:
    """รูปหลาย route → ผลลัพธ์ JSON (ดู shape ใน issue #16). warnings = คำเตือนระดับ job (จาก API)."""
    params = params or SegmentParams.from_config()

    # 1) ingest ทีละ route — พังที่ route ไหน route นั้น failed
    ingested: dict[str, tuple[pd.DataFrame, list[str]]] = {}
    results: dict[str, dict] = {}
    for route in routes:
        try:
            manifest = ingest_service.parse_source_manifest(route.manifest_raw)
            df = ingest_service.build_manifest(route.images, manifest, order=order, spacing_m=spacing_m)
            ingested[route.name] = (df, route.warnings + ingest_service.validate(df))
        except Exception as e:  # noqa: BLE001 — error ของ route เดียวต้องไม่ล้ม job
            results[route.name] = _failed_route(route.name, str(e), len(route.images), list(route.warnings))

    # 2) Gemini ครั้งเดียวสำหรับทุก route ที่ ingest ผ่าน
    features: dict[tuple[str, str], dict] = {}
    failed: dict[tuple[str, str], str] = {}
    cached: set[tuple[str, str]] = set()
    if use_ai and ingested:
        prepared: dict[tuple[str, str], tuple[str, bytes]] = {}
        for route in routes:
            if route.name not in ingested:
                continue
            for filename, data in route.images:
                try:
                    prepared[(route.name, filename)] = vision.prepare_image(data)
                except Exception as e:  # noqa: BLE001 — รูปเสีย: นับเป็นรูปที่สกัดไม่สำเร็จ
                    failed[(route.name, filename)] = f"อ่านรูปไม่ได้: {e}"
        if prepared:
            features, vision_failed, cached = vision.extract_all(prepared, concurrency, on_progress, use_cache)
            failed.update(vision_failed)
    elif on_progress:
        for name, (df, _) in ingested.items():
            on_progress(name, len(df), len(df))

    # 3) segment ทีละ route
    for route in routes:
        if route.name not in ingested:
            continue
        df, route_warnings = ingested[route.name]
        total = float(df["cum_distance_m"].iloc[-1]) if len(df) else 0.0
        failed_images = [{"filename": f, "error": err} for (r, f), err in failed.items() if r == route.name]
        if use_ai:
            route_features = {f: feat for (r, f), feat in features.items() if r == route.name}
            df = vision.merge(df, route_features)
            if df.empty:
                results[route.name] = _failed_route(
                    route.name, "สกัด features ไม่สำเร็จทุกรูปใน route นี้", len(route.images), route_warnings
                )
                results[route.name]["failed_images"] = failed_images
                continue
        try:
            results[route.name] = build_route_result(
                route.name, df, params,
                n_images=len(route.images), total_distance_m=total,
                order_source=df.attrs.get("order_source"), warnings=route_warnings,
                failed_images=failed_images,
                n_cache_hits=sum(1 for (r, _) in cached if r == route.name),
            )
        except Exception as e:  # noqa: BLE001
            results[route.name] = _failed_route(route.name, str(e), len(route.images), route_warnings)

    return _result([results[route.name] for route in routes], params, warnings)


# ------------------------------------------------------------------ resegment
def _route_frame(images: list[dict]) -> pd.DataFrame:
    rows = []
    for img in sorted(images, key=lambda i: i.get("seq") or 0):
        row = {k: v for k, v in img.items() if k != "features"}
        row.update(img.get("features") or {})
        rows.append(row)
    df = pd.DataFrame(rows)
    if df.empty or "filename" not in df or "cum_distance_m" not in df:
        raise ValueError("images[] ต้องมี filename และ cum_distance_m ทุกรูป")
    return df


def resegment(routes: list[dict], params: SegmentParams | None = None) -> dict:
    """แบ่ง segment ใหม่จาก `images[]` ของผลรอบก่อน (ไม่เรียก Gemini) — ใช้จูน threshold.

    routes: [{"route": ชื่อ, "images": [...], "order_source"?: ...}] — ส่ง `result.routes` มาได้ตรงๆ
    (route ที่ failed หรือไม่มี images จะคง failed ไว้).
    """
    params = params or SegmentParams.from_config()
    results = []
    for route in routes:
        name = route.get("route") or "route"
        images = route.get("images") or []
        try:
            df = _route_frame(images)
            results.append(
                build_route_result(
                    name, df, params,
                    n_images=route.get("n_images") or len(images),
                    total_distance_m=route.get("total_distance_m", float(df["cum_distance_m"].iloc[-1])),
                    order_source=route.get("order_source"), warnings=[],
                    failed_images=route.get("failed_images"),
                )
            )
        except Exception as e:  # noqa: BLE001
            results.append(_failed_route(name, route.get("error") or str(e), route.get("n_images") or len(images), []))
    return _result(results, params, None)
