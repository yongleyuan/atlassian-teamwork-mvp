"""OAuth connection lifecycle: authorize → callback → token use/refresh → disconnect.

Spec §10.4 requirements and where they are met:

* one-time, short-lived ``state`` bound to user + session + provider
  → :func:`start_authorization` / :func:`complete_authorization`
* tokens only on the backend, encrypted at rest, bound to their connection
  → :class:`app.crypto.TokenCipher`; :func:`connection_view` never exposes them
* per-connection serialised refresh, atomic write of access/refresh/expiry/
  version, stale results never overwrite newer ones, ``invalid_grant`` →
  re-authorisation state without retry loops → :func:`get_access_token`
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import Engine, select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.crypto import TokenCipher
from app.db import user_session
from app.integrations import providers as prov
from app.models import AuditEvent, DataSource, OAuthConnection, OAuthState
from app.security import hash_token, new_token
from app.services.auth import SessionInfo
from app.telemetry import metrics
from app.telemetry.tracing import span

log = logging.getLogger(__name__)

STATE_TTL = timedelta(minutes=10)
REFRESH_SKEW = timedelta(seconds=60)


class OAuthFlowError(Exception):
    """User-facing failure in the authorize/callback flow; ``reason`` is a short safe code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- authorize
def start_authorization(db: Session, settings: Settings, user: SessionInfo, provider_name: str) -> str:
    provider = prov.get_provider(provider_name, settings)
    if not provider.configured:
        raise prov.ProviderNotConfigured(provider_name)
    state = new_token()
    db.add(
        OAuthState(
            user_id=user.user_id,
            session_id=user.session_id,
            provider=provider_name,
            state_hash=hash_token(state),
            expires_at=_now() + STATE_TTL,
        )
    )
    db.flush()
    return prov.authorization_url(provider, state)


# --------------------------------------------------------------------------- callback
def _consume_state(db: Session, user: SessionInfo, provider_name: str, state: str) -> None:
    row = db.scalar(select(OAuthState).where(OAuthState.state_hash == hash_token(state)).with_for_update())
    # RLS already hides other users' states; the explicit checks below cover the rest.
    if row is None:
        raise OAuthFlowError("invalid_state")
    if row.used_at is not None:
        raise OAuthFlowError("state_reused")
    row.used_at = _now()  # consumed even if the rest fails: strictly one-time
    db.flush()
    if row.expires_at <= _now():
        raise OAuthFlowError("state_expired")
    if row.provider != provider_name:
        raise OAuthFlowError("provider_mismatch")
    if row.session_id != user.session_id:
        raise OAuthFlowError("session_mismatch")


def _ensure_sources(db: Session, conn: OAuthConnection, identity: prov.Identity) -> list[DataSource]:
    existing = {
        (s.config or {}).get("cloud_id") or s.source_type: s
        for s in db.scalars(select(DataSource).where(DataSource.connection_id == conn.id))
    }
    sources: list[DataSource] = []
    if conn.provider == "jira":
        for site in identity.attributes.get("sites", []):
            src = existing.get(site["id"])
            if src is None:
                src = DataSource(
                    user_id=conn.user_id,
                    connection_id=conn.id,
                    source_type="jira",
                    name=f"Jira · {site['name'] or site['url']}",
                    config={"cloud_id": site["id"], "site_url": site["url"], "site_name": site["name"]},
                )
                db.add(src)
            sources.append(src)
    else:
        src = existing.get("google_drive")
        if src is None:
            src = DataSource(
                user_id=conn.user_id,
                connection_id=conn.id,
                source_type="google_drive",
                name=f"Google Drive · {identity.label}",
                config={},
            )
            db.add(src)
        sources.append(src)
    db.flush()
    return sources


def complete_authorization(
    db: Session,
    settings: Settings,
    http: httpx.Client,
    cipher: TokenCipher,
    user: SessionInfo,
    provider_name: str,
    code: str,
    state: str,
) -> OAuthConnection:
    provider = prov.get_provider(provider_name, settings)
    with span("oauth.state.validate", provider=provider_name):
        _consume_state(db, user, provider_name, state)
    db.commit()  # persist consumption before any network call

    with span("oauth.code.exchange", provider=provider_name) as sp:
        tokens = prov.exchange_code(provider, code, http)
        sp.set(has_refresh_token=tokens.refresh_token is not None, scope=tokens.scope)
    with span("oauth.identity.fetch", provider=provider_name) as sp:
        identity = prov.fetch_identity(provider, tokens.access_token, http)
        sp.set(sites=len(identity.attributes.get("sites", [])))

    conn = db.scalar(
        select(OAuthConnection).where(
            OAuthConnection.provider == provider_name,
            OAuthConnection.external_account_id == identity.account_id,
        )
    )
    if conn is None:
        conn = OAuthConnection(
            id=uuid.uuid4(),
            user_id=user.user_id,
            provider=provider_name,
            external_account_id=identity.account_id,
        )
        db.add(conn)
    conn.account_label = identity.label
    conn.scopes = tokens.scope or " ".join(provider.scopes)
    conn.status = "active"
    conn.last_error = ""
    conn.attributes = identity.attributes
    conn.access_token_enc = cipher.encrypt(tokens.access_token, connection_id=conn.id, kind="access")
    if tokens.refresh_token:
        conn.refresh_token_enc = cipher.encrypt(tokens.refresh_token, connection_id=conn.id, kind="refresh")
    conn.access_expires_at = tokens.expires_at
    conn.token_version = (conn.token_version or 0) + 1
    conn.updated_at = _now()
    db.flush()

    with span("oauth.sources.ensure", provider=provider_name) as sp:
        sources = _ensure_sources(db, conn, identity)
        sp.set(sources=len(sources))
    db.add(
        AuditEvent(
            user_id=user.user_id,
            event_type="integration.connected",
            details={"provider": provider_name, "connection_id": str(conn.id)},
        )
    )
    return conn


# --------------------------------------------------------------------------- token use
def _valid(conn: OAuthConnection) -> bool:
    return (
        conn.access_token_enc is not None
        and conn.access_expires_at is not None
        and conn.access_expires_at - REFRESH_SKEW > _now()
    )


def get_access_token(
    engine: Engine,
    settings: Settings,
    http: httpx.Client,
    cipher: TokenCipher,
    user_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> str:
    """Return a usable access token, refreshing at most once across concurrent callers.

    Fast path: no lock while the token is fresh. Slow path: ``SELECT … FOR UPDATE``
    serialises refreshers on this connection row; whoever waits re-reads and reuses
    the winner's token. The final ``UPDATE … WHERE token_version = :seen`` is a
    compare-and-swap so an out-of-date result can never overwrite a newer token.
    """
    with span("oauth.token.get") as sp:
        with user_session(user_id, engine) as db:
            conn = db.get(OAuthConnection, connection_id)
            if conn is None:
                raise prov.ProviderError("connection not found")
            provider_name = conn.provider
            sp.set(provider=provider_name)
            if conn.status != "active":
                raise prov.ReauthorizationRequired(f"{provider_name} connection needs re-authorisation")
            if _valid(conn):
                sp.set(outcome="cached")
                return cipher.decrypt(conn.access_token_enc, connection_id=conn.id, kind="access")

        with user_session(user_id, engine) as db:
            conn = db.scalar(
                select(OAuthConnection).where(OAuthConnection.id == connection_id).with_for_update()
            )
            if conn.status != "active":
                raise prov.ReauthorizationRequired(f"{provider_name} connection needs re-authorisation")
            if _valid(conn):  # another caller refreshed while we waited for the lock
                metrics.OAUTH_REFRESH.labels(provider_name, "reused").inc()
                sp.set(outcome="reused_concurrent_refresh", token_version=conn.token_version)
                return cipher.decrypt(conn.access_token_enc, connection_id=conn.id, kind="access")
            if conn.refresh_token_enc is None:
                conn.status = "reauth_required"
                conn.last_error = "no refresh token stored"
                db.commit()
                raise prov.ReauthorizationRequired("no refresh token stored")

            seen_version = conn.token_version
            refresh_token = cipher.decrypt(conn.refresh_token_enc, connection_id=conn.id, kind="refresh")
            provider = prov.get_provider(provider_name, settings)
            try:
                with span("oauth.token.refresh", provider=provider_name, token_version=seen_version) as rsp:
                    tokens = prov.refresh_access_token(provider, refresh_token, http)
                    rsp.set(rotated=tokens.refresh_token is not None)
            except prov.ReauthorizationRequired as exc:
                conn.status = "reauth_required"
                conn.last_error = str(exc)
                db.commit()
                metrics.OAUTH_REFRESH.labels(provider_name, "reauth_required").inc()
                sp.set(outcome="reauth_required")
                raise
            except prov.ProviderError as exc:
                conn.last_error = str(exc)
                db.commit()
                metrics.OAUTH_REFRESH.labels(provider_name, "error").inc()
                sp.set(outcome="error")
                raise

            # Atlassian rotates refresh tokens (must persist the new one); Google usually
            # returns none (keep the existing one).
            new_refresh_enc = (
                cipher.encrypt(tokens.refresh_token, connection_id=conn.id, kind="refresh")
                if tokens.refresh_token
                else conn.refresh_token_enc
            )
            result = db.execute(
                update(OAuthConnection)
                .where(OAuthConnection.id == conn.id, OAuthConnection.token_version == seen_version)
                .values(
                    access_token_enc=cipher.encrypt(
                        tokens.access_token, connection_id=conn.id, kind="access"
                    ),
                    refresh_token_enc=new_refresh_enc,
                    access_expires_at=tokens.expires_at,
                    token_version=seen_version + 1,
                    last_refreshed_at=_now(),
                    last_error="",
                    updated_at=_now(),
                )
                .execution_options(synchronize_session=False)
            )
            if result.rowcount != 1:  # pragma: no cover - impossible while holding the row lock
                raise prov.ProviderError("token version changed during refresh")
            metrics.OAUTH_REFRESH.labels(provider_name, "refreshed").inc()
            sp.set(outcome="refreshed", token_version=seen_version + 1)
            return tokens.access_token


# --------------------------------------------------------------------------- disconnect
def disconnect(
    db: Session, settings: Settings, http: httpx.Client, cipher: TokenCipher, conn: OAuthConnection
) -> bool:
    """Revoke at the provider (best effort), then delete the connection. Data sources,
    selected resources, entities, chunks and relationships cascade away with it, and
    queued jobs for those sources are deleted too (spec §10.3: stop syncing on revoke)."""
    provider = prov.get_provider(conn.provider, settings)
    revoked = False
    with span("oauth.revoke", provider=conn.provider) as sp:
        enc = conn.refresh_token_enc or conn.access_token_enc
        if enc is not None and provider.revoke_url:
            kind = "refresh" if conn.refresh_token_enc is not None else "access"
            try:
                token = cipher.decrypt(enc, connection_id=conn.id, kind=kind)
                revoked = prov.revoke_token(provider, token, http)
            except Exception:  # never block a local disconnect on the provider
                log.warning("provider revocation failed for %s connection", conn.provider)
        sp.set(revoked_at_provider=revoked)
    db.add(
        AuditEvent(
            user_id=conn.user_id,
            event_type="integration.disconnected",
            details={"provider": conn.provider, "connection_id": str(conn.id), "revoked": revoked},
        )
    )
    db.delete(conn)
    db.flush()
    return revoked


def connection_view(conn: OAuthConnection) -> dict:
    """Public representation. Deliberately lists fields instead of dumping the row."""
    return {
        "id": str(conn.id),
        "provider": conn.provider,
        "account_label": conn.account_label,
        "status": conn.status,
        "scopes": conn.scopes.split(),
        "access_expires_at": conn.access_expires_at.isoformat() if conn.access_expires_at else None,
        "last_refreshed_at": conn.last_refreshed_at.isoformat() if conn.last_refreshed_at else None,
        "last_error": conn.last_error,
        "created_at": conn.created_at.isoformat() if conn.created_at else None,
        "sites": conn.attributes.get("sites", []) if conn.provider == "jira" else [],
    }
