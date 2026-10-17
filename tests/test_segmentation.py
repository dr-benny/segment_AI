import pandas as pd

from heat_pipeline.services.segmentation_service import segment


def _route(distances, landmarks=None):
    landmarks = landmarks or {}
    return pd.DataFrame(
        {
            "filename": [f"{i:04d}.jpg" for i in range(len(distances))],
            "cum_distance_m": distances,
            "landmark_detected": [landmarks.get(i, "none") for i in range(len(distances))],
        }
    )


def test_forced_cut_at_max_length():
    df = _route([i * 15.0 for i in range(20)])  # 0 → 285 m

    segments, _ = segment(df)

    assert len(segments) > 1
    assert sum(len(s.rows) for s in segments) == len(df)
    for s in segments[:-1]:
        assert s.end_reason == "max length reached"
        assert s.length_m < 100 + 15  # ตัดทันทีที่ยาวถึง 100 m


def test_landmark_cut_skipped_below_min_length():
    df = _route([0, 5, 10, 15], landmarks={2: "intersection"})  # landmark ที่ 10 m < 20 m

    segments, log = segment(df)

    assert len(segments) == 1
    assert any(line.startswith("[skip]") for line in log)


def test_landmark_cut_after_min_length():
    df = _route([0, 10, 20, 30, 40], landmarks={3: "intersection"})  # landmark ที่ 30 m

    segments, _ = segment(df)

    assert len(segments) == 2
    assert segments[0].end_reason == "landmark: intersection"
    assert segments[1].filenames[0] == "0003.jpg"
