"""Account endpoints: register, verify e-mail, login, logout, me."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from app.api.deps import (
    CSRF_COOKIE,
    SESSION_COOKIE,
    CurrentUser,
    SettingsDep,
    SystemDB,
    client_ip,
    csrf_protect,
    rate_limit,
)
from app.config import Settings
from app.security import csrf_token_for, password_problems
from app.services import auth as svc
from app.services.mailer import send_verification_email

router = APIRouter(prefix="/api/auth", tags=["auth"])

login_limit = rate_limit("login", "login_rate_limit_per_minute")


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)
    display_name: str = Field(default="", max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=256)


class VerifyIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class MeOut(BaseModel):
    id: str
    email: str
    display_name: str
    email_verified: bool


def _set_session_cookies(response: Response, settings: Settings, token: str) -> None:
    max_age = settings.session_ttl_hours * 3600
    # SameSite=Lax: sent on top-level navigations (needed for OAuth callbacks), never on
    # cross-site sub-requests. HttpOnly: unreachable from JavaScript.
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    # CSRF token must be readable by our own JS so it can be echoed in a header.
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token_for(token, settings.session_secret),
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def _clear_session_cookies(response: Response, settings: Settings) -> None:
    for name in (SESSION_COOKIE, CSRF_COOKIE):
        response.delete_cookie(name, path="/", secure=settings.cookie_secure, samesite="lax")


@router.post("/register", status_code=status.HTTP_201_CREATED, dependencies=[Depends(login_limit)])
def register(body: RegisterIn, db: SystemDB, settings: SettingsDep) -> dict:
    problems = password_problems(body.password)
    if problems:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Password " + "; ".join(problems))
    try:
        user, token = svc.register_user(db, body.email, body.password, body.display_name)
    except svc.AuthError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail=exc.message) from exc
    db.commit()
    link = f"{settings.frontend_origin.rstrip('/')}/verify-email?token={token}"
    send_verification_email(settings, user.email, link)
    return {"id": str(user.id), "verification_required": settings.email_verification_required}


@router.post("/verify-email", dependencies=[Depends(login_limit)])
def verify_email(body: VerifyIn, db: SystemDB) -> dict:
    try:
        svc.verify_email(db, body.token)
    except svc.AuthError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=exc.message) from exc
    return {"verified": True}


@router.post("/login", dependencies=[Depends(login_limit)])
def login(body: LoginIn, request: Request, response: Response, db: SystemDB, settings: SettingsDep) -> MeOut:
    ip = client_ip(request)
    try:
        user = svc.authenticate(
            db, body.email, body.password, require_verified=settings.email_verification_required, ip=ip
        )
    except svc.AuthError as exc:
        db.commit()  # persist failed-attempt counters / lockout before reporting the error
        code = status.HTTP_403_FORBIDDEN if exc.code == "email_not_verified" else status.HTTP_401_UNAUTHORIZED
        if exc.code == "locked":
            code = status.HTTP_429_TOO_MANY_REQUESTS
        raise HTTPException(code, detail=exc.message) from exc

    # Session fixation defence: always mint a new session; drop any presented one.
    old = request.cookies.get(SESSION_COOKIE)
    if old:
        svc.revoke_session(db, old)
    token = svc.create_session(
        db,
        user,
        timedelta(hours=settings.session_ttl_hours),
        user_agent=request.headers.get("user-agent", ""),
        ip=ip,
    )
    _set_session_cookies(response, settings, token)
    return MeOut(
        id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        email_verified=user.email_verified_at is not None,
    )


@router.post("/logout", dependencies=[Depends(csrf_protect)])
def logout(request: Request, response: Response, db: SystemDB, settings: SettingsDep) -> dict:
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        info = svc.resolve_session(db, token)
        svc.revoke_session(db, token)
        if info:
            svc.audit(db, "logout", info.user_id, client_ip(request))
    _clear_session_cookies(response, settings)
    return {"signed_out": True}


@router.get("/me")
def me(user: CurrentUser) -> MeOut:
    return MeOut(
        id=str(user.user_id),
        email=user.email,
        display_name=user.display_name,
        email_verified=user.email_verified,
    )
