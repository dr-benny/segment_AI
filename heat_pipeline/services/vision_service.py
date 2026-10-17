"""Phase 3 — Vision: สกัด features รายรูปด้วย Google Gemini.

`_extract_one_async` ยิงแบบ async (client.aio + semaphore คุมจำนวนพร้อมกัน) พร้อม retry/backoff ต่อรูป.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import time
from pathlib import Path

from google import genai
from google.genai import types
from PIL import Image

from ..config import CONFIG
from ..models import FEATURE_SCHEMA

# responseSchema สำหรับ Gemini structured output — บังคับรูปทรง JSON ตรง
_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "shade_ratio_visible": {"type": "number"},
        "sky_view_factor_proxy": {"type": "number"},
        "path_width_class": {"type": "string", "enum": ["narrow", "medium", "wide"]},
        "boundary_type": {"type": "string", "enum": ["enclosed", "semi_open", "open"]},
        "surface_type": {"type": "string", "enum": ["asphalt", "concrete", "soil", "broken", "grass", "mixed"]},
        "drainage": {"type": "string", "enum": ["present", "none", "unknown"]},
        "land_use": {
            "type": "string",
            "enum": ["residential", "commercial", "market", "vacant", "institutional", "mixed"],
        },
        "risk_pattern": {"type": "string", "enum": ["heat_dominant", "flood_dominant", "mixed", "none"]},
        "landmark_detected": {
            "type": "string",
            "enum": ["intersection", "turn", "bridge", "alley_entrance", "bus_stop", "canal_edge", "none"],
        },
        "obstruction": {"type": "boolean"},
        "greenery_level": {"type": "number"},
    },
    "required": list(FEATURE_SCHEMA.keys()),
    "propertyOrdering": list(FEATURE_SCHEMA.keys()),
}

# prompt แยกเป็นไฟล์ข้างนอก → แก้ได้ง่ายไม่ต้องแตะโค้ด (รันใหม่ก็มีผลทันที)
_DEFAULT_PROMPT_FILE = Path(__file__).resolve().parent.parent / "prompts" / "feature_extraction.md"

# ข้อความ user-turn (สั้น คงที่) — เนื้อ prompt หลักอยู่ที่ system จากไฟล์
_PROMPT = "Analyze this walking-path photo. Return only the JSON object."


def load_system_prompt() -> str:
    """อ่าน system prompt จากไฟล์ (VISION_PROMPT_FILE ถ้าตั้ง, ไม่งั้น default)."""
    path = Path(CONFIG.vision_prompt_file) if CONFIG.vision_prompt_file else _DEFAULT_PROMPT_FILE
    if not path.exists():
        raise FileNotFoundError(f"ไม่พบไฟล์ prompt: {path}")
    return path.read_text(encoding="utf-8").strip()


def _client() -> genai.Client:
    key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not key:
        raise SystemExit("ขาด GEMINI_API_KEY — ตั้งใน .env ก่อน")
    return genai.Client(api_key=key)


def _image_bytes(path: Path) -> bytes:
    with Image.open(path) as img:
        img = img.convert("RGB")
        edge = CONFIG.vision_max_edge_px
        if edge and max(img.size) > edge:
            img.thumbnail((edge, edge))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _parse_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if not m:
            raise
        return json.loads(m.group(0))


def _request_config(system_prompt: str) -> types.GenerateContentConfig:
    return types.GenerateContentConfig(
        system_instruction=system_prompt,
        temperature=CONFIG.vision_temperature,
        response_mime_type="application/json",
        response_schema=_RESPONSE_SCHEMA,
    )


def extract_one(client: genai.Client, path: Path, system_prompt: str | None = None, retries: int = 4) -> dict:
    """สกัด features รูปเดียว (sync) — ใช้ debug/ทดสอบรูปเดี่ยว."""
    system_prompt = system_prompt or load_system_prompt()
    img = _image_bytes(path)
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            resp = client.models.generate_content(
                model=CONFIG.vision_model,
                contents=[types.Part.from_bytes(data=img, mime_type="image/jpeg"), _PROMPT],
                config=_request_config(system_prompt),
            )
            return _parse_json(resp.text or "")
        except Exception as e:  # noqa: BLE001 — retry ทุก error ชั่วคราว
            last_err = e
            time.sleep(2 ** attempt)
    raise RuntimeError(f"สกัด features ล้มเหลว {path.name}: {last_err}")


async def _extract_one_async(
    client: genai.Client, path: Path, sem: asyncio.Semaphore, system_prompt: str, retries: int = 4
) -> dict:
    img = await asyncio.to_thread(_image_bytes, path)  # PIL เป็น blocking → โยนเข้า thread
    last_err: Exception | None = None
    async with sem:  # คุมจำนวน request ที่ยิงพร้อมกัน
        for attempt in range(retries):
            try:
                resp = await client.aio.models.generate_content(
                    model=CONFIG.vision_model,
                    contents=[types.Part.from_bytes(data=img, mime_type="image/jpeg"), _PROMPT],
                    config=_request_config(system_prompt),
                )
                return _parse_json(resp.text or "")
            except Exception as e:  # noqa: BLE001
                last_err = e
                await asyncio.sleep(2 ** attempt)  # exponential backoff (ไม่ block loop)
    raise RuntimeError(f"สกัด features ล้มเหลว {path.name}: {last_err}")
