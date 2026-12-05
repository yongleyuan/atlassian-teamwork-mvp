"""OAuth provider definitions and token-endpoint client (spec §10.4).

Endpoints and scopes follow the providers' public documentation:

* Atlassian OAuth 2.0 (3LO):
  https://developer.atlassian.com/cloud/jira/platform/oauth-2-3lo-apps/
  Refresh tokens **rotate** — every refresh returns a new one that must be stored.
* Google OAuth 2.0 for web server apps:
  https://developers.google.com/identity/protocols/oauth2/web-server
  ``drive.file`` = per-file access to files the user picks or the app creates.
  Refresh responses usually do **not** include a new refresh token.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx

from app.config import Settings

HTTP_TIMEOUT = httpx.Timeout(15.0, connect=5.0)


class ProviderError(Exception):
    """Transient or configuration error talking to a provider."""


class ReauthorizationRequired(ProviderError):
    """Refresh token is invalid/revoked (``invalid_grant``); the user must reconnect."""


class ProviderNotConfigured(ProviderError):
    pass


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    expires_at: datetime
    refresh_token: str | None
    scope: str = ""


@dataclass(frozen=True)
class Identity:
    account_id: str
    label: str
    attributes: dict = field(default_factory=dict)


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    authorize_url: str
    token_url: str
    scopes: tuple[str, ...]
    extra_authorize_params: dict[str, str]
    token_request_json: bool  # Atlassian wants JSON; Google wants form encoding
    client_id: str
    client_secret: str
    redirect_uri: str
    revoke_url: str | None = None

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)


PROVIDERS = ("jira", "google")


def get_provider(name: str, settings: Settings) -> ProviderConfig:
    if name == "jira":
        return ProviderConfig(
            name="jira",
            authorize_url="https://auth.atlassian.com/authorize",
            token_url="https://auth.atlassian.com/oauth/token",  # noqa: S106 - URL, not a secret
            scopes=("read:jira-work", "read:jira-user", "read:me", "offline_access"),
            extra_authorize_params={"audience": "api.atlassian.com", "prompt": "consent"},
            token_request_json=True,
            client_id=settings.atlassian_client_id,
            client_secret=settings.atlassian_client_secret,
            redirect_uri=settings.atlassian_redirect_uri,
        )
    if name == "google":
        return ProviderConfig(
            name="google",
            authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
            token_url="https://oauth2.googleapis.com/token",  # noqa: S106 - URL, not a secret
            scopes=("openid", "email", "https://www.googleapis.com/auth/drive.file"),
            extra_authorize_params={
                "access_type": "offline",
                "prompt": "consent",
                "include_granted_scopes": "true",
            },
            token_request_json=False,
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret,
            redirect_uri=settings.google_redirect_uri,
            revoke_url="https://oauth2.googleapis.com/revoke",
        )
    raise ValueError(f"unknown provider: {name}")


def authorization_url(provider: ProviderConfig, state: str) -> str:
    if not provider.configured:
        raise ProviderNotConfigured(f"{provider.name} OAuth client is not configured")
    params = {
        "client_id": provider.client_id,
        "redirect_uri": provider.redirect_uri,  # must exactly match the registered URI
        "response_type": "code",
        "scope": " ".join(provider.scopes),
        "state": state,
        **provider.extra_authorize_params,
    }
    return f"{provider.authorize_url}?{urlencode(params)}"


def _post_token(provider: ProviderConfig, data: dict[str, str], client: httpx.Client) -> TokenSet:
    body = {"client_id": provider.client_id, "client_secret": provider.client_secret, **data}
    try:
        if provider.token_request_json:
            resp = client.post(provider.token_url, json=body, timeout=HTTP_TIMEOUT)
        else:
            resp = client.post(provider.token_url, data=body, timeout=HTTP_TIMEOUT)
    except httpx.HTTPError as exc:
        raise ProviderError(f"{provider.name} token endpoint unreachable: {type(exc).__name__}") from exc

    payload: dict = {}
    with contextlib.suppress(ValueError):
        payload = resp.json()
    if resp.status_code >= 400:
        error = str(payload.get("error", "")).lower()
        if error == "invalid_grant":
            raise ReauthorizationRequired(f"{provider.name} rejected the grant (invalid_grant)")
        # Never include the response body: it may echo credentials.
        raise ProviderError(
            f"{provider.name} token endpoint returned {resp.status_code} ({error or 'error'})"
        )

    if "access_token" not in payload:
        raise ProviderError(f"{provider.name} token response missing access_token")
    expires_in = int(payload.get("expires_in", 3600))
    return TokenSet(
        access_token=payload["access_token"],
        refresh_token=payload.get("refresh_token"),
        expires_at=datetime.now(UTC) + timedelta(seconds=expires_in),
        scope=payload.get("scope", ""),
    )


def exchange_code(provider: ProviderConfig, code: str, client: httpx.Client) -> TokenSet:
    return _post_token(
        provider,
        {"grant_type": "authorization_code", "code": code, "redirect_uri": provider.redirect_uri},
        client,
    )


def refresh_access_token(provider: ProviderConfig, refresh_token: str, client: httpx.Client) -> TokenSet:
    return _post_token(provider, {"grant_type": "refresh_token", "refresh_token": refresh_token}, client)


def fetch_identity(provider: ProviderConfig, access_token: str, client: httpx.Client) -> Identity:
    headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
    try:
        if provider.name == "jira":
            me = client.get("https://api.atlassian.com/me", headers=headers, timeout=HTTP_TIMEOUT)
            me.raise_for_status()
            info = me.json()
            sites = client.get(
                "https://api.atlassian.com/oauth/token/accessible-resources",
                headers=headers,
                timeout=HTTP_TIMEOUT,
            )
            sites.raise_for_status()
            return Identity(
                account_id=info["account_id"],
                label=info.get("email") or info.get("name") or info["account_id"],
                attributes={
                    "name": info.get("name", ""),
                    "sites": [
                        {"id": s["id"], "name": s.get("name", ""), "url": s.get("url", "")}
                        for s in sites.json()
                    ],
                },
            )
        info = client.get(
            "https://openidconnect.googleapis.com/v1/userinfo", headers=headers, timeout=HTTP_TIMEOUT
        )
        info.raise_for_status()
        data = info.json()
        return Identity(account_id=data["sub"], label=data.get("email", data["sub"]), attributes={})
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise ProviderError(f"could not fetch {provider.name} identity: {type(exc).__name__}") from exc


def revoke_token(provider: ProviderConfig, token: str, client: httpx.Client) -> bool:
    """Best-effort revocation. Atlassian has no public 3LO revoke endpoint (users revoke in
    their account settings), so only Google is called."""
    if not provider.revoke_url:
        return False
    try:
        resp = client.post(provider.revoke_url, data={"token": token}, timeout=HTTP_TIMEOUT)
        return resp.status_code == 200
    except httpx.HTTPError:
        return False
