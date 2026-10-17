"""S3 repository — data access ระดับ object (list / download / put / copy / delete)."""

from __future__ import annotations

import functools
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from ..config import CONFIG

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".heic", ".webp")


@functools.lru_cache(maxsize=1)
def client():
    return boto3.client("s3", region_name=CONFIG.region)


def _list_images(prefix: str, exclude_reserved: bool = False) -> list[str]:
    keys: list[str] = []
    paginator = client().get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=CONFIG.bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            if not key.lower().endswith(IMAGE_EXTS):
                continue
            if exclude_reserved and CONFIG.is_reserved_key(key):
                continue
            keys.append(key)
    return sorted(keys)


def list_raw_images() -> list[str]:
    """คืน key ของรูปดิบทั้งหมดใน <survey>/raw_images/ (เรียงตามชื่อ)."""
    return _list_images(CONFIG.raw_prefix)


def list_images_under(prefix: str) -> list[str]:
    """คืน key รูปทั้งหมดใต้ prefix ใดก็ได้ (ไม่กรอง reserved) — ใช้ browse รูปใน raw_images/ หรือ segment ใดก็ได้."""
    return _list_images(prefix)


def presigned_url(key: str, expires: int = 3600) -> str:
    """URL ชั่วคราวเปิดดูรูปตรงจาก S3 ได้โดยไม่ต้องเปิด bucket ให้ public."""
    return client().generate_presigned_url("get_object", Params={"Bucket": CONFIG.bucket, "Key": key}, ExpiresIn=expires)


def list_loose_images() -> list[str]:
    """คืน key ของรูปที่ยังตกค้างอยู่ตรง root ของ survey — ยังไม่ถูกจัดเข้า raw_images/

    (ไม่รวมรูปที่อยู่ใน raw_images/, segments/, _pipeline_outputs/ อยู่แล้ว)
    ใช้หาไฟล์ที่ต้อง migrate เข้า raw_images/ ก่อนเริ่ม ingest จริง.
    """
    return _list_images(CONFIG.root_prefix, exclude_reserved=True)


def count_images(prefix: str) -> int:
    """นับจำนวนรูปใต้ prefix ใดก็ได้ (ไม่ผูกกับ survey ที่ scope ไว้)."""
    return len(_list_images(prefix))


def list_survey_prefixes() -> list[str]:
    """คืนชื่อ survey (top-level "folder") ทั้งหมดใน bucket — ไม่ผูกกับ survey ที่ scope ไว้."""
    resp = client().list_objects_v2(Bucket=CONFIG.bucket, Delimiter="/")
    return sorted(p["Prefix"].rstrip("/") for p in resp.get("CommonPrefixes", []))


def list_subfolders(prefix: str) -> list[str]:
    """คืน key prefix ของ "โฟลเดอร์ย่อย" ใต้ prefix ที่ให้ (เช่น segments/segment_01_xxx/)."""
    resp = client().list_objects_v2(Bucket=CONFIG.bucket, Prefix=prefix, Delimiter="/")
    return sorted(p["Prefix"] for p in resp.get("CommonPrefixes", []))


def exists(key: str) -> bool:
    """เช็คว่า object นี้มีอยู่ไหม โดยไม่ต้องโหลดเนื้อหา (head_object)."""
    try:
        client().head_object(Bucket=CONFIG.bucket, Key=key)
        return True
    except ClientError as e:
        if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def download(key: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        client().download_file(CONFIG.bucket, key, str(dest))
    return dest


def put_text(key: str, text: str, content_type: str = "text/plain; charset=utf-8") -> None:
    client().put_object(Bucket=CONFIG.bucket, Key=key, Body=text.encode("utf-8"), ContentType=content_type)


def put_bytes(key: str, data: bytes, content_type: str) -> None:
    client().put_object(Bucket=CONFIG.bucket, Key=key, Body=data, ContentType=content_type)


def copy_object(src_key: str, dst_key: str) -> None:
    """server-side copy — ไม่โหลดลงเครื่อง เร็วและไม่เปลืองแบนด์วิดท์."""
    client().copy_object(Bucket=CONFIG.bucket, CopySource={"Bucket": CONFIG.bucket, "Key": src_key}, Key=dst_key)


def read_text(key: str) -> str | None:
    try:
        return client().get_object(Bucket=CONFIG.bucket, Key=key)["Body"].read().decode("utf-8")
    except client().exceptions.NoSuchKey:
        return None


def delete_prefix(prefix: str) -> int:
    """ลบทุก object ใต้ prefix (ใช้ล้าง segments/ เดิมก่อนรันใหม่). คืนจำนวนที่ลบ."""
    paginator = client().get_paginator("list_objects_v2")
    deleted = 0
    for page in paginator.paginate(Bucket=CONFIG.bucket, Prefix=prefix):
        batch = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if batch:
            client().delete_objects(Bucket=CONFIG.bucket, Delete={"Objects": batch})
            deleted += len(batch)
    return deleted
