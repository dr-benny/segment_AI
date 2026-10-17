import io

import pytest
from PIL import Image


@pytest.fixture
def jpeg_bytes():
    """สร้างรูป JPEG เล็กๆ ใน memory (ไม่มี EXIF) — ไม่ต้องมีไฟล์รูปจริงใน repo."""

    def make() -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (8, 8)).save(buf, format="JPEG")
        return buf.getvalue()

    return make
