"""FastAPI dependencies: DB sessions, current user, CSRF, rate limits.

The *only* source of ``user_id`` for any data access is
:func:`current_user`, which resolves the HttpOnly session cookie. Client
supplied ids are never trusted (spec §10.3).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import make_session
from app.security import csrf_valid
from app.services.auth import SessionInfo, resolve_session

SESSION_COOKIE = "tg_session"
CSRF_COOKIE = "tg_csrf"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def system_db(request: Request) -> Iterator[Session]:
    """Session without user context — auth tables only."""
    db = make_session(request.app.state.engine)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def optional_user(request: Request) -> SessionInfo | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    db = make_session(request.app.state.engine)
    try:
        info = resolve_session(db, token)
        db.commit()
        return info
    finally:
        db.close()


def current_user(
    request: Request, info: Annotated[SessionInfo | None, Depends(optional_user)]
) -> SessionInfo:
    if info is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Not signed in")
    settings: Settings = request.app.state.settings
    if settings.email_verification_required and not info.email_verified:
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="E-mail address not verified")
    return info


def _origin_allowed(request: Request, settings: Settings) -> bool:
    origin = request.headers.get("origin")
    if origin is None:
        return True  # non-browser clients; CSRF token still required
    allowed = {settings.frontend_origin.rstrip("/"), settings.app_base_url.rstrip("/")}
    return origin.rstrip("/") in allowed


def csrf_protect(request: Request) -> None:
    """Reject cross-site state-changing requests (spec §10.3 CSRF protection)."""
    if request.method in SAFE_METHODS:
        return
    settings: Settings = request.app.state.settings
    if not _origin_allowed(request, settings):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Cross-origin request rejected")
    token = request.cookies.get(SESSION_COOKIE)
    if token and not csrf_valid(token, request.headers.get(CSRF_HEADER), settings.session_secret):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="Missing or invalid CSRF token")


def user_db(
    request: Request,
    user: Annotated[SessionInfo, Depends(current_user)],
    _csrf: Annotated[None, Depends(csrf_protect)],
) -> Iterator[Session]:
    """Session bound to the signed-in user: RLS restricts every query to them."""
    db = make_session(request.app.state.engine, user_id=user.user_id)
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def rate_limit(bucket: str, per_minute_setting: str):  # noqa: ANN201
    def _dep(request: Request) -> None:
        settings: Settings = request.app.state.settings
        limiter = request.app.state.rate_limiter
        key = f"{bucket}:{client_ip(request)}"
        if not limiter.hit(key, getattr(settings, per_minute_setting)):
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests",
                headers={"Retry-After": str(limiter.retry_after(key))},
            )

    return _dep


CurrentUser = Annotated[SessionInfo, Depends(current_user)]
UserDB = Annotated[Session, Depends(user_db)]
SystemDB = Annotated[Session, Depends(system_db)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
