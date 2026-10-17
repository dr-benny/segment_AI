"""Phase 3 — Vision: สกัด features รายรูปด้วย Google Gemini.

ยิงขนานกันแบบ async (client.aio + semaphore) — ไม่รอทีละรูป เร็วขึ้นหลายเท่า
เมื่อรูปเยอะ. คง resumable (เซฟเป็นระยะ) และ retry/backoff ต่อรูปไว้.
run() ยังเป็น sync (CLI/API/job เรียกได้เหมือนเดิม) — ข้างในรัน event loop เอง.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import time
from pathlib import Path

import pandas as pd
from google import genai
from google.genai import types
from PIL import Image

from ..config import CONFIG
from ..models import FEATURE_SCHEMA
from ..repositories import s3_repo, store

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


async def _run_async(
    todo: list[dict], features: dict, concurrency: int, sync_every: int, system_prompt: str
) -> tuple[dict, int]:
    client = _client()
    sem = asyncio.Semaphore(concurrency)

    async def worker(row: dict) -> tuple[str, dict]:
        fname = row["filename"]
        local = await asyncio.to_thread(s3_repo.download, row["key"], CONFIG.cache_raw_dir / fname)
        return fname, await _extract_one_async(client, local, sem, system_prompt)

    tasks = [asyncio.create_task(worker(r)) for r in todo]
    done = 0
    for coro in asyncio.as_completed(tasks):
        try:
            fname, feat = await coro
        except Exception as e:  # noqa: BLE001 — รูปที่ fail ถาวรข้ามไป (resumable รอบหน้าเก็บให้)
            print(f"  ⚠️  ข้าม: {e}")
            continue
        features[fname] = feat
        done += 1
        print(f"  [{done}/{len(todo)}] {fname}: shade={feat.get('shade_ratio_visible')}")
        if done % sync_every == 0:
            await asyncio.to_thread(store.save_features, features)  # เซฟเป็นระยะ กันตาย
    await asyncio.to_thread(store.save_features, features)
    return features, done


def run(sync_every: int = 5, concurrency: int | None = None) -> tuple[dict, int, int]:
    """สกัด features ทุกรูป (ข้ามที่ทำแล้ว) แบบยิงขนานกัน → sync features_raw.json เป็นระยะ.

    run() sync แต่ข้างในเปิด event loop เอง — เรียกจาก CLI/API/job thread ได้เลย.
    คืน (features สะสมทั้งหมด, จำนวนรูปที่ลองสกัดรอบนี้, จำนวนที่สำเร็จจริงรอบนี้) —
    แยก attempted/succeeded ไว้เพื่อให้ผู้เรียกแยกแยะ "ไม่มีอะไรต้องทำ" ออกจาก
    "ลองแล้วแต่ fail หมด" (เช่น Gemini quota หมด) ได้ — ไม่งั้น n_features รวมเฉยๆ
    จะดูเหมือนสำเร็จทั้งที่จริงคือ fail หมดทุกรูป
    """
    df = store.load_manifest()
    features = store.load_features()
    todo = [dict(r) for _, r in df.iterrows() if r["filename"] not in features]
    conc = concurrency or CONFIG.vision_concurrency
    system_prompt = load_system_prompt()  # อ่าน prompt ครั้งเดียวต่อ run (แก้ไฟล์แล้วรันใหม่ = มีผล)
    print(f"  สกัด features ({CONFIG.vision_model}, ยิงพร้อมกัน {conc}): ทำแล้ว {len(features)} / เหลือ {len(todo)} รูป")

    if not todo:
        return features, 0, 0
    features, succeeded = asyncio.run(_run_async(todo, features, conc, sync_every, system_prompt))
    return features, len(todo), succeeded


def merged_dataframe() -> pd.DataFrame:
    """รวม manifest + features → DataFrame เดียว หนึ่งแถวต่อรูป."""
    df = store.load_manifest()
    features = store.load_features()
    if not features:
        raise FileNotFoundError("ยังไม่มี features_raw.json — รัน features ก่อน")
    feat_df = pd.DataFrame.from_dict(features, orient="index").reset_index(names="filename")
    return df.merge(feat_df, on="filename", how="inner").reset_index(drop=True)
