"""โหลด config จาก .env — แหล่งความจริงเดียวของค่าตั้งทั้ง pipeline."""

from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


def _b(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in ("1", "true", "yes", "on")


def _list(name: str) -> tuple[str, ...]:
    return tuple(v.strip() for v in os.getenv(name, "").split(",") if v.strip())


@dataclass(frozen=True)
class Config:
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

    # ว่าง = เก็บ job ใน memory ของ process (ใช้ได้กับ uvicorn worker เดียว); ตั้งค่า = ใช้ Redis
    redis_url: str = os.getenv("REDIS_URL", "")
    # job record หายไปเองถ้าไม่มีการ update เกินเท่านี้ (วินาที) — นับใหม่ทุกครั้งที่ job อัปเดต
    job_ttl_s: int = _i("JOB_TTL_S", 900)
    # จำนวน job ที่รันพร้อมกันใน process นี้
    job_workers: int = _i("JOB_WORKERS", 2)

    # ผล Gemini ต่อรูปเก็บไว้นานเท่านี้ (วินาที, 7 วัน) — ส่งรูปเดิมซ้ำในช่วงนี้ไม่ต้องจ่าย API ใหม่
    feature_cache_ttl_s: int = _i("FEATURE_CACHE_TTL_S", 604800)
    # จำนวนรูปสูงสุดใน cache แบบ memory (~1 KB ต่อรูป) — เต็มแล้วไล่อันที่ไม่ได้ใช้นานที่สุดออก
    feature_cache_max_items: int = _i("FEATURE_CACHE_MAX_ITEMS", 50000)

    # จำกัดขนาด request ของ POST /segment (รวมทุก route) — เกิน = 413
    max_images: int = _i("MAX_IMAGES", 500)
    max_routes: int = _i("MAX_ROUTES", 50)
    # ขนาดสูงสุดต่อไฟล์รูป และต่อ request ทั้งก้อน (MB) — เกิน = 413
    max_image_mb: float = _f("MAX_IMAGE_MB", 20)
    max_request_mb: float = _f("MAX_REQUEST_MB", 1024)
    # job ที่รอคิว + กำลังรันพร้อมกันได้ใน process นี้ — เต็ม = 429 (แต่ละ job ถือรูปที่ย่อแล้วไว้ใน RAM)
    max_queued_jobs: int = _i("MAX_QUEUED_JOBS", 4)

    # key ที่ client ต้องส่งใน header X-API-Key (คั่นด้วย comma — มีหลาย key ไว้หมุนเปลี่ยนได้โดยไม่ต้องหยุดระบบ)
    api_keys: tuple[str, ...] = _list("API_KEYS")
    # true = ปิดการตรวจ key (ใช้ตอน dev เท่านั้น) — ไม่ตั้ง API_KEYS และไม่ตั้งค่านี้ = server ไม่ยอมสตาร์ท
    auth_disabled: bool = _b("AUTH_DISABLED")

    # ส่งไปใน header X-Callback-Secret ของ callback — client ใช้ค่านี้ตรวจว่า callback มาจากเราจริง
    callback_secret: str = os.getenv("CALLBACK_SECRET", "")
    # host ที่อนุญาตให้เป็นปลายทางของ callback_url (คั่นด้วย comma, ไม่มี scheme/port เช่น "api.example.com")
    # ว่าง = ไม่รับ callback_url ใดๆ (กัน SSRF — ต้องเปิดทางเองทีละ host)
    callback_allowed_hosts: tuple[str, ...] = _list("CALLBACK_ALLOWED_HOSTS")
    # timeout ต่อครั้งที่ยิง callback (วินาที)
    callback_timeout_s: float = _f("CALLBACK_TIMEOUT_S", 5)
    # ยิง callback ไม่สำเร็จ ลองใหม่ได้กี่ครั้ง (ไม่รวมครั้งแรก) ด้วย backoff แบบ exponential
    callback_max_retries: int = _i("CALLBACK_MAX_RETRIES", 3)


CONFIG = Config()
