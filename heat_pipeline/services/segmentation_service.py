"""Phase 4 — Segmentation (หัวใจ): landmark + physical change + length constraint."""

from __future__ import annotations

import pandas as pd

from ..models import CATEGORICAL_SIGNALS, HARD_CUT_LANDMARKS, Segment, SegmentParams


def _rolling_mean(rows: list[dict], key: str, n: int = 3) -> float | None:
    window = [r[key] for r in rows[-n:] if pd.notna(r.get(key))]
    return sum(window) / len(window) if window else None


def segment(df: pd.DataFrame, params: SegmentParams | None = None) -> tuple[list[Segment], list[str]]:
    """คืน (รายการ segment, log การตัดสินใจ) ตามกติกาความสำคัญ §7.2.

    params=None → ใช้ค่าเริ่มต้นจาก .env (`SegmentParams.from_config()`).
    """
    params = params or SegmentParams.from_config()
    rows = df.to_dict("records")
    log: list[str] = []
    segments: list[Segment] = []
    current = Segment(index=1)

    def close(end_reason: str, next_start: str) -> None:
        nonlocal current
        current.end_reason = end_reason
        segments.append(current)
        current = Segment(index=len(segments) + 1, start_reason=next_start)

    for row in rows:
        landmark = row.get("landmark_detected")
        # ตัดเฉพาะตอน "เข้าสู่" landmark ใหม่ — ถ้ารูปก่อนหน้าก็เป็น landmark ชนิดเดียวกัน
        # ถือว่ายังอยู่บริเวณเดิม (เช่นถ่ายถี่ตรงสี่แยกใหญ่ 5 รูปติด) รวมต่อ ไม่ตัดรัว
        prev_landmark = current.rows[-1].get("landmark_detected") if current.rows else None
        is_landmark = landmark in HARD_CUT_LANDMARKS and landmark != prev_landmark

        cut_physical, phys_note = False, ""
        if current.rows:
            shade_mean = _rolling_mean(current.rows, "shade_ratio_visible")
            sky_mean = _rolling_mean(current.rows, "sky_view_factor_proxy")
            d_shade = abs((row.get("shade_ratio_visible") or 0) - shade_mean) if shade_mean is not None else 0
            d_sky = abs((row.get("sky_view_factor_proxy") or 0) - sky_mean) if sky_mean is not None else 0
            big_delta = max(d_shade, d_sky) >= params.shade_delta_threshold

            prev = current.rows[-1]
            changed = [s for s in CATEGORICAL_SIGNALS if row.get(s) != prev.get(s)]
            if big_delta or len(changed) >= params.segment_signal_min:
                cut_physical = True
                sig = ",".join(changed) if changed else "shade/sky"
                phys_note = f"Δshade={d_shade:.2f} Δsky={d_sky:.2f} signals=[{sig}]"

        length = current.length_m
        if is_landmark and current.rows:  # 1) landmark ใหม่ = ตัด (ถ้าผ่าน min length)
            # min length กับ landmark ด้วย — label ของ AI มี noise (รูปติดกันฉากเดียวกัน
            # อาจถูกติดคนละชนิด เช่น canal_edge→intersection) ถ้าตัดทันทีจะได้ segment จิ๋ว 1 รูป
            if length >= params.min_segment_m:
                log.append(f"[cut] ก่อน {row['filename']}: LANDMARK={landmark} (len {length}m)")
                close(f"landmark: {landmark}", f"landmark: {landmark}")
            else:
                log.append(f"[skip] {row['filename']}: LANDMARK={landmark} แต่ segment สั้น ({length}m<{params.min_segment_m}) รวมต่อ")
        elif length >= params.max_segment_m:  # 3) บังคับตัดถ้ายาวเกิน
            log.append(f"[cut] ก่อน {row['filename']}: MAX_LENGTH ({length}m ≥ {params.max_segment_m})")
            close("max length reached", "max length reached")
        elif cut_physical:  # 2) physical/context change (ถ้าผ่าน min length)
            if length >= params.min_segment_m:
                log.append(f"[cut] ก่อน {row['filename']}: PHYSICAL {phys_note} (len {length}m)")
                close(f"physical change ({phys_note})", f"physical change ({phys_note})")
            else:
                log.append(f"[skip] {row['filename']}: context เปลี่ยนแต่ segment สั้น ({length}m<{params.min_segment_m}) รวมต่อ")

        current.rows.append(row)

    if current.rows:
        current.end_reason = "survey end"
        segments.append(current)
    return segments, log


def summarize(segments: list[Segment]) -> str:
    return "\n".join(
        f"{s.name()}: {len(s.rows)} รูป, ~{s.length_m}m | "
        f"shade={s.avg('shade_ratio_visible')} sky={s.avg('sky_view_factor_proxy')} | "
        f"[{s.filenames[0]} → {s.filenames[-1]}]"
        for s in segments
    )
