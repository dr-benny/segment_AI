"""Model layer — domain entities, ค่าคงที่เชิงโดเมน, และ API schemas."""

from .domain import (
    CATEGORICAL_SIGNALS,
    FEATURE_SCHEMA,
    HARD_CUT_LANDMARKS,
    ImageRecord,
    RouteManifest,
    Segment,
    SegmentParams,
)

__all__ = ["ImageRecord", "RouteManifest", "Segment", "SegmentParams", "FEATURE_SCHEMA", "HARD_CUT_LANDMARKS", "CATEGORICAL_SIGNALS"]
