"""Model layer — domain entities, ค่าคงที่เชิงโดเมน, และ API schemas."""

from .domain import (
    CATEGORICAL_SIGNALS,
    FEATURE_SCHEMA,
    HARD_CUT_LANDMARKS,
    Segment,
    SegmentParams,
)

__all__ = ["Segment", "SegmentParams", "FEATURE_SCHEMA", "HARD_CUT_LANDMARKS", "CATEGORICAL_SIGNALS"]
