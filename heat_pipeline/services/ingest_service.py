"""Phase 2 — Ingest (ทีละ route): EXIF+GPS → เรียงลำดับ → ระยะสะสม → manifest."""

from __future__ import annotations

import io
import json
import math
import re
from datetime import datetime

import pandas as pd
from PIL import ExifTags, Image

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


def _interpolate_missing_gps(df: pd.DataFrame) -> pd.DataFrame:
    # coerce เป็น numeric ก่อน — คอลัมน์ที่เป็น None ล้วน (ไม่มี EXIF GPS เลย) จะได้ dtype
    # เป็น object ซึ่ง .interpolate() ใช้ไม่ได้ (raise TypeError); ถ้าไม่มีพิกัดเลยจะเหลือ NaN ทั้งคอลัมน์
    df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
    df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
    df["gps_interpolated"] = df["lat"].isna() | df["lon"].isna()
    df["lat"] = df["lat"].interpolate(limit_direction="both")
    df["lon"] = df["lon"].interpolate(limit_direction="both")
    return df


def _natural_key(filename: str) -> list:
    """natural sort: ตัวเลขในชื่อเทียบเป็นจำนวน (2.jpg < 10.jpg) แทนเทียบทีละตัวอักษร."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", filename.lower())]


def _order(df: pd.DataFrame, order: str) -> tuple[pd.DataFrame, str]:
    """เรียงรูปใน route ตาม `order` → (df ที่เรียงแล้ว, order_source).

    auto: ใช้แหล่งแรกที่ครอบคลุมทุกรูป — ลำดับใน manifest → EXIF ระดับวินาที (ไม่ซ้ำกัน) → ชื่อไฟล์.
    timestamp ระดับเดือน (manifest/ชื่อไฟล์) ไม่ใช้เรียงเลย เพราะทั้ง route มักได้ค่าเดียวกัน.
    """
    if order not in ORDER_MODES:
        raise ValueError(f"order ต้องเป็นหนึ่งใน {', '.join(ORDER_MODES)} (ได้ {order!r})")

    exif_time = df["ts_precision"] == "second"
    if order == "auto":
        if df["manifest_order"].notna().all():
            order = "manifest"
        elif exif_time.all() and df["timestamp"].is_unique:
            order = "timestamp"
        else:
            order = "filename"
    elif order == "timestamp" and not exif_time.all():
        missing = df.loc[~exif_time, "filename"].tolist()
        raise ValueError(f"order=timestamp แต่ {len(missing)} รูปไม่มี EXIF DateTimeOriginal: {', '.join(missing[:5])}")

    keys = {
        "manifest": lambda r: (r["manifest_order"], _natural_key(r["filename"])),
        "timestamp": lambda r: (r["timestamp"], _natural_key(r["filename"])),
        "filename": lambda r: _natural_key(r["filename"]),
        "upload": lambda r: r["upload_index"],
    }
    rows = df.to_dict("records")
    idx = sorted(range(len(rows)), key=lambda i: keys[order](rows[i]))
    source = {"timestamp": "exif_time"}.get(order, order)
    return df.iloc[idx].reset_index(drop=True), source


def build_manifest(
    images: list[tuple[str, bytes]],
    source_manifest: dict[str, dict] | None = None,
    order: str = "auto",
    spacing_m: float | None = None,
) -> pd.DataFrame:
    """images = [(filename, bytes)] ของ route เดียว ตามลำดับที่ client ส่งมา; source_manifest = ผลจาก
    parse_source_manifest(); order = auto|upload|filename|timestamp (ดู `_order`).

    spacing_m: ระยะสมมติต่อรูป (เมตร) ใช้เฉพาะ route ที่มีรูปที่มีพิกัดจริงไม่ถึง 2 รูป —
    ไม่ส่งมาแล้ว route ไม่มีพิกัด → ValueError (ไม่งั้นระยะเป็น 0 หมด ได้ segment เดียวแบบเงียบๆ).

    คืน DataFrame ที่เรียงแล้ว มีคอลัมน์ `seq` (1, 2, 3, …) และ `df.attrs["order_source"]`
    (manifest / exif_time / filename / upload).
    """
    if not images:
        raise ValueError("ไม่มีรูปให้ ingest")
    if spacing_m is not None and spacing_m <= 0:
        raise ValueError(f"spacing_m ต้องมากกว่า 0 (ได้ {spacing_m})")
    source_manifest = source_manifest or {}

    rows = []
    for upload_index, (filename, data) in enumerate(images):
        exif = read_exif(data)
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

    df = pd.DataFrame(rows)
    # coerce เป็น datetime — ถ้าไม่มี EXIF timestamp เลย คอลัมน์จะเป็น object (None ล้วน)
    # ซึ่ง .diff()/.dt ใช้ไม่ได้ (raise TypeError); coerce แล้วจะได้ NaT แทน ใช้ต่อได้ปกติ
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df, order_source = _order(df, order)
    df = df.drop(columns=["manifest_order", "upload_index"])
    df.insert(0, "seq", range(1, len(df) + 1))

    # นับรูปที่มีพิกัดจริงก่อน interpolate — ไม่ถึง 2 รูปแปลว่าคำนวณระยะทางจริงไม่ได้
    n_real = int((df["gps_source"] != "none").sum())
    if len(df) > 1 and n_real < 2:
        if spacing_m is None:
            raise ValueError(
                f"route นี้มีรูปที่มีพิกัดจริงแค่ {n_real} จาก {len(df)} รูป จึงคำนวณระยะทางไม่ได้ — แก้ได้โดย: "
                "เปิด GPS ให้รูปมีพิกัดใน EXIF, แนบ <route>.manifest ที่มี lat/lng, "
                "ตั้งชื่อไฟล์แบบ {seq}_{YYYY-MM}_{lat}_{lon}_h{heading}.jpg, "
                "หรือส่ง spacing_m (ระยะห่างโดยประมาณต่อรูป เป็นเมตร)"
            )
        # ใช้ระยะสมมติตามลำดับรูป — รูปที่ไม่มีพิกัดไม่เดาพิกัดให้ (lat/lon ว่าง)
        df["lat"] = pd.to_numeric(df["lat"], errors="coerce")
        df["lon"] = pd.to_numeric(df["lon"], errors="coerce")
        df["gps_interpolated"] = False
        df.loc[df["gps_source"] == "none", "gps_source"] = "assumed_spacing"
        df["cum_distance_m"] = [round(i * spacing_m, 2) for i in range(len(df))]
        df.attrs["spacing_m"] = spacing_m
    else:
        df = _interpolate_missing_gps(df)
        cum = [0.0]
        for i in range(1, len(df)):
            prev, cur = df.iloc[i - 1], df.iloc[i]
            step = 0.0
            if pd.notna(prev["lat"]) and pd.notna(cur["lat"]):
                step = haversine_m(prev["lat"], prev["lon"], cur["lat"], cur["lon"])
            cum.append(cum[-1] + step)
        df["cum_distance_m"] = [round(c, 2) for c in cum]
    # ช่องว่างเวลาคิดจาก EXIF ระดับวินาทีเท่านั้น — ระดับเดือนจะได้ช่องว่างหลอกเป็นสิบวัน
    exif_ts = df["timestamp"].where(df["ts_precision"] == "second")
    df["time_gap_s"] = exif_ts.diff().dt.total_seconds()
    df.attrs["order_source"] = order_source
    return df


def validate(df: pd.DataFrame) -> list[str]:
    warnings: list[str] = []
    n_from_manifest = int((df["gps_source"] == "manifest_json").sum())
    if n_from_manifest:
        warnings.append(f"{n_from_manifest} รูปไม่มี GPS ใน EXIF — ใช้พิกัดจาก manifest.json ต้นฉบับแทน")
    n_from_filename = int((df["gps_source"] == "filename").sum())
    if n_from_filename:
        warnings.append(f"{n_from_filename} รูปไม่มี GPS ใน EXIF/manifest.json — ใช้พิกัดที่ฝังในชื่อไฟล์แทน")
    n_assumed = int((df["gps_source"] == "assumed_spacing").sum())
    if n_assumed:
        warnings.append(
            f"{n_assumed} รูปไม่มีพิกัด — ใช้ระยะสมมติ {df.attrs.get('spacing_m')} m ต่อรูปตามลำดับแทนระยะจริง"
        )
    n_interp = int(df["gps_interpolated"].sum())
    if n_interp:
        warnings.append(f"เติม GPS ให้ {n_interp} รูปที่หาไม่เจอทั้ง EXIF, manifest.json, และชื่อไฟล์ (interpolate จากรูปข้างเคียง)")
    for _, r in df[df["time_gap_s"] > 30 * 60].iterrows():
        warnings.append(f"timestamp กระโดด {r['time_gap_s'] / 60:.0f} นาที ก่อน {r['filename']} — อาจคนละ session")
    n_no_ts = int(df["timestamp"].isna().sum())
    if n_no_ts:
        warnings.append(f"{n_no_ts} รูปไม่มี DateTimeOriginal")
    return warnings
