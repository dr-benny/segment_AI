"""ประกอบทั้ง flow ต่อ route: ingest → vision → segmentation → ผลลัพธ์ JSON.

business logic ของ API ใหม่อยู่ที่นี่ทั้งหมด (routes บางที่สุด). กติกาหลัก:
- แต่ละ route ประมวลผลแยกกัน (ลำดับ, ระยะ, segment) — ไม่มี segment คร่อม route
- route หนึ่งพัง (เช่น ไม่มีพิกัด) → route นั้น `failed` ส่วน route อื่นได้ผลปกติ
- Gemini ถูกเรียกครั้งเดียวต่อ job (`extract_all`) ทุก route ใช้คิวร่วมกัน
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any

from ..models import ImageRecord, Segment, SegmentParams
from . import ingest_service, segmentation_service
from . import vision_service as vision

# field ของ ImageRecord ที่รับกลับมาจาก `images[]` ตอน resegment
_IMAGE_FIELDS = {"seq", "filename", "timestamp", "ts_precision", "lat", "lon",
                 "gps_source", "gps_interpolated", "cum_distance_m", "time_gap_s", "features"}


@dataclass(frozen=True)
class PreparedImage:
    """รูปที่เตรียมไว้ตอนรับ request — เก็บแค่ EXIF + hash ของต้นฉบับ + รูปที่ย่อแล้ว (ไม่ถือ bytes ต้นฉบับไว้)."""

    filename: str
    exif: dict  # {"timestamp", "lat", "lon"} จาก ingest_service.read_exif
    sha256: str  # ของรูปต้นฉบับ (ใช้เป็น cache key)
    resized: bytes  # JPEG ด้านยาวไม่เกิน VISION_MAX_EDGE_PX


def prepare_upload(filename: str, data: bytes) -> PreparedImage:
    """bytes ต้นฉบับ → PreparedImage (อ่าน EXIF + ย่อรูป). รูปเปิดไม่ได้ → raise (ชั้นที่เรียกเปลี่ยนเป็น warning).

    เป็นงาน CPU ของ PIL — ชั้น API เรียกใน thread pool ไม่ใช่บน event loop.
    """
    exif = ingest_service.read_exif(data)
    sha256, resized = vision.prepare_image(data)
    return PreparedImage(filename, exif, sha256, resized)


@dataclass
class RouteInput:
    """รูปของ route หนึ่งตามลำดับที่ client ส่งมา (เตรียมแล้ว) + manifest.json ถ้ามี."""

    name: str
    images: list[PreparedImage]
    manifest_raw: str | None = None
    warnings: list[str] = field(default_factory=list)


# ------------------------------------------------------------------ JSON helpers
def _jsonable(value: Any) -> Any:
    """เวลา → ISO string (ที่เหลือเป็น JSON อยู่แล้ว — ค่าที่ไม่มีเป็น None เสมอ)."""
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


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
        "start_time": seg.rows[0].timestamp if seg.rows else None,
        "end_time": seg.rows[-1].timestamp if seg.rows else None,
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
    images: list[ImageRecord],
    params: SegmentParams,
    *,
    n_images: int,
    total_distance_m: float | None,
    order_source: str | None,
    warnings: list[str],
    failed_images: list[dict] | None = None,
    n_cache_hits: int = 0,
) -> dict:
    """segment route ที่พร้อมแล้ว (รูปที่ใช้ได้ เรียงแล้ว) → ผลลัพธ์ของ route นั้น."""
    segments, log = segmentation_service.segment(images, params)
    return {
        "route": name, "status": "ok", "error": None, "n_images": n_images,
        "total_distance_m": total_distance_m, "order_source": order_source, "warnings": warnings,
        "failed_images": failed_images or [], "n_cache_hits": n_cache_hits,
        "images": [asdict(img) for img in images],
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
    ingested: dict[str, tuple[ingest_service.RouteManifest, list[str]]] = {}
    results: dict[str, dict] = {}
    for route in routes:
        try:
            manifest = ingest_service.parse_source_manifest(route.manifest_raw)
            manifest_out = ingest_service.build_manifest(
                [(img.filename, img.exif) for img in route.images], manifest, order=order, spacing_m=spacing_m
            )
            ingested[route.name] = (manifest_out, route.warnings + ingest_service.validate(manifest_out))
        except Exception as e:  # noqa: BLE001 — error ของ route เดียวต้องไม่ล้ม job
            results[route.name] = _failed_route(route.name, str(e), len(route.images), list(route.warnings))

    # 2) Gemini ครั้งเดียวสำหรับทุก route ที่ ingest ผ่าน
    features: dict[tuple[str, str], dict] = {}
    failed: dict[tuple[str, str], str] = {}
    cached: set[tuple[str, str]] = set()
    if use_ai and ingested:
        prepared = {
            (route.name, img.filename): (img.sha256, img.resized)
            for route in routes
            if route.name in ingested
            for img in route.images
        }
        if prepared:
            features, vision_failed, cached = vision.extract_all(prepared, concurrency, on_progress, use_cache)
            failed.update(vision_failed)
    elif on_progress:
        for name, (manifest_out, _) in ingested.items():
            on_progress(name, len(manifest_out.images), len(manifest_out.images))

    # 3) segment ทีละ route
    for route in routes:
        if route.name not in ingested:
            continue
        manifest_out, route_warnings = ingested[route.name]
        images = manifest_out.images
        failed_images = [{"filename": f, "error": err} for (r, f), err in failed.items() if r == route.name]
        if use_ai:
            route_features = {f: feat for (r, f), feat in features.items() if r == route.name}
            images = vision.merge(images, route_features)
            if not images:
                results[route.name] = _failed_route(
                    route.name, "สกัด features ไม่สำเร็จทุกรูปใน route นี้", len(route.images), route_warnings
                )
                results[route.name]["failed_images"] = failed_images
                continue
        try:
            results[route.name] = build_route_result(
                route.name, images, params,
                n_images=len(route.images), total_distance_m=manifest_out.total_distance_m,
                order_source=manifest_out.order_source, warnings=route_warnings,
                failed_images=failed_images,
                n_cache_hits=sum(1 for (r, _) in cached if r == route.name),
            )
        except Exception as e:  # noqa: BLE001
            results[route.name] = _failed_route(route.name, str(e), len(route.images), route_warnings)

    return _result([results[route.name] for route in routes], params, warnings)


# ------------------------------------------------------------------ resegment
def _route_images(images: list[dict]) -> list[ImageRecord]:
    """`images[]` ของผลรอบก่อน → ImageRecord (เรียงตาม seq) — field ที่ไม่รู้จักถูกข้าม."""
    if not images or any(img.get("filename") is None or img.get("cum_distance_m") is None for img in images):
        raise ValueError("images[] ต้องมี filename และ cum_distance_m ทุกรูป")
    out = []
    for img in sorted(images, key=lambda i: i.get("seq") or 0):
        data = {k: v for k, v in img.items() if k in _IMAGE_FIELDS}
        if isinstance(data.get("timestamp"), str):
            data["timestamp"] = datetime.fromisoformat(data["timestamp"])
        out.append(ImageRecord(**data))
    return out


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
            records = _route_images(images)
            results.append(
                build_route_result(
                    name, records, params,
                    n_images=route.get("n_images") or len(images),
                    total_distance_m=route.get("total_distance_m", records[-1].cum_distance_m),
                    order_source=route.get("order_source"), warnings=[],
                    failed_images=route.get("failed_images"),
                )
            )
        except Exception as e:  # noqa: BLE001
            results.append(_failed_route(name, route.get("error") or str(e), route.get("n_images") or len(images), []))
    return _result(results, params, None)
