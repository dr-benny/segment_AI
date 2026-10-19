from datetime import datetime, timedelta

import pytest

from heat_pipeline.services import ingest_service as ing

A = "0001_2025-12_13.749199_100.531266_h188.jpg"
B = "0002_2025-12_13.749301_100.531502_h188.jpg"
C = "0003_2025-12_13.749400_100.531700_h188.jpg"


def col(route, name):
    """ค่าของ field หนึ่งจากทุกรูปใน route ตามลำดับ."""
    return [getattr(img, name) for img in route.images]


def test_parse_filename_geo():
    assert ing.parse_filename_geo(A) == {"timestamp": datetime(2025, 12, 1), "lat": 13.749199, "lon": 100.531266}


def test_parse_filename_geo_no_match():
    assert ing.parse_filename_geo("IMG_0001.jpg") == {}


def test_parse_source_manifest():
    raw = '[{"file": "x.jpg", "lat": 13.7, "lng": 100.5, "date": "2025-12"}, {"file": "y.jpg", "date": "2025-11"}]'
    assert ing.parse_source_manifest(raw) == {
        "x.jpg": {"order": 0, "lat": 13.7, "lon": 100.5, "timestamp": datetime(2025, 12, 1)},
        "y.jpg": {"order": 1, "timestamp": datetime(2025, 11, 1)},
    }


def test_parse_source_manifest_empty_or_invalid():
    assert ing.parse_source_manifest(None) == {}
    assert ing.parse_source_manifest("") == {}
    assert ing.parse_source_manifest("not json") == {}


def test_build_manifest_gps_sources_and_order(jpeg_bytes):
    images = [(B, jpeg_bytes()), ("x.jpg", jpeg_bytes()), (A, jpeg_bytes())]
    manifest = {"x.jpg": {"lat": 13.7495, "lon": 100.5319, "timestamp": datetime(2025, 12, 1)}}

    route = ing.build_manifest(images, manifest)

    assert col(route, "filename") == [A, B, "x.jpg"]
    assert col(route, "gps_source") == ["filename", "filename", "manifest_json"]
    assert route.images[0].cum_distance_m == 0
    assert col(route, "cum_distance_m") == sorted(col(route, "cum_distance_m"))
    assert 27 < route.images[1].cum_distance_m < 29  # A → B ≈ 27.9 m


def test_build_manifest_interpolates_missing_gps(jpeg_bytes):
    # รูปกลางมีเวลา (จาก manifest) แต่ไม่มีพิกัด → เรียงอยู่ระหว่าง A กับ C แล้ว interpolate
    images = [(A, jpeg_bytes()), ("0002_nogps.jpg", jpeg_bytes()), (C, jpeg_bytes())]
    manifest = {"0002_nogps.jpg": {"timestamp": datetime(2025, 12, 1)}}

    route = ing.build_manifest(images, manifest)

    assert col(route, "filename") == [A, "0002_nogps.jpg", C]
    middle = route.images[1]
    assert middle.gps_interpolated
    assert abs(middle.lat - (13.749199 + 13.749400) / 2) < 1e-9


# ---------------------------------------------------------------- order (#11)
def test_parse_source_manifest_uses_seq_when_present():
    raw = '[{"file": "b.jpg", "seq": 2}, {"file": "a.jpg", "seq": 1}]'
    parsed = ing.parse_source_manifest(raw)
    assert (parsed["a.jpg"]["order"], parsed["b.jpg"]["order"]) == (1, 2)


@pytest.mark.parametrize("upload", [["1.jpg", "10.jpg", "2.jpg"], ["10.jpg", "2.jpg", "1.jpg"]])
def test_auto_order_natural_sort_by_filename(jpeg_bytes, upload):
    route = ing.build_manifest([(name, jpeg_bytes()) for name in upload], spacing_m=10)

    assert col(route, "filename") == ["1.jpg", "2.jpg", "10.jpg"]
    assert col(route, "seq") == [1, 2, 3]
    assert route.order_source == "filename"


def test_image_without_timestamp_is_not_pushed_to_end(jpeg_bytes):
    # A, C มีเวลาระดับเดือนจากชื่อไฟล์, รูปกลางไม่มีเวลาเลย → ต้องเรียงตามชื่อไฟล์ ไม่ใช่ถูกดันไปท้าย
    images = [(A, jpeg_bytes()), ("0002_nogps.jpg", jpeg_bytes()), (C, jpeg_bytes())]

    route = ing.build_manifest(images)

    assert col(route, "filename") == [A, "0002_nogps.jpg", C]
    middle = route.images[1]
    assert abs(middle.lat - (13.749199 + 13.749400) / 2) < 1e-9


def test_manifest_order_wins_over_filenames(jpeg_bytes):
    images = [(A, jpeg_bytes()), (B, jpeg_bytes()), (C, jpeg_bytes())]
    manifest = ing.parse_source_manifest(f'[{{"file": "{C}"}}, {{"file": "{A}"}}, {{"file": "{B}"}}]')

    route = ing.build_manifest(images, manifest)

    assert col(route, "filename") == [C, A, B]
    assert route.order_source == "manifest"
    assert col(route, "gps_source") == ["filename"] * 3  # order key ไม่บังพิกัดจากชื่อไฟล์


def test_manifest_missing_some_images_falls_back(jpeg_bytes):
    images = [(B, jpeg_bytes()), (A, jpeg_bytes())]
    manifest = ing.parse_source_manifest(f'[{{"file": "{B}"}}]')  # ไม่มี A

    route = ing.build_manifest(images, manifest)

    assert col(route, "filename") == [A, B]
    assert route.order_source == "filename"


def test_auto_order_by_exif_time(jpeg_bytes):
    t0 = datetime(2026, 7, 1, 9, 0, 0)
    images = [("a.jpg", jpeg_bytes(t0 + timedelta(minutes=2))), ("b.jpg", jpeg_bytes(t0)), ("c.jpg", jpeg_bytes(t0 + timedelta(minutes=1)))]

    route = ing.build_manifest(images, spacing_m=10)

    assert col(route, "filename") == ["b.jpg", "c.jpg", "a.jpg"]
    assert route.order_source == "exif_time"
    assert set(col(route, "ts_precision")) == {"second"}


def test_duplicate_exif_times_fall_back_to_filename(jpeg_bytes):
    t0 = datetime(2026, 7, 1, 9, 0, 0)
    images = [("b.jpg", jpeg_bytes(t0)), ("a.jpg", jpeg_bytes(t0))]

    route = ing.build_manifest(images, spacing_m=10)

    assert col(route, "filename") == ["a.jpg", "b.jpg"]
    assert route.order_source == "filename"


def test_order_upload_keeps_client_order(jpeg_bytes):
    upload = ["10.jpg", "1.jpg", "2.jpg"]

    route = ing.build_manifest([(name, jpeg_bytes()) for name in upload], order="upload", spacing_m=10)

    assert col(route, "filename") == upload
    assert route.order_source == "upload"


def test_order_timestamp_requires_exif_time(jpeg_bytes):
    images = [("a.jpg", jpeg_bytes(datetime(2026, 7, 1, 9))), (A, jpeg_bytes())]  # A มีแค่เวลาระดับเดือน

    with pytest.raises(ValueError, match="order=timestamp"):
        ing.build_manifest(images, order="timestamp")


def test_invalid_order_mode(jpeg_bytes):
    with pytest.raises(ValueError, match="order"):
        ing.build_manifest([("a.jpg", jpeg_bytes())], order="random")


def test_month_level_timestamps_do_not_trigger_time_gap_warning(jpeg_bytes):
    nov = "0001_2025-11_13.749199_100.531266_h188.jpg"
    images = [(nov, jpeg_bytes()), (B, jpeg_bytes())]  # 2025-11 → 2025-12

    route = ing.build_manifest(images)

    assert col(route, "ts_precision") == ["month", "month"]
    assert not any("กระโดด" in w for w in ing.validate(route))


def test_exif_time_gap_warning_still_works(jpeg_bytes):
    t0 = datetime(2026, 7, 1, 9, 0, 0)
    images = [("a.jpg", jpeg_bytes(t0)), ("b.jpg", jpeg_bytes(t0 + timedelta(hours=1)))]

    warnings = ing.validate(ing.build_manifest(images, spacing_m=10))

    assert any("กระโดด 60 นาที" in w for w in warnings)


# ---------------------------------------------------- coordinates / spacing_m (#12)
def _no_gps_route(jpeg_bytes, n=10):
    return [(f"{i:04d}.jpg", jpeg_bytes()) for i in range(1, n + 1)]


def test_route_without_coordinates_fails_without_spacing(jpeg_bytes):
    with pytest.raises(ValueError, match="spacing_m"):
        ing.build_manifest(_no_gps_route(jpeg_bytes))


def test_route_with_one_coordinate_still_fails(jpeg_bytes):
    images = [(A, jpeg_bytes())] + _no_gps_route(jpeg_bytes, 3)  # มีพิกัดจริงแค่ 1 รูป

    with pytest.raises(ValueError, match="1 จาก 4"):
        ing.build_manifest(images)


def test_spacing_m_gives_assumed_distances(jpeg_bytes):
    route = ing.build_manifest(_no_gps_route(jpeg_bytes), spacing_m=15)

    assert col(route, "cum_distance_m") == [i * 15.0 for i in range(10)]  # 0, 15, …, 135
    assert set(col(route, "gps_source")) == {"assumed_spacing"}
    assert all(v is None for v in col(route, "lat") + col(route, "lon"))
    assert not any(col(route, "gps_interpolated"))
    assert any("ระยะสมมติ 15" in w for w in ing.validate(route))


def test_spacing_m_ignored_when_route_has_coordinates(jpeg_bytes):
    images = [(A, jpeg_bytes()), (B, jpeg_bytes())]

    route = ing.build_manifest(images, spacing_m=15)

    assert 27 < route.images[1].cum_distance_m < 29  # haversine จริง ไม่ใช่ 15
    assert "assumed_spacing" not in set(col(route, "gps_source"))


@pytest.mark.parametrize("bad", [0, -5])
def test_spacing_m_must_be_positive(jpeg_bytes, bad):
    with pytest.raises(ValueError, match="spacing_m"):
        ing.build_manifest(_no_gps_route(jpeg_bytes), spacing_m=bad)


def test_single_image_route_does_not_fail(jpeg_bytes):
    route = ing.build_manifest([("only.jpg", jpeg_bytes())])

    assert len(route.images) == 1
    assert col(route, "cum_distance_m") == [0.0]


def test_manifest_with_only_date_is_not_reported_as_manifest_gps(jpeg_bytes):
    images = [(A, jpeg_bytes()), (B, jpeg_bytes())]
    manifest = ing.parse_source_manifest(f'[{{"file": "{A}", "date": "2025-12"}}, {{"file": "{B}", "date": "2025-12"}}]')

    route = ing.build_manifest(images, manifest)

    # manifest มีแค่ date → พิกัดต้องมาจากชื่อไฟล์ (ไม่ถูกบัง และไม่ถูกนับเป็น manifest_json)
    assert col(route, "gps_source") == ["filename", "filename"]
    assert not any(col(route, "gps_interpolated"))
    assert col(route, "lat") == [13.749199, 13.749301]


def test_manifest_coordinates_still_preferred_over_filename(jpeg_bytes):
    manifest = ing.parse_source_manifest(f'[{{"file": "{A}", "lat": 1.0, "lng": 2.0}}]')

    route = ing.build_manifest([(A, jpeg_bytes()), (B, jpeg_bytes())], manifest)

    assert route.images[0].gps_source == "manifest_json"
    assert (route.images[0].lat, route.images[0].lon) == (1.0, 2.0)
