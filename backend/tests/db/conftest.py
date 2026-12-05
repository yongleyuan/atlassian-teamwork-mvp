"""Fixtures for tests that need a real PostgreSQL + pgvector.

Start the throwaway server with ``make test-db-up``. Each test session creates
a fresh database ``teamwork_test``, runs the Alembic migrations as the admin
(superuser) role, and connects the application as the least-privilege
``teamwork_app`` role so Row-Level Security is actually exercised.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from app.db import system_session
from app.models import User

TEST_DB = "teamwork_test"
APP_ROLE = "teamwork_app"
APP_PASSWORD = "app-test-password"
BACKEND_DIR = Path(__file__).resolve().parents[2]


def pytest_collection_modifyitems(config, items):  # noqa: ANN001
    for item in items:
        if "tests/db/" in str(item.fspath).replace(os.sep, "/"):
            item.add_marker(pytest.mark.db)


@pytest.fixture(scope="session")
def superuser_url() -> str:
    url = os.environ.get("TEST_DATABASE_SUPERUSER_URL")
    if not url:
        pytest.skip("TEST_DATABASE_SUPERUSER_URL not set (run `make test-db-up` and use `make test-db`)")
    return url


@pytest.fixture(scope="session")
def admin_url(superuser_url: str) -> str:
    return make_url(superuser_url).set(database=TEST_DB).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def app_url(admin_url: str) -> str:
    return (
        make_url(admin_url)
        .set(username=APP_ROLE, password=APP_PASSWORD)
        .render_as_string(hide_password=False)
    )


@pytest.fixture(scope="session")
def migrated_db(superuser_url: str, admin_url: str) -> str:
    root = create_engine(superuser_url, isolation_level="AUTOCOMMIT")
    with root.connect() as conn:
        conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB} WITH (FORCE)"))
        conn.execute(text(f"CREATE DATABASE {TEST_DB}"))
        exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": APP_ROLE}).first()
        if not exists:
            conn.execute(text(f"CREATE ROLE {APP_ROLE} LOGIN PASSWORD '{APP_PASSWORD}'"))
        else:
            conn.execute(text(f"ALTER ROLE {APP_ROLE} LOGIN PASSWORD '{APP_PASSWORD}'"))
    root.dispose()

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={admin_url}"]})()
    command.upgrade(cfg, "head")
    return admin_url


@pytest.fixture(scope="session")
def admin_engine(migrated_db: str) -> Iterator[Engine]:
    engine = create_engine(migrated_db)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(migrated_db: str, app_url: str) -> Iterator[Engine]:
    engine = create_engine(app_url)
    yield engine
    engine.dispose()


@pytest.fixture(autouse=True)
def _clean_tables(admin_engine: Engine) -> Iterator[None]:
    yield
    with admin_engine.begin() as conn:
        tables = conn.execute(
            text(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename <> 'alembic_version'"
            )
        ).scalars()
        conn.execute(text("TRUNCATE " + ", ".join(tables) + " CASCADE"))


@pytest.fixture
def make_user(app_engine: Engine):
    def _make(email: str | None = None) -> uuid.UUID:
        with system_session(app_engine) as s:
            user = User(email=email or f"{uuid.uuid4().hex[:8]}@example.com", password_hash="x")
            s.add(user)
            s.flush()
            return user.id

    return _make


# --------------------------------------------------------------------------- API helpers
@pytest.fixture
def settings_factory(app_url: str):
    from app.config import Settings

    def _make(**overrides) -> Settings:  # noqa: ANN003
        base = dict(
            _env_file=None,
            app_env="test",
            database_url=app_url,
            session_secret="test-session-secret-" + "x" * 32,
            token_encryption_key="",
            frontend_origin="http://localhost:3000",
        )
        base.update(overrides)
        return Settings(**base)

    return _make


@pytest.fixture
def client_factory(settings_factory):
    from fastapi.testclient import TestClient

    from app.main import create_app

    def _make(**overrides) -> TestClient:  # noqa: ANN003
        return TestClient(create_app(settings_factory(**overrides)), base_url="http://localhost:8000")

    return _make


@pytest.fixture
def client(client_factory):
    return client_factory()


PASSWORD = "a-strong-password-123"


def signup_and_login(client, email: str, password: str = PASSWORD):  # noqa: ANN001, ANN201
    """Register + login; afterwards the client sends the CSRF header automatically."""
    r = client.post("/api/auth/register", json={"email": email, "password": password})
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    client.headers["X-CSRF-Token"] = client.cookies.get("tg_csrf")
    return r.json()
