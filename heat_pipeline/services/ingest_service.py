"""Phase 2 — Ingest (ทีละ route): EXIF+GPS → เรียงลำดับ → ระยะสะสม → manifest."""

from __future__ import annotations

import io
import json
import math
import re
from datetime import datetime

from PIL import ExifTags, Image

from ..models import ImageRecord, RouteManifest

_EXIF_TAGS = {v: k for k, v in ExifTags.TAGS.items()}
_GPS_TAGS = {v: k for k, v in ExifTags.GPSTAGS.items()}

# บาง survey ถ่ายด้วยเครื่องมือที่ EXIF GPS ถูก strip ทิ้ง แต่ฝัง lat/lon/เวลา (ระดับเดือน)
# ไว้ในชื่อไฟล์แทน เช่น 0001_2025-12_13.749199_100.531266_h188.jpg (seq_YYYY-MM_lat_lon_hHEADING)
# ใช้เป็น fallback เมื่อ EXIF ไม่มีพิกัด/เวลาให้
_FILENAME_GEO_PATTERN = re.compile(
    r"^\d+_(?P<year>\d{4})-(?P<month>\d{2})_(?P<lat>-?\d+\.\d+)_(?P<lon>-?\d+\.\d+)_h\d+\.\w+$",
    re.IGNORECASE,
)

ORDER_MODES = ("auto", "upload", "filename", "timestamp")


def parse_filename_geo(filename: str) -> dict:
    """สำรอง lat/lon/เวลา (คร่าวๆ ระดับเดือน) จากชื่อไฟล์ — คืน {} ถ้าไม่ตรง pattern."""
    m = _FILENAME_GEO_PATTERN.match(filename)
    if not m:
        return {}
    return {
        "timestamp": datetime(int(m["year"]), int(m["month"]), 1),
        "lat": float(m["lat"]),
        "lon": float(m["lon"]),
    }


def parse_source_manifest(raw: str | None) -> dict[str, dict]:
    """parse manifest.json ต้นฉบับที่ client แนบมา (ถ้ามี) — เครื่องมือบางตัวที่ใช้ดึงรูป
    (เช่น Google Street View scraper) แนบไฟล์นี้มาด้วย มี lat/lng/date ต่อรูปเป็น JSON
    โครงสร้างชัดเจน แม่นและปลอดภัยกว่าการ regex แกะจากชื่อไฟล์ — ใช้เป็น fallback ก่อนชื่อไฟล์

    คืน dict คีย์ด้วยชื่อไฟล์ -> {"lat","lon","timestamp","order"} (มีเท่าที่ parse ได้); คืน {} ถ้าไม่มีไฟล์นี้.
    `order` = `seq` ของ record ถ้ามี ไม่งั้นใช้ตำแหน่งใน array — ใช้เรียงรูปตอน order=auto
    """
    if not raw:
        return {}
    try:
        records = json.loads(raw)
    except json.JSONDecodeError:
        return {}

    out: dict[str, dict] = {}
    for position, r in enumerate(records):
        filename = r.get("file")
        if not filename:
            continue
        seq = r.get("seq")
        entry: dict = {"order": seq if isinstance(seq, (int, float)) and not isinstance(seq, bool) else position}
        if r.get("lat") is not None and r.get("lng") is not None:
            entry["lat"] = float(r["lat"])
            entry["lon"] = float(r["lng"])
        date_str = r.get("date")  # รูปแบบ "YYYY-MM" — ระดับเดือนเท่านั้น
        if date_str:
            try:
                year, month = date_str.split("-")
                entry["timestamp"] = datetime(int(year), int(month), 1)
            except (ValueError, AttributeError):
                pass
        out[filename] = entry
    return out


def _to_deg(value, ref) -> float | None:
    try:
        d, m, s = (float(x) for x in value)
    except (TypeError, ValueError):
        return None
    deg = d + m / 60 + s / 3600
    return -deg if ref in ("S", "W") else deg


def read_exif(data: bytes) -> dict:
    """คืน {'timestamp', 'lat', 'lon'} จาก bytes ของรูป — ค่าที่หาไม่เจอเป็น None."""
    out: dict = {"timestamp": None, "lat": None, "lon": None}
    with Image.open(io.BytesIO(data)) as img:
        exif = img.getexif()
        if not exif:
            return out
        dt_raw = exif.get(_EXIF_TAGS.get("DateTimeOriginal")) or exif.get(_EXIF_TAGS.get("DateTime"))
        if dt_raw:
            try:
                out["timestamp"] = datetime.strptime(dt_raw, "%Y:%m:%d %H:%M:%S")
            except ValueError:
                pass
        gps = exif.get_ifd(_EXIF_TAGS.get("GPSInfo", 34853))
        if gps:
            out["lat"] = _to_deg(gps.get(_GPS_TAGS["GPSLatitude"]), gps.get(_GPS_TAGS["GPSLatitudeRef"]))
            out["lon"] = _to_deg(gps.get(_GPS_TAGS["GPSLongitude"]), gps.get(_GPS_TAGS["GPSLongitudeRef"]))
    return out


def haversine_m(lat1, lon1, lat2, lon2) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dlmb = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlmb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _interpolate(values: list[float | None]) -> list[float | None]:
    """เติมค่าที่หายตามตำแหน่ง — ช่วงกลางเป็นเส้นตรงระหว่างเพื่อนบ้าน, ปลายสองข้างใช้ค่าที่ใกล้ที่สุด.

    ไม่มีค่าเลยสักตัว → คืน None ทั้งหมด.
    """
    known = [i for i, v in enumerate(values) if v is not None]
    if not known:
        return list(values)
    out = list(values)
    for i, v in enumerate(values):
        if v is not None:
            continue
        before = [k for k in known if k < i]
        after = [k for k in known if k > i]
        if not before:
            out[i] = values[after[0]]
        elif not after:
            out[i] = values[before[-1]]
        else:
            a, b = before[-1], after[0]
            out[i] = values[a] + (values[b] - values[a]) * (i - a) / (b - a)
    return out


def _natural_key(filename: str) -> list:
    """natural sort: ตัวเลขในชื่อเทียบเป็นจำนวน (2.jpg < 10.jpg) แทนเทียบทีละตัวอักษร."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", filename.lower())]


def _order(rows: list[dict], order: str) -> tuple[list[dict], str]:
    """เรียงรูปใน route ตาม `order` → (rows ที่เรียงแล้ว, order_source).

    auto: ใช้แหล่งแรกที่ครอบคลุมทุกรูป — ลำดับใน manifest → EXIF ระดับวินาที (ไม่ซ้ำกัน) → ชื่อไฟล์.
    timestamp ระดับเดือน (manifest/ชื่อไฟล์) ไม่ใช้เรียงเลย เพราะทั้ง route มักได้ค่าเดียวกัน.
    """
    if order not in ORDER_MODES:
        raise ValueError(f"order ต้องเป็นหนึ่งใน {', '.join(ORDER_MODES)} (ได้ {order!r})")

    exif_time = [r["ts_precision"] == "second" for r in rows]
    if order == "auto":
        timestamps = [r["timestamp"] for r in rows]
        if all(r["manifest_order"] is not None for r in rows):
            order = "manifest"
        elif all(exif_time) and len(set(timestamps)) == len(timestamps):
            order = "timestamp"
        else:
            order = "filename"
    elif order == "timestamp" and not all(exif_time):
        missing = [r["filename"] for r, ok in zip(rows, exif_time) if not ok]
        raise ValueError(f"order=timestamp แต่ {len(missing)} รูปไม่มี EXIF DateTimeOriginal: {', '.join(missing[:5])}")

    keys = {
        "manifest": lambda r: (r["manifest_order"], _natural_key(r["filename"])),
        "timestamp": lambda r: (r["timestamp"], _natural_key(r["filename"])),
        "filename": lambda r: _natural_key(r["filename"]),
        "upload": lambda r: r["upload_index"],
    }
    source = {"timestamp": "exif_time"}.get(order, order)
    return sorted(rows, key=keys[order]), source


def build_manifest(
    images: list[tuple[str, dict]],
    source_manifest: dict[str, dict] | None = None,
    order: str = "auto",
    spacing_m: float | None = None,
) -> RouteManifest:
    """images = [(filename, exif)] ของ route เดียว ตามลำดับที่ client ส่งมา — exif = ผลจาก read_exif() ที่อ่านไว้
    ตอนรับรูป (ไม่ต้องถือ bytes ต้นฉบับไว้); source_manifest = ผลจาก
    parse_source_manifest(); order = auto|upload|filename|timestamp (ดู `_order`).

    spacing_m: ระยะสมมติต่อรูป (เมตร) ใช้เฉพาะ route ที่มีรูปที่มีพิกัดจริงไม่ถึง 2 รูป —
    ไม่ส่งมาแล้ว route ไม่มีพิกัด → ValueError (ไม่งั้นระยะเป็น 0 หมด ได้ segment เดียวแบบเงียบๆ).

    คืน RouteManifest: รูปที่เรียงแล้ว (`seq` 1, 2, 3, …) + `order_source` (manifest / exif_time / filename / upload).
    """
    if not images:
        raise ValueError("ไม่มีรูปให้ ingest")
    if spacing_m is not None and spacing_m <= 0:
        raise ValueError(f"spacing_m ต้องมากกว่า 0 (ได้ {spacing_m})")
    source_manifest = source_manifest or {}

    rows = []
    for upload_index, (filename, exif_in) in enumerate(images):
        exif = dict(exif_in)
        ts_precision = "second" if exif["timestamp"] is not None else None
        # แยก order ออกก่อน — entry ที่เหลือใช้เป็น fallback พิกัด/เวลา
        from_manifest = dict(source_manifest.get(filename, {}))
        manifest_order = from_manifest.pop("order", None)
        from_filename = parse_filename_geo(filename)
        gps_source = "exif" if exif["lat"] is not None and exif["lon"] is not None else "none"
        if gps_source == "none":
            # พิกัด: EXIF (ข้างบน) → manifest.json ต้นฉบับ → ชื่อไฟล์ — เลือกแหล่งแรกที่มีทั้ง lat และ lon
            # (manifest ที่มีแค่ date จึงไม่บังพิกัดในชื่อไฟล์ และไม่ถูกนับเป็น manifest_json)
            for source, candidate in (("manifest_json", from_manifest), ("filename", from_filename)):
                if candidate.get("lat") is not None and candidate.get("lon") is not None:
                    exif["lat"], exif["lon"], gps_source = candidate["lat"], candidate["lon"], source
                    break
        if exif["timestamp"] is None:
            fallback_ts = from_manifest.get("timestamp") or from_filename.get("timestamp")
            if fallback_ts is not None:
                exif["timestamp"] = fallback_ts
                ts_precision = "month"
        rows.append(
            {
                "filename": filename,
                "gps_source": gps_source,
                **exif,
                "ts_precision": ts_precision,
                "manifest_order": manifest_order,
                "upload_index": upload_index,
            }
        )

    rows, order_source = _order(rows, order)

    # นับรูปที่มีพิกัดจริงก่อน interpolate — ไม่ถึง 2 รูปแปลว่าคำนวณระยะทางจริงไม่ได้
    n_real = sum(1 for r in rows if r["gps_source"] != "none")
    use_spacing = len(rows) > 1 and n_real < 2
    if use_spacing:
        if spacing_m is None:
            raise ValueError(
                f"route นี้มีรูปที่มีพิกัดจริงแค่ {n_real} จาก {len(rows)} รูป จึงคำนวณระยะทางไม่ได้ — แก้ได้โดย: "
                "เปิด GPS ให้รูปมีพิกัดใน EXIF, แนบ <route>.manifest ที่มี lat/lng, "
                "ตั้งชื่อไฟล์แบบ {seq}_{YYYY-MM}_{lat}_{lon}_h{heading}.jpg, "
                "หรือส่ง spacing_m (ระยะห่างโดยประมาณต่อรูป เป็นเมตร)"
            )
        # ใช้ระยะสมมติตามลำดับรูป — รูปที่ไม่มีพิกัดไม่เดาพิกัดให้ (lat/lon ว่าง)
        lats = [r["lat"] for r in rows]
        lons = [r["lon"] for r in rows]
        interpolated = [False] * len(rows)
        sources = ["assumed_spacing" if r["gps_source"] == "none" else r["gps_source"] for r in rows]
        cum = [round(i * spacing_m, 2) for i in range(len(rows))]
    else:
        interpolated = [r["lat"] is None or r["lon"] is None for r in rows]
        lats = _interpolate([r["lat"] for r in rows])
        lons = _interpolate([r["lon"] for r in rows])
        sources = [r["gps_source"] for r in rows]
        total = 0.0
        cum = [0.0]
        for i in range(1, len(rows)):
            if lats[i - 1] is not None and lats[i] is not None:
                total += haversine_m(lats[i - 1], lons[i - 1], lats[i], lons[i])
            cum.append(round(total, 2))

    images = []
    for i, r in enumerate(rows):
        # ช่องว่างเวลาคิดจาก EXIF ระดับวินาทีของทั้งสองรูปเท่านั้น — ระดับเดือนจะได้ช่องว่างหลอกเป็นสิบวัน
        gap = None
        if i and r["ts_precision"] == "second" and rows[i - 1]["ts_precision"] == "second":
            gap = (r["timestamp"] - rows[i - 1]["timestamp"]).total_seconds()
        images.append(
            ImageRecord(
                seq=i + 1,
                filename=r["filename"],
                timestamp=r["timestamp"],
                ts_precision=r["ts_precision"],
                lat=lats[i],
                lon=lons[i],
                gps_source=sources[i],
                gps_interpolated=interpolated[i],
                cum_distance_m=cum[i],
                time_gap_s=gap,
            )
        )
    return RouteManifest(images, order_source, spacing_m if use_spacing else None)


def validate(route: RouteManifest) -> list[str]:
    images = route.images
    warnings: list[str] = []
    n_from_manifest = sum(1 for img in images if img.gps_source == "manifest_json")
    if n_from_manifest:
        warnings.append(f"{n_from_manifest} รูปไม่มี GPS ใน EXIF — ใช้พิกัดจาก manifest.json ต้นฉบับแทน")
    n_from_filename = sum(1 for img in images if img.gps_source == "filename")
    if n_from_filename:
        warnings.append(f"{n_from_filename} รูปไม่มี GPS ใน EXIF/manifest.json — ใช้พิกัดที่ฝังในชื่อไฟล์แทน")
    n_assumed = sum(1 for img in images if img.gps_source == "assumed_spacing")
    if n_assumed:
        warnings.append(f"{n_assumed} รูปไม่มีพิกัด — ใช้ระยะสมมติ {route.spacing_m} m ต่อรูปตามลำดับแทนระยะจริง")
    n_interp = sum(1 for img in images if img.gps_interpolated)
    if n_interp:
        warnings.append(f"เติม GPS ให้ {n_interp} รูปที่หาไม่เจอทั้ง EXIF, manifest.json, และชื่อไฟล์ (interpolate จากรูปข้างเคียง)")
    for img in images:
        if img.time_gap_s is not None and img.time_gap_s > 30 * 60:
            warnings.append(f"timestamp กระโดด {img.time_gap_s / 60:.0f} นาที ก่อน {img.filename} — อาจคนละ session")
    n_no_ts = sum(1 for img in images if img.timestamp is None)
    if n_no_ts:
        warnings.append(f"{n_no_ts} รูปไม่มี DateTimeOriginal")
    return warnings
