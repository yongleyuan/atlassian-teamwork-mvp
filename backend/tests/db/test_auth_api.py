"""Authentication API tests (spec §10.3 login/session/CSRF; §10.7 brute-force protection)."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, text, update

from app.db import system_session
from app.models import AuditEvent, User, UserSession
from tests.db.conftest import PASSWORD, signup_and_login


# --------------------------------------------------------------------------- registration
def test_register_login_me_logout_flow(client):
    me = signup_and_login(client, "Alice@Example.com")
    assert me["email"] == "alice@example.com"  # normalised
    assert "password" not in str(me).lower()

    r = client.get("/api/auth/me")
    assert r.status_code == 200 and r.json()["email"] == "alice@example.com"

    r = client.post("/api/auth/logout")
    assert r.status_code == 200
    assert client.get("/api/auth/me").status_code == 401


def test_duplicate_email_is_case_insensitive(client):
    client.post("/api/auth/register", json={"email": "bob@example.com", "password": PASSWORD})
    r = client.post("/api/auth/register", json={"email": "BOB@example.com", "password": PASSWORD})
    assert r.status_code == 409


def test_weak_password_rejected(client):
    r = client.post("/api/auth/register", json={"email": "c@example.com", "password": "short"})
    assert r.status_code == 422


def test_invalid_email_rejected(client):
    r = client.post("/api/auth/register", json={"email": "not-an-email", "password": PASSWORD})
    assert r.status_code == 422


# --------------------------------------------------------------------------- login failures
def test_wrong_password_and_unknown_email_give_same_error(client):
    client.post("/api/auth/register", json={"email": "d@example.com", "password": PASSWORD})
    a = client.post("/api/auth/login", json={"email": "d@example.com", "password": "wrong-password-1"})
    b = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong-password-1"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_account_locks_after_repeated_failures(client, app_engine):
    client.post("/api/auth/register", json={"email": "e@example.com", "password": PASSWORD})
    for _ in range(5):
        client.post("/api/auth/login", json={"email": "e@example.com", "password": "wrong-password-1"})
    # Even the correct password is refused while locked.
    r = client.post("/api/auth/login", json={"email": "e@example.com", "password": PASSWORD})
    assert r.status_code == 429
    with system_session(app_engine) as s:
        assert s.scalar(select(User.locked_until).where(User.email == "e@example.com")) is not None
        events = s.scalars(select(AuditEvent.event_type)).all()
        assert events.count("login.failed") == 5 and "login.locked" in events


def test_lock_expires(client, app_engine):
    client.post("/api/auth/register", json={"email": "f@example.com", "password": PASSWORD})
    with system_session(app_engine) as s:
        s.execute(
            update(User)
            .where(User.email == "f@example.com")
            .values(locked_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    r = client.post("/api/auth/login", json={"email": "f@example.com", "password": PASSWORD})
    assert r.status_code == 200


def test_login_rate_limited_per_ip(client_factory):
    client = client_factory(login_rate_limit_per_minute=3)
    codes = [
        client.post(
            "/api/auth/login", json={"email": "x@example.com", "password": "whatever-123"}
        ).status_code
        for _ in range(4)
    ]
    assert codes[:3] == [401, 401, 401]
    assert codes[3] == 429


# --------------------------------------------------------------------------- sessions & cookies
def test_session_cookie_flags(client_factory):
    client = client_factory(cookie_secure=True)
    client.post("/api/auth/register", json={"email": "g@example.com", "password": PASSWORD})
    r = client.post("/api/auth/login", json={"email": "g@example.com", "password": PASSWORD})
    cookies = r.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith("tg_session="))
    csrf = next(c for c in cookies if c.startswith("tg_csrf="))
    assert "HttpOnly" in session and "Secure" in session and "samesite=lax" in session.lower()
    assert "HttpOnly" not in csrf and "Secure" in csrf


def test_session_token_stored_only_as_hash(client, app_engine):
    signup_and_login(client, "h@example.com")
    raw = client.cookies.get("tg_session")
    with system_session(app_engine) as s:
        hashes = s.scalars(select(UserSession.token_hash)).all()
    assert raw not in hashes and len(hashes) == 1


def test_expired_session_rejected(client, app_engine):
    signup_and_login(client, "i@example.com")
    with system_session(app_engine) as s:
        s.execute(update(UserSession).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert client.get("/api/auth/me").status_code == 401


def test_forged_session_cookie_rejected(client):
    client.cookies.set("tg_session", "forged-token-value")
    assert client.get("/api/auth/me").status_code == 401


def test_relogin_rotates_session(client, app_engine):
    signup_and_login(client, "j@example.com")
    first = client.cookies.get("tg_session")
    client.post("/api/auth/login", json={"email": "j@example.com", "password": PASSWORD})
    second = client.cookies.get("tg_session")
    assert first != second
    with system_session(app_engine) as s:
        revoked = s.scalar(text("SELECT count(*) FROM sessions WHERE revoked_at IS NOT NULL"))
    assert revoked == 1


# --------------------------------------------------------------------------- CSRF
def test_state_changing_request_without_csrf_header_rejected(client):
    signup_and_login(client, "k@example.com")
    del client.headers["X-CSRF-Token"]
    r = client.post("/api/auth/logout")
    assert r.status_code == 403
    assert client.get("/api/auth/me").status_code == 200  # still signed in


def test_wrong_csrf_token_rejected(client):
    signup_and_login(client, "l@example.com")
    client.headers["X-CSRF-Token"] = "0" * 64
    assert client.post("/api/auth/logout").status_code == 403


def test_cross_origin_post_rejected(client):
    signup_and_login(client, "m@example.com")
    r = client.post("/api/auth/logout", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_allowed_origin_post_accepted(client):
    signup_and_login(client, "n@example.com")
    r = client.post("/api/auth/logout", headers={"Origin": "http://localhost:3000"})
    assert r.status_code == 200


# --------------------------------------------------------------------------- e-mail verification
def test_email_verification_required_flow(client_factory, caplog):
    client = client_factory(email_verification_required=True)
    with caplog.at_level(logging.WARNING):
        r = client.post("/api/auth/register", json={"email": "o@example.com", "password": PASSWORD})
    assert r.status_code == 201 and r.json()["verification_required"] is True

    r = client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD})
    assert r.status_code == 403

    token = re.search(r"verify-email\?token=([\w-]+)", caplog.text).group(1)
    assert client.post("/api/auth/verify-email", json={"token": token}).status_code == 200
    # one-time use
    assert client.post("/api/auth/verify-email", json={"token": token}).status_code == 400

    r = client.post("/api/auth/login", json={"email": "o@example.com", "password": PASSWORD})
    assert r.status_code == 200 and r.json()["email_verified"] is True


def test_bogus_verification_token_rejected(client):
    assert client.post("/api/auth/verify-email", json={"token": "x" * 40}).status_code == 400


# --------------------------------------------------------------------------- headers
def test_security_headers_present(client):
    r = client.get("/api/auth/me")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert r.headers["Cache-Control"] == "no-store"


def test_ready_probe_with_real_database(client):
    assert client.get("/health/ready").json() == {"status": "ok", "checks": {"database": True}}
