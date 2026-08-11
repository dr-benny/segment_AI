"""Phase 2 — Ingest: EXIF+GPS → เรียงลำดับ → ระยะสะสม → manifest."""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from pathlib import Path

import pandas as pd
from PIL import ExifTags, Image

from ..config import CONFIG
from ..repositories import s3_repo, store

_EXIF_TAGS = {v: k for k, v in ExifTags.TAGS.items()}
_GPS_TAGS = {v: k for k, v in ExifTags.GPSTAGS.items()}

# บาง survey ถ่ายด้วยเครื่องมือที่ EXIF GPS ถูก strip ทิ้ง แต่ฝัง lat/lon/เวลา (ระดับเดือน)
# ไว้ในชื่อไฟล์แทน เช่น 0001_2025-12_13.749199_100.531266_h188.jpg (seq_YYYY-MM_lat_lon_hHEADING)
# ใช้เป็น fallback เมื่อ EXIF ไม่มีพิกัด/เวลาให้
_FILENAME_GEO_PATTERN = re.compile(
    r"^\d+_(?P<year>\d{4})-(?P<month>\d{2})_(?P<lat>-?\d+\.\d+)_(?P<lon>-?\d+\.\d+)_h\d+\.\w+$",
    re.IGNORECASE,
)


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


def load_source_manifest_json() -> dict[str, dict]:
    """อ่าน manifest.json ต้นฉบับที่ root ของ survey (ถ้ามี) — เครื่องมือบางตัวที่ใช้ดึงรูป
    (เช่น Google Street View scraper) แนบไฟล์นี้มาด้วย มี lat/lng/date ต่อรูปเป็น JSON
    โครงสร้างชัดเจน แม่นและปลอดภัยกว่าการ regex แกะจากชื่อไฟล์ — ใช้เป็น fallback ก่อนชื่อไฟล์

    คืน dict คีย์ด้วยชื่อไฟล์ -> {"lat","lon","timestamp"} (มีเท่าที่ parse ได้); คืน {} ถ้าไม่มีไฟล์นี้.
    """
    raw = s3_repo.read_text(f"{CONFIG.root_prefix}manifest.json")
    if not raw:
        return {}
    try:
        records = json.loads(raw)
    except json.JSONDecodeError:
        return {}

    out: dict[str, dict] = {}
    for r in records:
        filename = r.get("file")
        if not filename:
            continue
        entry: dict = {}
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


def read_exif(path: Path) -> dict:
    """คืน {'timestamp', 'lat', 'lon'} — ค่าที่หาไม่เจอเป็น None."""
    out: dict = {"timestamp": None, "lat": None, "lon": None}
    with Image.open(path) as img:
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


def _interpolate_missing_gps(df: pd.DataFrame) -> pd.DataFrame:
    # coerce เป็น numeric ก่อน — คอลัมน์ที่เป็น None ล้วน (ไม่มี EXIF GPS เลย) จะได้ dtype
    # เป็น object ซึ่ง .interpolate() ใช้ไม่ได้ (raise TypeError); ถ้าไม่มีพิกัดเลยจะเหลือ NaN ทั้งคอลัมน์
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
    df["gps_interpolated"] = df["lat"].isna() | df["lon"].isna()
    df["lat"] = df["lat"].interpolate(limit_direction="both")
    df["lon"] = df["lon"].interpolate(limit_direction="both")
    return df


def migrate_loose_images() -> int:
    """copy รูปที่ตกค้างอยู่ตรง root ของ survey เข้า raw_images/ (ตามแผนเดิม).

    ใช้ copy ไม่ใช่ move — ของเดิมที่ root ยังอยู่ (ไม่ลบ). idempotent: ข้ามไฟล์ที่ชื่อ
    ซ้ำกับที่มีใน raw_images/ อยู่แล้ว ไม่ copy ทับ/ซ้ำเวลา ingest รอบถัดไป. คืนจำนวนที่ copy จริง.
    """
    loose = s3_repo.list_loose_images()
    if not loose:
        return 0
    existing = {k.rsplit("/", 1)[-1] for k in s3_repo.list_raw_images()}
    migrated = 0
    for key in loose:
        filename = key.rsplit("/", 1)[-1]
        if filename in existing:
            continue
        s3_repo.copy_object(key, f"{CONFIG.raw_prefix}{filename}")
        migrated += 1
    return migrated


def build_manifest() -> pd.DataFrame:
    keys = s3_repo.list_raw_images()
    if not keys:
        raise FileNotFoundError(f"ไม่พบรูปใน s3://{CONFIG.bucket}/{CONFIG.raw_prefix}")

    source_manifest = load_source_manifest_json()  # โหลดครั้งเดียวนอกลูป ({} ถ้าไม่มีไฟล์)

    rows = []
    for key in keys:
        filename = key.rsplit("/", 1)[-1]
        local = s3_repo.download(key, CONFIG.cache_raw_dir / filename)
        exif = read_exif(local)
        gps_source = "exif" if exif["lat"] is not None and exif["lon"] is not None else "none"
        if exif["lat"] is None or exif["lon"] is None or exif["timestamp"] is None:
            # ลำดับความสำคัญ: EXIF (ทำไปแล้วข้างบน) → manifest.json ต้นฉบับ → ชื่อไฟล์ (regex)
            from_manifest = source_manifest.get(filename, {})
            fallback = from_manifest or parse_filename_geo(filename)
            if fallback and exif["lat"] is None and exif["lon"] is None:
                gps_source = "manifest_json" if from_manifest else "filename"
            exif["lat"] = exif["lat"] if exif["lat"] is not None else fallback.get("lat")
            exif["lon"] = exif["lon"] if exif["lon"] is not None else fallback.get("lon")
            exif["timestamp"] = exif["timestamp"] or fallback.get("timestamp")
        rows.append({"filename": filename, "key": key, "gps_source": gps_source, **exif})

    df = pd.DataFrame(rows)
    # coerce เป็น datetime — ถ้าไม่มี EXIF timestamp เลย คอลัมน์จะเป็น object (None ล้วน)
    # ซึ่ง .diff()/.dt ใช้ไม่ได้ (raise TypeError); coerce แล้วจะได้ NaT แทน ใช้ต่อได้ปกติ
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df["_has_ts"] = df["timestamp"].notna()
    df = df.sort_values(["_has_ts", "timestamp", "filename"], ascending=[False, True, True])
    df = df.drop(columns="_has_ts").reset_index(drop=True)
    df = _interpolate_missing_gps(df)

    cum = [0.0]
    for i in range(1, len(df)):
        prev, cur = df.iloc[i - 1], df.iloc[i]
        step = 0.0
        if pd.notna(prev["lat"]) and pd.notna(cur["lat"]):
            step = haversine_m(prev["lat"], prev["lon"], cur["lat"], cur["lon"])
        cum.append(cum[-1] + step)
    df["cum_distance_m"] = [round(c, 2) for c in cum]
    df["time_gap_s"] = df["timestamp"].diff().dt.total_seconds()
    return df


def validate(df: pd.DataFrame) -> list[str]:
    warnings: list[str] = []
    n_from_manifest = int((df["gps_source"] == "manifest_json").sum())
    if n_from_manifest:
        warnings.append(f"{n_from_manifest} รูปไม่มี GPS ใน EXIF — ใช้พิกัดจาก manifest.json ต้นฉบับแทน")
    n_from_filename = int((df["gps_source"] == "filename").sum())
    if n_from_filename:
        warnings.append(f"{n_from_filename} รูปไม่มี GPS ใน EXIF/manifest.json — ใช้พิกัดที่ฝังในชื่อไฟล์แทน")
    n_interp = int(df["gps_interpolated"].sum())
    if n_interp:
        warnings.append(f"เติม GPS ให้ {n_interp} รูปที่หาไม่เจอทั้ง EXIF, manifest.json, และชื่อไฟล์ (interpolate จากรูปข้างเคียง)")
    for _, r in df[df["time_gap_s"] > 30 * 60].iterrows():
        warnings.append(f"timestamp กระโดด {r['time_gap_s'] / 60:.0f} นาที ก่อน {r['filename']} — อาจคนละ session")
    n_no_ts = int(df["timestamp"].isna().sum())
    if n_no_ts:
        warnings.append(f"{n_no_ts} รูปไม่มี DateTimeOriginal (เรียงตามชื่อไฟล์แทน)")
    return warnings


def run() -> tuple[pd.DataFrame, list[str]]:
    """จัดรูปตกค้างเข้า raw_images/ ก่อน → สร้าง manifest → เซฟลง S3 → คืน (df, warnings)."""
    n_migrated = migrate_loose_images()
    df = build_manifest()
    warnings = validate(df)
    if n_migrated:
        warnings.insert(0, f"จัดรูป {n_migrated} ไฟล์จาก root เข้า raw_images/ ให้แล้ว (copy)")
    store.save_manifest(df)
    return df, warnings
