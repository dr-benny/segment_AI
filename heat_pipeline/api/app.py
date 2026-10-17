"""App factory — ประกอบ FastAPI + รวม router. เป็น REST API ล้วน — หน้าเว็บ (frontend)
แยกไปเป็น Next.js ใน web/ แล้ว เสิร์ฟกันคนละ origin/port จึงต้องเปิด CORS ให้เรียกข้าม origin ได้."""

from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .routes import router

# origin ที่อนุญาตให้เรียก API ข้าม origin ได้ — ตั้งเพิ่มผ่าน .env ได้ (คั่นด้วย comma)
# ค่าเริ่มต้นครอบคลุม Next.js dev server (localhost:3000)
_DEFAULT_ORIGINS = "http://localhost:3000,http://127.0.0.1:3000"
_CORS_ORIGINS = [o.strip() for o in os.getenv("CORS_ORIGINS", _DEFAULT_ORIGINS).split(",") if o.strip()]


def create_app() -> FastAPI:
    app = FastAPI(
        title="Heat Survey Segmentation API",
        description="แบ่ง segment อัตโนมัติจากรูปสำรวจ heat exposure บน S3 (Gemini vision + rule-based)",
        version="0.1.0",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    return app


app = create_app()


def serve() -> None:
    """entrypoint สำหรับ `uv run heat-api`."""
    import uvicorn

    uvicorn.run("heat_pipeline.api.app:app", host="0.0.0.0", port=8000, reload=False)
