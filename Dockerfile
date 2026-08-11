# Backend (FastAPI) — heat_pipeline
FROM python:3.12-slim

WORKDIR /app

# ติดตั้ง uv (จัดการ dependency ตาม pyproject.toml/uv.lock)
RUN pip install --no-cache-dir uv

# ติดตั้ง dependencies ก่อน copy โค้ด — แก้โค้ดแล้ว rebuild จะใช้ layer cache เดิม
# ไม่ต้องโหลดจาก PyPI ใหม่ทุกครั้ง (--frozen ใช้ uv.lock ตรงๆ ไม่ resolve ใหม่)
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY heat_pipeline ./heat_pipeline
RUN uv sync --frozen --no-dev

# cache รูปที่ดาวน์โหลดจาก S3 ชั่วคราว — mount volume ทับ path นี้ใน compose
ENV LOCAL_CACHE_DIR=/app/.cache
RUN mkdir -p /app/.cache

EXPOSE 8000
CMD ["uv", "run", "heat-api"]
