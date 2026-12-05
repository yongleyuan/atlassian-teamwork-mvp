"""Provider client: authorize URLs, token exchange/refresh, error classification."""

from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import respx

from app.config import Settings
from app.integrations import providers as prov

SETTINGS = Settings(
    _env_file=None,
    atlassian_client_id="atl-id",
    atlassian_client_secret="atl-secret",
    google_client_id="g-id",
    google_client_secret="g-secret",
)


def test_jira_authorize_url_has_required_params():
    p = prov.get_provider("jira", SETTINGS)
    q = parse_qs(urlparse(prov.authorization_url(p, "STATE123")).query)
    assert q["audience"] == ["api.atlassian.com"]
    assert q["prompt"] == ["consent"]
    assert q["response_type"] == ["code"]
    assert q["state"] == ["STATE123"]
    assert q["redirect_uri"] == [SETTINGS.atlassian_redirect_uri]
    scopes = q["scope"][0].split()
    assert {"read:jira-work", "read:jira-user", "offline_access"} <= set(scopes)
    assert not any(s.startswith("write:") for s in scopes)  # read-only by design


def test_google_authorize_url_requests_offline_drive_file_only():
    p = prov.get_provider("google", SETTINGS)
    q = parse_qs(urlparse(prov.authorization_url(p, "S")).query)
    assert q["access_type"] == ["offline"]
    scopes = q["scope"][0].split()
    assert "https://www.googleapis.com/auth/drive.file" in scopes
    assert "https://www.googleapis.com/auth/drive" not in scopes  # never full-drive
    assert "https://www.googleapis.com/auth/drive.readonly" not in scopes


def test_unconfigured_provider_refuses():
    p = prov.get_provider("jira", Settings(_env_file=None))
    assert not p.configured
    with pytest.raises(prov.ProviderNotConfigured):
        prov.authorization_url(p, "s")


def test_unknown_provider():
    with pytest.raises(ValueError):
        prov.get_provider("slack", SETTINGS)


@respx.mock
def test_atlassian_exchange_uses_json_body():
    route = respx.post("https://auth.atlassian.com/oauth/token").mock(
        return_value=httpx.Response(200, json={"access_token": "A", "refresh_token": "R", "expires_in": 3600})
    )
    with httpx.Client() as c:
        ts = prov.exchange_code(prov.get_provider("jira", SETTINGS), "CODE", c)
    assert ts.access_token == "A" and ts.refresh_token == "R"
    body = route.calls[0].request.content
    assert b'"grant_type": "authorization_code"' in body or b'"grant_type":"authorization_code"' in body
    assert route.calls[0].request.headers["content-type"].startswith("application/json")


@respx.mock
def test_google_refresh_uses_form_body_and_may_omit_refresh_token():
    route = respx.post("https://oauth2.googleapis.com/token").mock(
        return_value=httpx.Response(200, json={"access_token": "A2", "expires_in": 3599})
    )
    with httpx.Client() as c:
        ts = prov.refresh_access_token(prov.get_provider("google", SETTINGS), "R", c)
    assert ts.access_token == "A2" and ts.refresh_token is None
    assert b"grant_type=refresh_token" in route.calls[0].request.content


@respx.mock
def test_invalid_grant_classified_as_reauth():
    respx.post("https://auth.atlassian.com/oauth/token").mock(
        return_value=httpx.Response(403, json={"error": "invalid_grant", "error_description": "Unknown"})
    )
    with httpx.Client() as c, pytest.raises(prov.ReauthorizationRequired):
        prov.refresh_access_token(prov.get_provider("jira", SETTINGS), "R", c)


@respx.mock
def test_server_error_is_transient_and_body_not_leaked():
    respx.post("https://auth.atlassian.com/oauth/token").mock(
        return_value=httpx.Response(500, text='{"client_secret":"atl-secret"}')
    )
    with httpx.Client() as c, pytest.raises(prov.ProviderError) as info:
        prov.refresh_access_token(prov.get_provider("jira", SETTINGS), "R", c)
    assert not isinstance(info.value, prov.ReauthorizationRequired)
    assert "atl-secret" not in str(info.value)


@respx.mock
def test_network_error_wrapped():
    respx.post("https://auth.atlassian.com/oauth/token").mock(side_effect=httpx.ConnectError("down"))
    with httpx.Client() as c, pytest.raises(prov.ProviderError):
        prov.refresh_access_token(prov.get_provider("jira", SETTINGS), "R", c)


@respx.mock
def test_jira_identity_includes_sites():
    respx.get("https://api.atlassian.com/me").mock(
        return_value=httpx.Response(200, json={"account_id": "acc-1", "email": "a@x.com", "name": "A"})
    )
    respx.get("https://api.atlassian.com/oauth/token/accessible-resources").mock(
        return_value=httpx.Response(
            200, json=[{"id": "cloud-1", "name": "acme", "url": "https://acme.atlassian.net"}]
        )
    )
    with httpx.Client() as c:
        ident = prov.fetch_identity(prov.get_provider("jira", SETTINGS), "A", c)
    assert ident.account_id == "acc-1" and ident.label == "a@x.com"
    assert ident.attributes["sites"][0]["id"] == "cloud-1"


@respx.mock
def test_google_revoke():
    respx.post("https://oauth2.googleapis.com/revoke").mock(return_value=httpx.Response(200))
    with httpx.Client() as c:
        assert prov.revoke_token(prov.get_provider("google", SETTINGS), "R", c) is True
        assert prov.revoke_token(prov.get_provider("jira", SETTINGS), "R", c) is False  # no endpoint
