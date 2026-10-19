"""Phase 3 — Vision: สกัด features รายรูปด้วย Google Gemini.

`extract_all()` รับรูปของทุก route ใน job: เช็ค feature cache ก่อน, รูปที่ hash ซ้ำส่ง Gemini ครั้งเดียว,
ที่เหลือยิงแบบ async ผ่าน semaphore เดียวทั้ง job (ทุก route ใช้คิว Gemini ร่วมกัน) พร้อม retry/backoff ต่อรูป.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

import pandas as pd
from google import genai
from google.genai import types
from PIL import Image

from ..config import CONFIG
from ..models import FEATURE_SCHEMA
from ..repositories import feature_key, get_feature_cache, image_sha256

# รูปหนึ่งรูปใน job อ้างด้วย (route, filename) — ชื่อไฟล์ซ้ำข้าม route ได้
ImageRef = tuple[str, str]
# progress callback: (route, done, total)
ProgressFn = Callable[[str, int, int], None]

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
        # RuntimeError ไม่ใช่ SystemExit — ถูกเรียกในเธรดของ job ซึ่งจับแค่ Exception (ไม่งั้น job ค้าง running)
        raise RuntimeError("ขาด GEMINI_API_KEY — ตั้งใน .env ก่อน")
    return genai.Client(api_key=key)


def _image_bytes(data: bytes) -> bytes:
    """ย่อรูปเป็น JPEG ด้านยาวไม่เกิน VISION_MAX_EDGE_PX (คุมค่า token) — รับและคืน bytes ไม่แตะ disk."""
    with Image.open(io.BytesIO(data)) as img:
        img = img.convert("RGB")
        edge = CONFIG.vision_max_edge_px
        if edge and max(img.size) > edge:
            img.thumbnail((edge, edge))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def prepare_image(data: bytes) -> tuple[str, bytes]:
    """(sha256 ของรูปต้นฉบับ, รูปที่ย่อแล้ว) — เรียกตอนรับรูป แล้วทิ้ง bytes ต้นฉบับได้เลย."""
    return image_sha256(data), _image_bytes(data)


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


def _cache_prompt(system_prompt: str) -> str:
    """ทุกอย่างที่มีผลกับคำตอบของ Gemini นอกจากรูป — แก้ prompt หรือ schema แล้ว cache key เปลี่ยนเอง."""
    return "\n".join([system_prompt, _PROMPT, json.dumps(_RESPONSE_SCHEMA, sort_keys=True)])


async def _extract_one_async(
    client: Any, img: bytes, name: str, sem: asyncio.Semaphore, system_prompt: str, retries: int = 4
) -> dict:
    """ส่งรูป (ย่อแล้ว) ให้ Gemini หนึ่งรูป — retry แบบ exponential backoff, ไม่ sleep หลังครั้งสุดท้าย."""
    last_err: Exception | None = None
    async with sem:  # คุมจำนวน request ที่ยิงพร้อมกันทั้ง job
        for attempt in range(retries):
            try:
                resp = await client.aio.models.generate_content(
                    model=CONFIG.vision_model,
                    contents=[types.Part.from_bytes(data=img, mime_type="image/jpeg"), _PROMPT],
                    config=_request_config(system_prompt),
                )
                return _parse_json(resp.text or "")
            except Exception as e:  # noqa: BLE001 — retry ทุก error ชั่วคราว
                last_err = e
                if attempt < retries - 1:
                    await asyncio.sleep(2 ** attempt)  # ไม่ block loop
    raise RuntimeError(f"สกัด features ล้มเหลว {name}: {last_err}")


async def _extract_all_async(
    images: dict[ImageRef, tuple[str, bytes]],
    concurrency: int,
    on_progress: ProgressFn | None,
    use_cache: bool,
    client: Any,
    system_prompt: str,
    retries: int,
) -> tuple[dict[ImageRef, dict], dict[ImageRef, str], set[ImageRef]]:
    cache = get_feature_cache()
    prompt = _cache_prompt(system_prompt)

    # รวมรูปที่ hash เดียวกัน (ทั้งใน route เดียวกันและข้าม route) → ส่ง Gemini ครั้งเดียวต่อ key
    groups: dict[str, list[ImageRef]] = defaultdict(list)
    for ref, (sha, _) in images.items():
        key = feature_key(
            sha,
            model=CONFIG.vision_model,
            prompt=prompt,
            max_edge=CONFIG.vision_max_edge_px,
            temperature=CONFIG.vision_temperature,
        )
        groups[key].append(ref)

    totals: dict[str, int] = defaultdict(int)
    for route, _ in images:
        totals[route] += 1
    done: dict[str, int] = defaultdict(int)

    def report(refs: list[ImageRef]) -> None:
        for route, _ in refs:
            done[route] += 1
            if on_progress:
                on_progress(route, done[route], totals[route])

    if on_progress:
        for route, total in totals.items():
            on_progress(route, 0, total)

    features: dict[ImageRef, dict] = {}
    failed: dict[ImageRef, str] = {}
    cached: set[ImageRef] = set()

    hits = cache.get_many(list(groups)) if use_cache else {}
    for key, value in hits.items():
        for ref in groups[key]:
            features[ref] = value
            cached.add(ref)
        report(groups[key])

    todo = [key for key in groups if key not in hits]
    if not todo:
        return features, failed, cached

    client = client or _client()  # สร้าง client เฉพาะตอนต้องเรียก Gemini จริง (hit หมด = ไม่ต้องมี key)
    sem = asyncio.Semaphore(concurrency)

    async def run(key: str) -> tuple[str, dict | None, str | None]:
        refs = groups[key]
        try:
            return key, await _extract_one_async(client, images[refs[0]][1], refs[0][1], sem, system_prompt, retries), None
        except Exception as e:  # noqa: BLE001 — รูปที่ fail ถาวร: บันทึก error แล้วไปต่อ
            return key, None, str(e)

    for coro in asyncio.as_completed([run(key) for key in todo]):
        key, value, error = await coro
        refs = groups[key]
        if value is not None:
            cache.set_many({key: value})  # เขียนทันทีที่ได้ — job พังกลางทาง รอบหน้าก็ยังได้ใช้
            for ref in refs:
                features[ref] = value
        else:
            for ref in refs:
                failed[ref] = error or "unknown error"
        report(refs)
    return features, failed, cached


def extract_all(
    images: dict[ImageRef, tuple[str, bytes]],
    concurrency: int | None = None,
    on_progress: ProgressFn | None = None,
    use_cache: bool = True,
    *,
    client: Any = None,
    system_prompt: str | None = None,
    retries: int = 4,
) -> tuple[dict[ImageRef, dict], dict[ImageRef, str], set[ImageRef]]:
    """สกัด features ของทุกรูปใน job → (features, failed, cached_keys) คีย์ด้วย (route, filename).

    images: (route, filename) -> (sha256 ของรูปต้นฉบับ, รูปที่ย่อแล้ว) — ได้จาก `prepare_image()`.
    use_cache=False: ไม่อ่าน cache (ยังเขียนผลใหม่ลงไป). failed: รูปที่สกัดไม่สำเร็จ -> ข้อความ error (ไม่ถูก cache).
    เรียกแบบ sync ได้จากเธรดของ job — ข้างในเปิด event loop เอง.
    """
    return asyncio.run(
        _extract_all_async(
            images,
            concurrency or CONFIG.vision_concurrency,
            on_progress,
            use_cache,
            client,
            system_prompt or load_system_prompt(),
            retries,
        )
    )


def merge(df: pd.DataFrame, features: dict[str, dict]) -> pd.DataFrame:
    """รวม manifest ของ route หนึ่งกับ features (filename -> features) → หนึ่งแถวต่อรูป.

    รูปที่ไม่มี features (สกัดไม่สำเร็จ) ถูกตัดออก — ถ้าเก็บไว้ ค่าว่างจะถูกนับเป็น "บริบทเปลี่ยน" แล้วตัด segment หลอก.
    คงลำดับและ `df.attrs` (เช่น order_source) ไว้.
    """
    feat_df = pd.DataFrame.from_dict(features, orient="index").reset_index(names="filename")
    if feat_df.empty:
        feat_df = pd.DataFrame(columns=["filename"])
    out = df.merge(feat_df, on="filename", how="inner").reset_index(drop=True)
    out.attrs = dict(df.attrs)
    return out
