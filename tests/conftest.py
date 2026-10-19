import io
import os
from datetime import datetime

# ตั้งก่อน heat_pipeline ถูก import (CONFIG อ่าน env ครั้งเดียว) — test ไม่ขึ้นกับ .env / env ของเครื่อง
TEST_API_KEY = "test-key"
os.environ["API_KEYS"] = TEST_API_KEY
os.environ.pop("AUTH_DISABLED", None)

import pytest
from PIL import Image

_EXIF_DATETIME = 306  # DateTime (IFD0) — read_exif ใช้เป็น fallback ของ DateTimeOriginal


@pytest.fixture
def jpeg_bytes():
    """สร้างรูป JPEG ใน memory — `taken_at` ฝังเวลาถ่ายใน EXIF, `color` ทำให้ได้รูป (และ hash) ต่างกัน."""

    def make(taken_at: datetime | None = None, color: tuple[int, int, int] = (0, 0, 0), size=(8, 8)) -> bytes:
        buf = io.BytesIO()
        img = Image.new("RGB", size, color)
        if taken_at is None:
            img.save(buf, format="JPEG")
        else:
            exif = Image.Exif()
            exif[_EXIF_DATETIME] = taken_at.strftime("%Y:%m:%d %H:%M:%S")
            img.save(buf, format="JPEG", exif=exif)
        return buf.getvalue()

    return make
