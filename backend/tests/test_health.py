from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def test_live_probe_returns_ok():
    client = TestClient(create_app(Settings(_env_file=None, app_env="test")))
    resp = client.get("/health/live")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_docs_disabled_in_production():
    settings = Settings(
        _env_file=None,
        app_env="production",
        session_secret="x" * 48,
        token_encryption_key="0IkWY0yDQ6tN6rkwQ1C1n1Pt7Hk4Sg0Ihj8UuAvP9Rk=",
        cookie_secure=True,
        app_base_url="https://a.example.com",
        atlassian_redirect_uri="https://a.example.com/cb",
        google_redirect_uri="https://a.example.com/cb",
    )
    client = TestClient(create_app(settings))
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404
