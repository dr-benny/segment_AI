"""ยิง callback บอก client ว่า job จบแล้ว — ส่งแค่ job_id/status, ไม่ส่ง result (client ไป GET /jobs/{id} เอง).

รันในเธรดแยกจาก job worker เสมอ (ดู jobs.py) เพื่อไม่ให้การ retry/backoff ถ่วง worker pool.
ความล้มเหลวของ callback ไม่ทำให้ job เปลี่ยนสถานะ — แค่ log แล้วปล่อย.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from ..config import CONFIG

log = logging.getLogger(__name__)

HEADER = "X-Callback-Secret"


class DisallowedCallbackHost(ValueError):
    """callback_url ชี้ไป host ที่ไม่ได้เปิดไว้ใน CALLBACK_ALLOWED_HOSTS — ชั้น API แปลงเป็น 422."""


def validate_callback_url(url: str) -> None:
    """ตรวจ scheme (http/https เท่านั้น) และ host (ต้องอยู่ใน CALLBACK_ALLOWED_HOSTS) — ไม่ผ่าน → DisallowedCallbackHost."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise DisallowedCallbackHost(f"callback_url {url!r} ไม่ใช่ URL http/https ที่ถูกต้อง")
    if parsed.hostname not in CONFIG.callback_allowed_hosts:
        raise DisallowedCallbackHost(
            f"host {parsed.hostname!r} ของ callback_url ไม่ได้รับอนุญาต "
            f"(ตั้งใน CALLBACK_ALLOWED_HOSTS ของ server ก่อน)"
        )


def send_callback(url: str, job_id: str, status: str) -> None:
    """ยิง POST ไป url พร้อม X-Callback-Secret และ {"job_id", "status"} — retry ด้วย exponential backoff.

    ไม่ raise ออกไป (เรียกจาก daemon thread) — ล้มเหลวครบจำนวนครั้งแล้วแค่ log.
    """
    body = json.dumps({"job_id": job_id, "status": status}).encode()
    attempts = CONFIG.callback_max_retries + 1
    for attempt in range(1, attempts + 1):
        request = urllib.request.Request(
            url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", HEADER: CONFIG.callback_secret},
        )
        try:
            with urllib.request.urlopen(request, timeout=CONFIG.callback_timeout_s) as resp:
                resp.read()
            return
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            log.warning("callback ไปยัง %s สำหรับ job %s ล้มเหลว (ครั้งที่ %d/%d): %s", url, job_id, attempt, attempts, e)
            if attempt < attempts:
                time.sleep(2 ** (attempt - 1))
    log.error("callback ไปยัง %s สำหรับ job %s ล้มเหลวครบ %d ครั้ง — เลิกลอง", url, job_id, attempts)
