import importlib
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from heat_pipeline.api import security
from heat_pipeline.api.app import app

# module app.py (ไม่ใช่ตัวแปร app ที่ heat_pipeline.api export ไว้ ซึ่งชื่อซ้ำกัน)
app_module = importlib.import_module("heat_pipeline.api.app")
anonymous = TestClient(app)


def _client(key):
    return TestClient(app, headers={"X-API-Key": key})


PROTECTED = [
    ("get", "/jobs/abc", {}),
    ("post", "/segment", {"files": [("a", ("0001.jpg", b"x", "image/jpeg"))]}),
    ("post", "/segment/from-features", {"json": {"routes": []}}),
]


@pytest.mark.parametrize("method, path, kwargs", PROTECTED)
def test_missing_key_is_401(method, path, kwargs):
    r = getattr(anonymous, method)(path, **kwargs)
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "ApiKey"


@pytest.mark.parametrize("method, path, kwargs", PROTECTED)
def test_wrong_key_is_401(method, path, kwargs):
    assert getattr(_client("nope"), method)(path, **kwargs).status_code == 401


def test_401_comes_before_body_validation():
    # body ผิดรูปแบบ แต่ไม่มี key → ต้องได้ 401 ไม่ใช่ 422 (ไม่เปิดเผยรายละเอียด API ให้คนไม่มี key)
    assert anonymous.post("/segment/from-features", json={"bad": 1}).status_code == 401


def test_valid_key_passes():
    r = _client("test-key").post("/segment/from-features", json={"routes": []})
    assert r.status_code == 200
    assert _client("test-key").get("/jobs/abc").status_code == 404  # ผ่าน auth แล้ว แค่ไม่มี job


def test_any_configured_key_works(monkeypatch):
    monkeypatch.setattr(security, "CONFIG", replace(security.CONFIG, api_keys=("old-key", "new-key")))
    for key in ("old-key", "new-key"):
        assert _client(key).get("/jobs/abc").status_code == 404
    assert _client("test-key").get("/jobs/abc").status_code == 401


def test_health_is_public():
    assert anonymous.get("/health").status_code == 200


def test_auth_disabled_skips_the_check(monkeypatch):
    monkeypatch.setattr(security, "CONFIG", replace(security.CONFIG, auth_disabled=True))
    assert anonymous.get("/jobs/abc").status_code == 404


def test_app_refuses_to_start_without_keys(monkeypatch):
    monkeypatch.setattr(security, "CONFIG", replace(security.CONFIG, api_keys=(), auth_disabled=False))
    with pytest.raises(RuntimeError, match="API_KEYS"):
        app_module.create_app()


def test_app_starts_without_keys_when_auth_disabled(monkeypatch, caplog):
    monkeypatch.setattr(security, "CONFIG", replace(security.CONFIG, api_keys=(), auth_disabled=True))
    with caplog.at_level("WARNING"):
        app_module.create_app()
    assert "AUTH_DISABLED" in caplog.text


def test_key_is_not_logged(caplog):
    with caplog.at_level("DEBUG"):
        _client("super-secret-guess").get("/jobs/abc")
    assert "super-secret-guess" not in caplog.text


def test_openapi_declares_the_security_scheme():
    spec = anonymous.get("/openapi.json").json()
    assert spec["components"]["securitySchemes"]["APIKeyHeader"] == {
        "type": "apiKey", "in": "header", "name": "X-API-Key", "description": "key จาก API_KEYS ใน .env ของ server",
    }
    assert spec["paths"]["/segment"]["post"]["security"] == [{"APIKeyHeader": []}]
    assert "security" not in spec["paths"]["/health"]["get"]
