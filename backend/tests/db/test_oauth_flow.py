"""End-to-end OAuth flow against the real DB with mocked providers (spec §10.4, §10.8)."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx
from sqlalchemy import func, select, text, update

from app.crypto import TokenCipher
from app.db import user_session
from app.integrations import providers as prov
from app.models import DataSource, OAuthConnection, OAuthState, TraceRow
from app.services.oauth import get_access_token
from tests.db.conftest import signup_and_login

OAUTH = dict(
    atlassian_client_id="atl-id",
    atlassian_client_secret="atl-secret",
    google_client_id="g-id",
    google_client_secret="g-secret",
    google_api_key="browser-key",
    google_app_id="123456",
)
ATL_TOKEN = "https://auth.atlassian.com/oauth/token"
G_TOKEN = "https://oauth2.googleapis.com/token"


def mock_jira(access="ACCESS-1", refresh="REFRESH-1", account="acc-1"):  # noqa: ANN201
    respx.post(ATL_TOKEN).mock(
        return_value=httpx.Response(
            200,
            json={
                "access_token": access,
                "refresh_token": refresh,
                "expires_in": 3600,
                "scope": "read:jira-work",
            },
        )
    )
    respx.get("https://api.atlassian.com/me").mock(
        return_value=httpx.Response(200, json={"account_id": account, "email": "dev@acme.com", "name": "Dev"})
    )
    respx.get("https://api.atlassian.com/oauth/token/accessible-resources").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"id": "cloud-1", "name": "acme", "url": "https://acme.atlassian.net"},
                {"id": "cloud-2", "name": "beta", "url": "https://beta.atlassian.net"},
            ],
        )
    )


def mock_google():
    respx.post(G_TOKEN).mock(
        return_value=httpx.Response(
            200, json={"access_token": "G-ACCESS", "refresh_token": "G-REFRESH", "expires_in": 3599}
        )
    )
    respx.get("https://openidconnect.googleapis.com/v1/userinfo").mock(
        return_value=httpx.Response(200, json={"sub": "g-123", "email": "dev@gmail.com"})
    )


@pytest.fixture
def oauth_client(client_factory):
    c = client_factory(**OAUTH)
    me = signup_and_login(c, f"{uuid.uuid4().hex[:6]}@example.com")
    c.user_id = uuid.UUID(me["id"])
    return c


def start(client, provider="jira") -> str:
    r = client.post(f"/api/integrations/{provider}/authorize")
    assert r.status_code == 200, r.text
    return parse_qs(urlparse(r.json()["authorization_url"]).query)["state"][0]


def callback(client, provider="jira", **params):  # noqa: ANN003, ANN201
    return client.get(f"/api/integrations/{provider}/callback", params=params, follow_redirects=False)


# --------------------------------------------------------------------------- happy paths
@respx.mock
def test_jira_connect_creates_encrypted_connection_and_site_sources(oauth_client, app_engine):
    mock_jira()
    state = start(oauth_client)
    r = callback(oauth_client, code="CODE", state=state)
    assert r.status_code == 303
    assert r.headers["location"] == "http://localhost:3000/sources?oauth=connected&provider=jira"

    with user_session(oauth_client.user_id, app_engine) as db:
        conn = db.scalar(select(OAuthConnection))
        assert conn.provider == "jira" and conn.status == "active" and conn.token_version == 1
        assert b"ACCESS-1" not in conn.access_token_enc and b"REFRESH-1" not in conn.refresh_token_enc
        sources = db.scalars(select(DataSource).order_by(DataSource.name)).all()
        assert [s.config["cloud_id"] for s in sources] == ["cloud-1", "cloud-2"]
        # telemetry: the callback produced a reviewable trace
        trace = db.scalar(select(TraceRow).where(TraceRow.kind == "oauth"))
        assert trace.attributes["outcome"] == "connected" and trace.span_count >= 4


@respx.mock
def test_raw_tokens_never_stored_anywhere_in_db(oauth_client, admin_engine):
    mock_jira(access="NEEDLE-ACCESS", refresh="NEEDLE-REFRESH")
    callback(oauth_client, code="CODE", state=start(oauth_client))
    with admin_engine.connect() as conn:
        dump = conn.execute(
            text(
                "SELECT string_agg(t::text, ' ') FROM (SELECT row_to_json(x) t FROM oauth_connections x "
                "UNION ALL SELECT row_to_json(y) FROM trace_spans y UNION ALL SELECT row_to_json(z) FROM audit_events z) q"
            )
        ).scalar()
    assert "NEEDLE" not in dump


@respx.mock
def test_list_endpoint_exposes_no_tokens(oauth_client):
    mock_jira(access="NEEDLE-ACCESS", refresh="NEEDLE-REFRESH")
    callback(oauth_client, code="CODE", state=start(oauth_client))
    body = oauth_client.get("/api/integrations").text
    assert "NEEDLE" not in body and "token_enc" not in body
    data = oauth_client.get("/api/integrations").json()
    assert data["providers"] == {"jira": {"configured": True}, "google": {"configured": True}}
    assert len(data["connections"][0]["sources"]) == 2


@respx.mock
def test_google_connect_creates_drive_source(oauth_client, app_engine):
    mock_google()
    r = callback(oauth_client, "google", code="CODE", state=start(oauth_client, "google"))
    assert "oauth=connected" in r.headers["location"]
    with user_session(oauth_client.user_id, app_engine) as db:
        assert db.scalar(select(DataSource.source_type)) == "google_drive"


@respx.mock
def test_reconnect_updates_same_connection(oauth_client, app_engine):
    mock_jira()
    callback(oauth_client, code="C1", state=start(oauth_client))
    callback(oauth_client, code="C2", state=start(oauth_client))
    with user_session(oauth_client.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).select_from(OAuthConnection)) == 1
        assert db.scalar(select(OAuthConnection.token_version)) == 2
        assert db.scalar(select(func.count()).select_from(DataSource)) == 2  # not duplicated


# --------------------------------------------------------------------------- state validation
@respx.mock
def test_state_replay_rejected(oauth_client):
    mock_jira()
    state = start(oauth_client)
    callback(oauth_client, code="CODE", state=state)
    r = callback(oauth_client, code="CODE", state=state)
    assert "reason=state_reused" in r.headers["location"]


def test_unknown_state_rejected(oauth_client):
    r = callback(oauth_client, code="CODE", state="forged-state-value")
    assert "reason=invalid_state" in r.headers["location"]


def test_expired_state_rejected(oauth_client, app_engine):
    state = start(oauth_client)
    with user_session(oauth_client.user_id, app_engine) as db:
        db.execute(update(OAuthState).values(expires_at=datetime.now(UTC) - timedelta(seconds=1)))
    assert "reason=state_expired" in callback(oauth_client, code="C", state=state).headers["location"]


def test_state_for_other_provider_rejected(oauth_client):
    state = start(oauth_client, "jira")
    r = callback(oauth_client, "google", code="C", state=state)
    assert "reason=provider_mismatch" in r.headers["location"]


def test_state_from_other_session_rejected(oauth_client):
    state = start(oauth_client)
    # same user signs in again (new session) and tries to use the old state
    email = oauth_client.get("/api/auth/me").json()["email"]
    oauth_client.post("/api/auth/login", json={"email": email, "password": "a-strong-password-123"})
    r = callback(oauth_client, code="C", state=state)
    assert "reason=session_mismatch" in r.headers["location"]


def test_state_of_another_user_rejected(client_factory, oauth_client):
    state = start(oauth_client)
    attacker = client_factory(**OAUTH)
    signup_and_login(attacker, "attacker@example.com")
    r = callback(attacker, code="C", state=state)
    assert "reason=invalid_state" in r.headers["location"]


def test_provider_error_param_redirects_safely(oauth_client):
    r = callback(oauth_client, error="access_denied", state="x")
    assert r.headers["location"].endswith("reason=access_denied")
    r = callback(oauth_client, error="<script>", state="x")
    assert "reason=provider_error" in r.headers["location"] and "script" not in r.headers["location"]


def test_callback_without_session_goes_to_login(client_factory):
    c = client_factory(**OAUTH)
    r = callback(c, code="C", state="S")
    assert r.headers["location"].startswith("http://localhost:3000/login?")


@respx.mock
def test_exchange_failure_redirects_without_details(oauth_client):
    respx.post(ATL_TOKEN).mock(return_value=httpx.Response(400, json={"error": "invalid_request"}))
    r = callback(oauth_client, code="BAD", state=start(oauth_client))
    assert "reason=exchange_failed" in r.headers["location"]
    assert "BAD" not in r.headers["location"]


def test_authorize_requires_login_and_csrf(client_factory):
    c = client_factory(**OAUTH)
    assert c.post("/api/integrations/jira/authorize").status_code == 401
    signup_and_login(c, "csrf@example.com")
    del c.headers["X-CSRF-Token"]
    assert c.post("/api/integrations/jira/authorize").status_code == 403


def test_authorize_unconfigured_provider_409(client):
    signup_and_login(client, "nocfg@example.com")
    assert client.post("/api/integrations/jira/authorize").status_code == 409


def test_picker_config_has_only_public_values(oauth_client):
    data = oauth_client.get("/api/integrations/google/picker-config").json()
    assert set(data) == {"client_id", "api_key", "app_id", "scope"}
    assert "g-secret" not in str(data)


# --------------------------------------------------------------------------- disconnect
@respx.mock
def test_disconnect_revokes_and_cascades(oauth_client, app_engine):
    mock_google()
    revoke = respx.post("https://oauth2.googleapis.com/revoke").mock(return_value=httpx.Response(200))
    callback(oauth_client, "google", code="C", state=start(oauth_client, "google"))
    conn_id = oauth_client.get("/api/integrations").json()["connections"][0]["id"]
    r = oauth_client.delete(f"/api/integrations/connections/{conn_id}")
    assert r.json() == {"deleted": True, "revoked_at_provider": True}
    assert revoke.called
    with user_session(oauth_client.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).select_from(OAuthConnection)) == 0
        assert db.scalar(select(func.count()).select_from(DataSource)) == 0


@respx.mock
def test_cannot_disconnect_another_users_connection(client_factory, oauth_client):
    mock_jira()
    callback(oauth_client, code="C", state=start(oauth_client))
    conn_id = oauth_client.get("/api/integrations").json()["connections"][0]["id"]
    other = client_factory(**OAUTH)
    signup_and_login(other, "other@example.com")
    assert other.delete(f"/api/integrations/connections/{conn_id}").status_code == 404
    assert len(oauth_client.get("/api/integrations").json()["connections"]) == 1


# --------------------------------------------------------------------------- token refresh
def _expire(app_engine, user_id):
    with user_session(user_id, app_engine) as db:
        db.execute(update(OAuthConnection).values(access_expires_at=datetime.now(UTC) - timedelta(minutes=1)))


def _ctx(oauth_client, app_engine):  # noqa: ANN202
    app = oauth_client.app
    with user_session(oauth_client.user_id, app_engine) as db:
        conn_id = db.scalar(select(OAuthConnection.id))
    return app.state.settings, app.state.token_cipher, conn_id


@respx.mock
def test_fresh_token_used_without_refresh(oauth_client, app_engine):
    mock_jira()
    callback(oauth_client, code="C", state=start(oauth_client))
    settings, cipher, cid = _ctx(oauth_client, app_engine)
    refresh_calls = len(respx.calls)
    with httpx.Client() as http:
        assert get_access_token(app_engine, settings, http, cipher, oauth_client.user_id, cid) == "ACCESS-1"
    assert len(respx.calls) == refresh_calls


@respx.mock
def test_atlassian_rotating_refresh_token_persisted(oauth_client, app_engine):
    mock_jira()
    callback(oauth_client, code="C", state=start(oauth_client))
    settings, cipher, cid = _ctx(oauth_client, app_engine)
    _expire(app_engine, oauth_client.user_id)
    respx.post(ATL_TOKEN).mock(
        return_value=httpx.Response(
            200, json={"access_token": "ACCESS-2", "refresh_token": "REFRESH-2", "expires_in": 3600}
        )
    )
    with httpx.Client() as http:
        assert get_access_token(app_engine, settings, http, cipher, oauth_client.user_id, cid) == "ACCESS-2"
    with user_session(oauth_client.user_id, app_engine) as db:
        conn = db.get(OAuthConnection, cid)
        assert cipher.decrypt(conn.refresh_token_enc, connection_id=cid, kind="refresh") == "REFRESH-2"
        assert conn.token_version == 2 and conn.last_refreshed_at is not None


@respx.mock
def test_google_refresh_without_new_refresh_token_keeps_old(oauth_client, app_engine):
    mock_google()
    callback(oauth_client, "google", code="C", state=start(oauth_client, "google"))
    settings, cipher, cid = _ctx(oauth_client, app_engine)
    _expire(app_engine, oauth_client.user_id)
    respx.post(G_TOKEN).mock(
        return_value=httpx.Response(200, json={"access_token": "G-ACCESS-2", "expires_in": 3599})
    )
    with httpx.Client() as http:
        assert get_access_token(app_engine, settings, http, cipher, oauth_client.user_id, cid) == "G-ACCESS-2"
    with user_session(oauth_client.user_id, app_engine) as db:
        conn = db.get(OAuthConnection, cid)
        assert cipher.decrypt(conn.refresh_token_enc, connection_id=cid, kind="refresh") == "G-REFRESH"


@respx.mock
def test_concurrent_refresh_is_serialised(oauth_client, app_engine):
    """N threads hit an expired token at once: exactly ONE refresh call; all get the same token."""
    mock_jira()
    callback(oauth_client, code="C", state=start(oauth_client))
    settings, cipher, cid = _ctx(oauth_client, app_engine)
    _expire(app_engine, oauth_client.user_id)

    counter = {"n": 0}

    def slow_refresh(request):  # noqa: ANN001, ANN202
        counter["n"] += 1
        time.sleep(0.3)  # widen the race window
        n = counter["n"]
        return httpx.Response(
            200, json={"access_token": f"ACCESS-R{n}", "refresh_token": f"REFRESH-R{n}", "expires_in": 3600}
        )

    respx.post(ATL_TOKEN).mock(side_effect=slow_refresh)
    results, errors = [], []

    def worker():
        try:
            with httpx.Client() as http:
                results.append(
                    get_access_token(app_engine, settings, http, cipher, oauth_client.user_id, cid)
                )
        except Exception as exc:  # pragma: no cover - surfaced by assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    assert counter["n"] == 1
    assert results == ["ACCESS-R1"] * 6
    with user_session(oauth_client.user_id, app_engine) as db:
        conn = db.get(OAuthConnection, cid)
        assert conn.token_version == 2
        assert cipher.decrypt(conn.refresh_token_enc, connection_id=cid, kind="refresh") == "REFRESH-R1"


@respx.mock
def test_invalid_grant_marks_reauth_and_stops_retrying(oauth_client, app_engine):
    mock_jira()
    callback(oauth_client, code="C", state=start(oauth_client))
    settings, cipher, cid = _ctx(oauth_client, app_engine)
    _expire(app_engine, oauth_client.user_id)
    route = respx.post(ATL_TOKEN).mock(return_value=httpx.Response(403, json={"error": "invalid_grant"}))
    with httpx.Client() as http:
        with pytest.raises(prov.ReauthorizationRequired):
            get_access_token(app_engine, settings, http, cipher, oauth_client.user_id, cid)
        calls = route.call_count
        with pytest.raises(prov.ReauthorizationRequired):  # second call fails fast, no HTTP
            get_access_token(app_engine, settings, http, cipher, oauth_client.user_id, cid)
        assert route.call_count == calls
    assert oauth_client.get("/api/integrations").json()["connections"][0]["status"] == "reauth_required"


@respx.mock
def test_transient_refresh_error_keeps_connection_active(oauth_client, app_engine):
    mock_jira()
    callback(oauth_client, code="C", state=start(oauth_client))
    settings, cipher, cid = _ctx(oauth_client, app_engine)
    _expire(app_engine, oauth_client.user_id)
    respx.post(ATL_TOKEN).mock(return_value=httpx.Response(503))
    with httpx.Client() as http, pytest.raises(prov.ProviderError):
        get_access_token(app_engine, settings, http, cipher, oauth_client.user_id, cid)
    conn = oauth_client.get("/api/integrations").json()["connections"][0]
    assert conn["status"] == "active" and "503" in conn["last_error"]


def test_stolen_ciphertext_cannot_be_used_for_other_connection(oauth_client, app_engine):
    cipher: TokenCipher = oauth_client.app.state.token_cipher
    blob = cipher.encrypt("x", connection_id=uuid.uuid4(), kind="access")
    from app.crypto import TokenDecryptionError

    with pytest.raises(TokenDecryptionError):
        cipher.decrypt(blob, connection_id=uuid.uuid4(), kind="access")
