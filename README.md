# Heat Survey Auto-Segmentation Pipeline

ระบบแบ่ง segment อัตโนมัติสำหรับงานสำรวจ Heat Exposure บนเส้นทางเดินเท้า
อัปโหลดรูปเข้า S3 → Gemini vision สกัด features รายรูป → แบ่ง segment อัตโนมัติ
(physical change + landmark + length constraint) → เขียนผลลง `<survey>/segments/`
พร้อม `reason.txt` / `features.json` → ต่อยอดเป็นตาราง Heat Risk

แผนงานเต็ม: [.claude/heat_survey_pipeline_plan.md](.claude/heat_survey_pipeline_plan.md)

## ติดตั้ง (ใช้ uv)

```bash
uv sync                       # สร้าง venv + ติดตั้ง dependencies จาก pyproject.toml
cp .env.example .env          # แล้วเติม S3_BUCKET, SURVEY_PREFIX, GEMINI_API_KEY, AWS creds
```

> ต้องมี [uv](https://docs.astral.sh/uv/) — ติดตั้ง: `curl -LsSf https://astral.sh/uv/install.sh | sh`

## รันด้วย Docker Compose (ทางเลือก — ไม่ต้องติดตั้ง uv/node เอง)

```bash
cp .env.example .env          # เติมค่าจริงก่อน (เหมือนวิธี uv ด้านบน)
./scripts/up.sh                # build + รันทั้ง backend และ frontend
```

`scripts/up.sh` จะ**หาพอร์ตว่างให้อัตโนมัติ** — ถ้า `8000`/`3000` ถูกใช้อยู่แล้ว (เช่นรัน
`uv run heat-api` / `npm run dev` ค้างอยู่ หรือมี container อื่นครองพอร์ตนี้) จะขยับไปพอร์ตถัดไปให้เอง
แล้วพิมพ์ URL จริงที่ใช้ได้ออกมา (`.env.ports` เก็บพอร์ตที่เลือกไว้ ไม่ต้อง commit)

```
==> Backend  will be at http://localhost:8001
==> Frontend will be at http://localhost:3002
```

หยุดและลบ container: `docker compose --env-file .env.ports down`

**โครงสร้าง compose:**
| service | build จาก | สิ่งที่ทำ |
|---|---|---|
| `api` | [Dockerfile](Dockerfile) (root) — `uv sync --frozen` | FastAPI backend, อ่าน secret จาก `.env` |
| `web` | [web/Dockerfile](web/Dockerfile) — multi-stage `npm ci` → `next build` → `next start` | Next.js frontend, build-arg `NEXT_PUBLIC_API_BASE_URL` ชี้กลับไปพอร์ต `api` จริงบน host (ต้องเป็น `localhost` เพราะ browser อยู่นอก docker network เรียกชื่อ service ตรงๆ ไม่ได้) |

รูปที่ดาวน์โหลดจาก S3 ระหว่าง ingest จะ cache ไว้ใน named volume `api_cache` (ไม่หายตอน restart container)

## โครงสร้าง S3 เป้าหมาย

```
s3://<bucket>/<survey_prefix>/
├── raw_images/              ← รูปดิบ (ingest จัดเข้าให้อัตโนมัติถ้าอัปโหลดไว้ตรง root)
├── _pipeline_outputs/       ← manifest.csv, features_raw.json, segmentation_log.txt, segment_summary.csv
└── segments/
    └── segment_01_shaded_treeline/
        ├── IMG_0001.jpg ...
        ├── reason.txt
        └── features.json
```

**อัปโหลดรูปไว้ตรงไหนของ survey ก็ได้** — ตอนกด ingest ระบบจะเช็คก่อนว่ามีรูปตกค้างอยู่ตรง
root (นอก `raw_images/`/`segments/`/`_pipeline_outputs/`) ไหม ถ้ามีจะ **copy** (ไม่ลบต้นฉบับ)
เข้า `raw_images/` ให้อัตโนมัติก่อนเริ่มอ่าน manifest ทุกครั้ง — idempotent (รันซ้ำไม่ copy ซ้ำ)

**GPS/เวลา:** อ่านตามลำดับความสำคัญ 4 ชั้น (คอลัมน์ `gps_source` ใน manifest.csv บอกว่าแต่ละรูปได้มาจากไหน):

1. **EXIF** ของรูป (`DateTimeOriginal` + `GPSInfo`) — ตรงที่สุดถ้ามี
2. **`manifest.json`** ต้นฉบับที่ root ของ survey (ถ้ามี) — บางเครื่องมือถ่าย/ดึงรูป (เช่น
   Google Street View scraper) แนบไฟล์นี้มาด้วย มี `lat`/`lng`/`date` ต่อรูปเป็น JSON โครงสร้าง
   ชัดเจน แม่นกว่าและปลอดภัยกว่าการแกะจากชื่อไฟล์
3. **ชื่อไฟล์** ถ้าตรงรูปแบบ `{seq}_{YYYY-MM}_{lat}_{lon}_h{heading}.jpg` เช่น
   `0001_2025-12_13.749199_100.531266_h188.jpg` (ใช้ regex แกะ)
4. **interpolate** จากรูปข้างเคียงเป็นทางเลือกสุดท้าย ถ้าไม่มีทั้ง 3 ข้อบน

ค่าใน `gps_source`: `exif` / `manifest_json` / `filename` / `none`

## วิธีใช้ — Backend (FastAPI) + Frontend (Next.js) แยกกันคนละ process

Backend เป็น **REST API ล้วน** (ไม่มีหน้าเว็บฝังในตัวแล้ว) — frontend อยู่ที่ [web/](web/) เป็น Next.js
แยก process กันคนละพอร์ต คุยกันผ่าน HTTP (เปิด CORS ให้แล้ว):

```bash
# terminal 1 — backend
uv run heat-api                 # http://localhost:8000  (docs: /docs)

# terminal 2 — frontend
cd web && npm install           # ครั้งแรกครั้งเดียว
npm run dev                     # http://localhost:3000
```

เปิด **http://localhost:3000** ในเบราว์เซอร์ — หน้าเว็บกดๆ เดียวจบ (ไม่ต้องใช้ terminal ต่อ):
คลิก survey ที่ต้องการ (การ์ดขยายในที่เดิม ไม่กระโดดหน้า) มีแท็บ **🖼 รูปภาพ** (ดูรูปดิบ/รูปในแต่ละ
segment พร้อม lightbox) กับ **⚙ จัดการ pipeline** (ingest → features → preview → organize → summary)
งานที่ใช้เวลานาน (features/organize/run) หน้าเว็บ poll สถานะให้อัตโนมัติจนเสร็จ — ไม่ต้องพิมพ์ชื่อ survey
เอง, กด "+ สร้าง survey ใหม่" อัปโหลดรูปสร้าง survey ใหม่ได้จากหน้าเว็บเลย

REST API docs (Swagger) อยู่ที่ **http://localhost:8000/docs** — ใช้เรียกจากสคริปต์/curl ได้เช่นกัน:

ออกแบบเป็น **survey-scoped** (1 service รองรับหลาย survey) + **background job** สำหรับงานยาว:

| Method & Path | เฟส | แบบ | ทำอะไร |
|---|---|---|---|
| `GET /health` | — | sync | เช็คสถานะ + bucket + โมเดล |
| `GET /surveys` | — | sync | รายชื่อ survey ทั้งหมด + สถานะแต่ละเฟส (ingest/features/segment) |
| `GET /surveys/{survey}/browse?folder=` | — | sync | รูปในโฟลเดอร์ (`raw_images` หรือ `segments/<name>`) พร้อม presigned URL |
| `POST /surveys/{survey}/upload` | — | sync | อัปโหลดรูปเข้า `raw_images/` (multipart) — สร้าง survey ใหม่ได้ |
| `POST /surveys/{survey}/ingest` | 2 | sync | EXIF+GPS → manifest.csv → คืนสรุป+warnings |
| `POST /surveys/{survey}/features?sync_every=&concurrency=` | 3 | **job** | สกัด features (Gemini, resumable, async) → คืน `job_id` |
| `GET /surveys/{survey}/segments/preview` | 4 | sync | แบ่ง segment เป็น JSON (ยังไม่แตะ S3) — จูน threshold ดูผลที่นี่ |
| `POST /surveys/{survey}/organize?version=` | 5 | **job** | เขียน segments/ ลง S3 → คืน `job_id` |
| `GET /surveys/{survey}/summary` | 6 | sync | ตารางสรุป features ต่อ segment เป็น JSON |
| `POST /surveys/{survey}/run?version=` | 2→5 | **job** | รันทั้ง pipeline → คืน `job_id` |
| `GET /jobs/{job_id}` | — | sync | poll สถานะ job (`queued`/`running`/`succeeded`/`failed`) |

งานยาว (`features`, `organize`, `run`) ตอบ `job_id` ทันที ไม่ block HTTP — poll ที่ `/jobs/{id}`
(หน้าเว็บทำให้อัตโนมัติแล้ว; เรียกตรงด้วย curl ก็ได้):

```bash
curl -X POST localhost:8000/surveys/walking_path_survey_2026_07/ingest
JOB=$(curl -sX POST localhost:8000/surveys/walking_path_survey_2026_07/features | jq -r .job_id)
curl -s localhost:8000/jobs/$JOB          # poll จนกว่า status=succeeded
curl -s localhost:8000/surveys/walking_path_survey_2026_07/segments/preview | jq
```

รันซ้ำได้ปลอดภัย: ใช้ **copy ไม่ใช่ move** (raw_images/ คงเดิม), features สกัดแบบ resumable,
`organize?version=v2` เขียนลง `segments_v2/` แยกจากของเดิม

**CORS:** ตั้ง origin ที่อนุญาตผ่าน `.env` → `CORS_ORIGINS` (ค่าเริ่มต้นครอบคลุม
`http://localhost:3000` อยู่แล้ว) เพิ่ม origin ของ production เมื่อ deploy จริง

## จูน segmentation (Phase 4)

ตั้งใน `.env` แล้วดูผลด้วยปุ่ม "ดู preview" (หรือ `GET /segments/preview`) ก่อน organize จริง:

| ค่า | ความหมาย | เริ่มต้น |
|---|---|---|
| `SHADE_DELTA_THRESHOLD` | ค่าต่างของ rolling-mean shade/sky ที่ถือว่า "เปลี่ยนสภาพ" → ตัด | 0.25 |
| `SEGMENT_SIGNAL_MIN` | จำนวนสัญญาณ categorical ที่เปลี่ยนพร้อมกันแล้วตัด | 2 |
| `MIN_SEGMENT_M` | segment สั้นกว่านี้จะรวมกับก่อนหน้า (ยกเว้น landmark) | 20 |
| `MAX_SEGMENT_M` | ยาวเกินนี้โดยไม่มีจุดตัด → บังคับตัด | 100 |

แบ่งละเอียดเกิน → เพิ่ม threshold / `SEGMENT_SIGNAL_MIN`; แบ่งหยาบเกิน → ลดลง

**เกณฑ์การแบ่ง (§7.2) — 8 สัญญาณที่ vision สกัดต่อรูป:**
ความกว้างทางเดิน · boundary (กำแพงทึบ↔เปิด) · shade/canopy · surface · drainage ·
land use · junction/turn/bridge/canal edge (= ตัดเสมอ) · risk pattern (ร้อน↔น้ำขัง)

## Protocol การถ่ายรูป (Phase 1 — กำหนดคุณภาพผลลัพธ์ทั้งหมด)

1. เปิด GPS ก่อนถ่ายทุกครั้ง (EXIF ต้องมีพิกัด)
2. ถ่ายเป็นระยะสม่ำเสมอ (~ทุก 10–20 ม.) มุมระดับสายตา หันทิศทางเดิน
3. เจอ landmark (แยก/สะพาน/ปากซอย/ป้ายรถเมล์) → ถ่ายเพิ่มตรงจุดนั้น
4. เดินทางเดียวไม่ย้อน; ถ้าต้องย้อนให้จบ session เริ่ม survey ใหม่
5. อัปโหลดเข้า S3 ตรงๆ — **ห้ามส่งผ่าน Line/แชท** (EXIF จะถูก strip)

## Frontend ([web/](web/) — Next.js 16, App Router)

```
web/src/
├── app/            layout.tsx (fonts+theme), page.tsx (หน้าเดียว, "use client")
├── components/     SurveyCard (accordion) · RouteStrip (signature viz) · Gallery ·
│                   Lightbox · PipelinePanel (6 phase actions) · UploadPanel
└── lib/            api.ts (fetch client), types.ts (ตรงกับ pydantic schemas ฝั่ง backend)
```

ตั้งค่า backend URL ผ่าน `web/.env.local` → `NEXT_PUBLIC_API_BASE_URL` (ค่าเริ่มต้น
`http://localhost:8000`) ดีไซน์ธีมเดียวกับที่วางแผนไว้ (สี/ฟอนต์กำหนดใน `globals.css` ผ่าน
Tailwind v4 `@theme`) — คงพฤติกรรมเดิมทุกอย่าง (accordion ไม่กระโดดหน้า, gallery+lightbox,
job polling, deep-link ผ่าน URL hash)

## หมายเหตุ

- Vision ใช้ **Google Gemini API** — ตั้งโมเดลใน `.env` (`VISION_MODEL`) ค่าเริ่มต้น `gemini-2.5-flash`;
  งานที่ต้องการความแม่นสูงลองสลับ `gemini-2.5-pro`
- Phase 3 **ยิงรูปขนานกันแบบ async** (ไม่รอทีละรูป) — คุมจำนวนด้วย `VISION_CONCURRENCY`
  (เริ่มต้น 5) หรือ query param `?concurrency=`; เจอ 429 ให้ลดลง, โควตาสูงเพิ่มได้
- **prompt ตอนสกัด features แก้ได้ง่ายที่ไฟล์เดียว** — [heat_pipeline/prompts/feature_extraction.md](heat_pipeline/prompts/feature_extraction.md)
  แก้แล้วรัน `features` ใหม่ได้เลย ไม่ต้องแตะโค้ด; หรือชี้ไฟล์ของตัวเองด้วย `VISION_PROMPT_FILE` ใน `.env`
- รูปย่อเหลือ `VISION_MAX_EDGE_PX` (ค่าเริ่มต้น 1568px) ก่อนส่ง เพื่อคุมค่า token
- credentials อยู่ใน `.env` — `.gitignore` กันไว้แล้ว ห้าม commit
