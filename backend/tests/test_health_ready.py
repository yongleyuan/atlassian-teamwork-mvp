from fastapi.testclient import TestClient

from app.api import health
from app.config import Settings
from app.main import create_app


def _client():
    return TestClient(create_app(Settings(_env_file=None, app_env="test")))


def test_ready_ok_when_database_answers(monkeypatch):
    monkeypatch.setattr(health, "check_database", lambda engine: True)
    resp = _client().get("/health/ready")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "checks": {"database": True}}


def test_ready_503_without_leaking_details(monkeypatch):
    monkeypatch.setattr(health, "check_database", lambda engine: False)
    resp = _client().get("/health/ready")
    assert resp.status_code == 503
    body = resp.text
    assert "password" not in body and "postgresql" not in body
    assert resp.json()["checks"] == {"database": False}
