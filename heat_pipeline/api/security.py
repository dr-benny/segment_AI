"""API key — ทุก endpoint ยกเว้น /health ต้องส่ง header `X-API-Key` ที่ตรงกับค่าใน API_KEYS.

กันไม่ให้คนที่เข้าถึง URL ได้ใช้ Gemini key ของเรา. ค่าเริ่มต้นปลอดภัย: ไม่ตั้ง key = server ไม่สตาร์ท
(ยกเว้นตั้ง AUTH_DISABLED=true เองสำหรับ dev).
"""

from __future__ import annotations

import logging
import secrets

from fastapi import HTTPException, Security, status
from fastapi.security import APIKeyHeader

from ..config import CONFIG

log = logging.getLogger(__name__)

HEADER = "X-API-Key"
_api_key_header = APIKeyHeader(name=HEADER, auto_error=False, description="key จาก API_KEYS ใน .env ของ server")


def check_auth_config() -> None:
    """เรียกตอนสร้าง app — ไม่มี key และไม่ได้ปิด auth เอง = หยุดตั้งแต่ตอนสตาร์ท (ไม่เปิด API โล่งโดยไม่ตั้งใจ)."""
    if CONFIG.auth_disabled:
        log.warning("AUTH_DISABLED=true — API เปิดให้ทุกคนเรียกได้โดยไม่ต้องมี key (ใช้ตอน dev เท่านั้น)")
        return
    if not CONFIG.api_keys:
        raise RuntimeError(
            "ยังไม่ได้ตั้ง API_KEYS — ตั้งใน .env (คั่นด้วย comma ได้หลาย key) "
            "หรือตั้ง AUTH_DISABLED=true สำหรับ dev บนเครื่องตัวเอง"
        )


def require_api_key(key: str | None = Security(_api_key_header)) -> None:
    """dependency ของ endpoint ที่ต้องมี key — ไม่มี/ผิด → 401 (ไม่ log ค่า key)."""
    if CONFIG.auth_disabled:
        return
    provided = (key or "").encode()
    if not key or not any(secrets.compare_digest(provided, k.encode()) for k in CONFIG.api_keys):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"ต้องส่ง header {HEADER} ที่ถูกต้อง",
            headers={"WWW-Authenticate": "ApiKey"},
        )
