from datetime import datetime

from heat_pipeline.services import ingest_service as ing

A = "0001_2025-12_13.749199_100.531266_h188.jpg"
B = "0002_2025-12_13.749301_100.531502_h188.jpg"
C = "0003_2025-12_13.749400_100.531700_h188.jpg"


def test_parse_filename_geo():
    assert ing.parse_filename_geo(A) == {"timestamp": datetime(2025, 12, 1), "lat": 13.749199, "lon": 100.531266}


def test_parse_filename_geo_no_match():
    assert ing.parse_filename_geo("IMG_0001.jpg") == {}


def test_parse_source_manifest():
    raw = '[{"file": "x.jpg", "lat": 13.7, "lng": 100.5, "date": "2025-12"}, {"file": "y.jpg", "date": "2025-11"}]'
    assert ing.parse_source_manifest(raw) == {
        "x.jpg": {"lat": 13.7, "lon": 100.5, "timestamp": datetime(2025, 12, 1)},
        "y.jpg": {"timestamp": datetime(2025, 11, 1)},
    }


def test_parse_source_manifest_empty_or_invalid():
    assert ing.parse_source_manifest(None) == {}
    assert ing.parse_source_manifest("") == {}
    assert ing.parse_source_manifest("not json") == {}


def test_build_manifest_gps_sources_and_order(jpeg_bytes):
    images = [(B, jpeg_bytes()), ("x.jpg", jpeg_bytes()), (A, jpeg_bytes())]
    manifest = {"x.jpg": {"lat": 13.7495, "lon": 100.5319, "timestamp": datetime(2025, 12, 1)}}

    df = ing.build_manifest(images, manifest)

    assert list(df["filename"]) == [A, B, "x.jpg"]
    assert list(df["gps_source"]) == ["filename", "filename", "manifest_json"]
    assert df["cum_distance_m"].iloc[0] == 0
    assert df["cum_distance_m"].is_monotonic_increasing
    assert 27 < df["cum_distance_m"].iloc[1] < 29  # A → B ≈ 27.9 m


def test_build_manifest_interpolates_missing_gps(jpeg_bytes):
    # รูปกลางมีเวลา (จาก manifest) แต่ไม่มีพิกัด → เรียงอยู่ระหว่าง A กับ C แล้ว interpolate
    images = [(A, jpeg_bytes()), ("0002_nogps.jpg", jpeg_bytes()), (C, jpeg_bytes())]
    manifest = {"0002_nogps.jpg": {"timestamp": datetime(2025, 12, 1)}}

    df = ing.build_manifest(images, manifest)

    assert list(df["filename"]) == [A, "0002_nogps.jpg", C]
    middle = df.iloc[1]
    assert bool(middle["gps_interpolated"])
    assert abs(middle["lat"] - (13.749199 + 13.749400) / 2) < 1e-9
