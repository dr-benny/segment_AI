"""App factory — ประกอบ FastAPI + รวม router. เป็น REST API ล้วน — เปิด CORS ให้ client
ที่อยู่คนละ origin เรียกได้ (ตั้ง origin ผ่าน CORS_ORIGINS)."""

from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import protected, router
from .security import check_auth_config

# origin ที่อนุญาตให้เรียก API ข้าม origin ได้ — ตั้งเพิ่มผ่าน .env ได้ (คั่นด้วย comma)
# ค่าเริ่มต้นครอบคลุม dev server ฝั่ง client ที่ localhost:3000
_DEFAULT_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"
_CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", _DEFAULT_ORIGINS).split(",") if o.strip()]


def create_app() -> FastAPI:
    check_auth_config()  # ไม่มี API_KEYS และไม่ได้ตั้ง AUTH_DISABLED=true → หยุดตั้งแต่ตอนสตาร์ท
    app = FastAPI(
        title="Heat Survey Segmentation API",
        description="แบ่ง segment อัตโนมัติจากรูปสำรวจ heat exposure (Gemini vision + rule-based)",
        version="0.1.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    app.include_router(protected)
    return app


app = create_app()


def serve() -> None:
    """entrypoint สำหรับ `uv run heat-api`."""
    import uvicorn

    uvicorn.run("heat_pipeline.api.app:app", host="0.0.0.0", port=8000, reload=False)
