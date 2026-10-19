import io
from datetime import datetime

import pytest
from PIL import Image

_EXIF_DATETIME = 306  # DateTime (IFD0) — read_exif ใช้เป็น fallback ของ DateTimeOriginal


@pytest.fixture
def jpeg_bytes():
    """สร้างรูป JPEG เล็กๆ ใน memory — ใส่ `taken_at` เพื่อฝังเวลาถ่ายใน EXIF (ไม่ใส่ = ไม่มี EXIF)."""

    def make(taken_at: datetime | None = None) -> bytes:
        buf = io.BytesIO()
        img = Image.new("RGB", (8, 8))
        if taken_at is None:
            img.save(buf, format="JPEG")
        else:
            exif = Image.Exif()
            exif[_EXIF_DATETIME] = taken_at.strftime("%Y:%m:%d %H:%M:%S")
            img.save(buf, format="JPEG", exif=exif)
        return buf.getvalue()

    return make
