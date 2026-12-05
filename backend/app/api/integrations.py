"""Integration endpoints: list, authorize, OAuth callback, disconnect, Picker config.

The callback is a top-level GET from the provider, so it carries no CSRF
header; the one-time ``state`` (bound to this user's session) is the CSRF
defence there. After the code exchange the browser is redirected to a
frontend page whose URL contains no codes, tokens or state (spec §10.4).
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from fastapi.responses import RedirectResponse
from sqlalchemy import select

from app.api.deps import CurrentUser, SettingsDep, UserDB, optional_user
from app.crypto import TokenCipher
from app.db import make_session
from app.integrations import providers as prov
from app.models import DataSource, OAuthConnection
from app.services import oauth as svc
from app.services.auth import SessionInfo
from app.telemetry.tracing import start_trace

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/integrations", tags=["integrations"])

ProviderName = Annotated[str, Path(pattern="^(jira|google)$")]
SAFE_REASONS = {
    "access_denied",
    "invalid_state",
    "state_reused",
    "state_expired",
    "provider_mismatch",
    "session_mismatch",
    "exchange_failed",
    "not_configured",
    "missing_code",
}


def _cipher(request: Request) -> TokenCipher:
    return request.app.state.token_cipher


def _frontend(settings, path: str, **params: str) -> RedirectResponse:  # noqa: ANN001
    url = f"{settings.frontend_origin.rstrip('/')}{path}"
    if params:
        url += "?" + urlencode(params)
    return RedirectResponse(url, status_code=status.HTTP_303_SEE_OTHER)


@router.get("")
def list_integrations(db: UserDB, settings: SettingsDep) -> dict:
    conns = db.scalars(select(OAuthConnection).order_by(OAuthConnection.created_at)).all()
    sources = db.scalars(select(DataSource).where(DataSource.connection_id.is_not(None))).all()
    by_conn: dict[uuid.UUID, list[dict]] = {}
    for s in sources:
        by_conn.setdefault(s.connection_id, []).append(
            {"id": str(s.id), "name": s.name, "source_type": s.source_type}
        )
    return {
        "providers": {
            name: {"configured": prov.get_provider(name, settings).configured} for name in prov.PROVIDERS
        },
        "connections": [{**svc.connection_view(c), "sources": by_conn.get(c.id, [])} for c in conns],
    }


@router.post("/{provider}/authorize")
def authorize(provider: ProviderName, user: CurrentUser, db: UserDB, settings: SettingsDep) -> dict:
    try:
        url = svc.start_authorization(db, settings, user, provider)
    except prov.ProviderNotConfigured as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail=f"{provider} OAuth is not configured on this server (see docs/setup).",
        ) from exc
    return {"authorization_url": url}


@router.get("/{provider}/callback", include_in_schema=False)
def callback(
    provider: ProviderName,
    request: Request,
    settings: SettingsDep,
    user: Annotated[SessionInfo | None, Depends(optional_user)],
    code: str | None = Query(default=None, max_length=2048),
    state: str | None = Query(default=None, max_length=512),
    error: str | None = Query(default=None, max_length=200),
) -> RedirectResponse:
    if user is None:
        return _frontend(settings, "/login", next="/sources", oauth="session_expired")

    with start_trace("oauth", name="oauth.callback", user_id=user.user_id, provider=provider) as trace:
        if error:
            reason = error if error in SAFE_REASONS else "provider_error"
            trace.set(outcome=reason)
            return _frontend(settings, "/sources", oauth="error", provider=provider, reason=reason)
        if not code or not state:
            trace.set(outcome="missing_code")
            return _frontend(settings, "/sources", oauth="error", provider=provider, reason="missing_code")

        db = make_session(request.app.state.engine, user_id=user.user_id)
        try:
            conn = svc.complete_authorization(
                db, settings, request.app.state.http_client, _cipher(request), user, provider, code, state
            )
            db.commit()
            trace.set(outcome="connected", connection_id=conn.id)
        except svc.OAuthFlowError as exc:
            db.commit()  # keep the state marked as used
            trace.set(outcome=exc.reason)
            return _frontend(settings, "/sources", oauth="error", provider=provider, reason=exc.reason)
        except prov.ProviderError:
            db.rollback()
            log.warning("OAuth code exchange failed for provider %s", provider)
            trace.set(outcome="exchange_failed")
            return _frontend(settings, "/sources", oauth="error", provider=provider, reason="exchange_failed")
        finally:
            db.close()
    return _frontend(settings, "/sources", oauth="connected", provider=provider)


@router.delete("/connections/{connection_id}")
def delete_connection(connection_id: uuid.UUID, request: Request, db: UserDB, settings: SettingsDep) -> dict:
    conn = db.get(OAuthConnection, connection_id)  # RLS: another user's id simply isn't found
    if conn is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Connection not found")
    revoked = svc.disconnect(db, settings, request.app.state.http_client, _cipher(request), conn)
    return {"deleted": True, "revoked_at_provider": revoked}


@router.get("/google/picker-config")
def google_picker_config(user: CurrentUser, settings: SettingsDep) -> dict:
    """Public, browser-safe values for the Google Picker. The browser obtains its own
    short-lived drive.file token through Google Identity Services; our server-side tokens
    are never sent to the frontend."""
    if not (settings.google_client_id and settings.google_api_key and settings.google_app_id):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Google Picker is not configured")
    return {
        "client_id": settings.google_client_id,
        "api_key": settings.google_api_key,
        "app_id": settings.google_app_id,
        "scope": "https://www.googleapis.com/auth/drive.file",
    }
