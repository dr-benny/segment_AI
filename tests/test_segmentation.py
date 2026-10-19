import pytest

from heat_pipeline.config import CONFIG
from heat_pipeline.models import ImageRecord, SegmentParams
from heat_pipeline.services.segmentation_service import segment


def _route(distances, landmarks=None):
    landmarks = landmarks or {}
    return [
        ImageRecord(seq=i + 1, filename=f"{i:04d}.jpg", cum_distance_m=d,
                    features={"landmark_detected": landmarks.get(i, "none")})
        for i, d in enumerate(distances)
    ]


def test_forced_cut_at_max_length():
    images = _route([i * 15.0 for i in range(20)])  # 0 → 285 m

    segments, _ = segment(images)

    assert len(segments) > 1
    assert sum(len(s.rows) for s in segments) == len(images)
    for s in segments[:-1]:
        assert s.end_reason == "max length reached"
        assert s.length_m < 100 + 15  # ตัดทันทีที่ยาวถึง 100 m


def test_landmark_cut_skipped_below_min_length():
    images = _route([0, 5, 10, 15], landmarks={2: "intersection"})  # landmark ที่ 10 m < 20 m

    segments, log = segment(images)

    assert len(segments) == 1
    assert any(line.startswith("[skip]") for line in log)


def test_landmark_cut_after_min_length():
    images = _route([0, 10, 20, 30, 40], landmarks={3: "intersection"})  # landmark ที่ 30 m

    segments, _ = segment(images)

    assert len(segments) == 2
    assert segments[0].end_reason == "landmark: intersection"
    assert segments[1].filenames[0] == "0003.jpg"


def test_default_params_match_no_params():
    images = _route([i * 15.0 for i in range(20)], landmarks={5: "bridge"})

    default, _ = segment(images)
    explicit, _ = segment(images, SegmentParams.from_config())

    assert [s.filenames for s in default] == [s.filenames for s in explicit]


def test_different_params_change_result():
    images = _route([i * 15.0 for i in range(20)])  # 0 → 285 m

    default, _ = segment(images)
    shorter, _ = segment(images, SegmentParams.from_config().with_overrides(max_segment_m=50))

    assert len(shorter) > len(default)
    assert all(s.length_m < 50 + 15 for s in shorter)


def test_lower_min_length_allows_early_landmark_cut():
    images = _route([0, 5, 10, 15], landmarks={2: "intersection"})  # landmark ที่ 10 m

    segments, _ = segment(images, SegmentParams.from_config().with_overrides(min_segment_m=5))

    assert len(segments) == 2


def test_from_config_uses_env_defaults():
    p = SegmentParams.from_config()
    assert (p.shade_delta_threshold, p.segment_signal_min, p.min_segment_m, p.max_segment_m) == (
        CONFIG.shade_delta_threshold,
        CONFIG.segment_signal_min,
        CONFIG.min_segment_m,
        CONFIG.max_segment_m,
    )


def test_with_overrides_ignores_none():
    base = SegmentParams.from_config()
    assert base.with_overrides(min_segment_m=None, max_segment_m=None) == base
    assert base.with_overrides(min_segment_m=10).min_segment_m == 10


@pytest.mark.parametrize(
    "changes",
    [
        {"min_segment_m": 200, "max_segment_m": 100},
        {"min_segment_m": 100, "max_segment_m": 100},
        {"min_segment_m": -1},
        {"shade_delta_threshold": -0.1},
        {"segment_signal_min": 0},
    ],
)
def test_invalid_params_raise(changes):
    with pytest.raises(ValueError):
        SegmentParams.from_config().with_overrides(**changes)
