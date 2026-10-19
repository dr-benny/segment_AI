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

# เรียกจาก .venv ตรงๆ — `uv run` จะ sync dev dependencies (pytest) ตอน container start และต้องต่อเน็ต
ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000
CMD ["heat-api"]
