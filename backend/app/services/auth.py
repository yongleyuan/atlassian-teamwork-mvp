"""Account, session and e-mail verification logic (spec §10.3).

All functions take an explicit SQLAlchemy session on the *auth* tables,
which are not under RLS (the user is not known yet at login time).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import AuditEvent, EmailVerificationToken, User, UserSession
from app.security import hash_password, hash_token, needs_rehash, new_token, verify_password

log = logging.getLogger(__name__)

MAX_FAILED_LOGINS = 5
LOCKOUT = timedelta(minutes=15)
VERIFICATION_TTL = timedelta(hours=24)
LAST_SEEN_RESOLUTION = timedelta(minutes=5)


class AuthError(Exception):
    """Raised with a user-safe ``code``; message never reveals which part failed."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SessionInfo:
    user_id: uuid.UUID
    session_id: uuid.UUID
    email: str
    display_name: str
    email_verified: bool


def now() -> datetime:
    return datetime.now(UTC)


def audit(db: Session, event: str, user_id: uuid.UUID | None = None, ip: str = "", **details) -> None:  # noqa: ANN003
    db.add(AuditEvent(user_id=user_id, event_type=event, ip_address=ip, details=details))


def normalize_email(email: str) -> str:
    return email.strip().lower()


# --------------------------------------------------------------------------- registration
def register_user(db: Session, email: str, password: str, display_name: str = "") -> tuple[User, str]:
    """Create a user. Returns (user, verification_token)."""
    email = normalize_email(email)
    if db.scalar(select(User.id).where(func.lower(User.email) == email)):
        raise AuthError("email_taken", "An account with this e-mail already exists.")
    user = User(email=email, display_name=display_name.strip()[:200], password_hash=hash_password(password))
    db.add(user)
    db.flush()
    token = issue_verification_token(db, user.id)
    audit(db, "user.registered", user.id)
    return user, token


def issue_verification_token(db: Session, user_id: uuid.UUID) -> str:
    token = new_token()
    db.add(
        EmailVerificationToken(
            user_id=user_id, token_hash=hash_token(token), expires_at=now() + VERIFICATION_TTL
        )
    )
    return token


def verify_email(db: Session, token: str) -> uuid.UUID:
    row = db.scalar(
        select(EmailVerificationToken)
        .where(EmailVerificationToken.token_hash == hash_token(token))
        .with_for_update()
    )
    if row is None or row.used_at is not None or row.expires_at < now():
        raise AuthError("invalid_token", "This verification link is invalid or has expired.")
    row.used_at = now()
    user = db.get(User, row.user_id)
    if user.email_verified_at is None:
        user.email_verified_at = now()
    audit(db, "user.email_verified", user.id)
    return user.id


# --------------------------------------------------------------------------- login / logout
def authenticate(db: Session, email: str, password: str, *, require_verified: bool, ip: str = "") -> User:
    email = normalize_email(email)
    user = db.scalar(select(User).where(func.lower(User.email) == email).with_for_update())
    generic = AuthError("invalid_credentials", "Invalid e-mail or password.")

    if user is not None and user.locked_until is not None and user.locked_until > now():
        verify_password(None, password)  # keep timing uniform
        audit(db, "login.locked", user.id, ip)
        raise AuthError("locked", "Too many failed attempts. Try again later.")

    if not verify_password(user.password_hash if user else None, password):
        if user is not None:
            user.failed_login_count += 1
            if user.failed_login_count >= MAX_FAILED_LOGINS:
                user.locked_until = now() + LOCKOUT
                user.failed_login_count = 0
            audit(db, "login.failed", user.id, ip)
        raise generic

    if require_verified and user.email_verified_at is None:
        raise AuthError("email_not_verified", "Please verify your e-mail address first.")

    user.failed_login_count = 0
    user.locked_until = None
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    audit(db, "login.succeeded", user.id, ip)
    return user


def create_session(db: Session, user: User, ttl: timedelta, user_agent: str = "", ip: str = "") -> str:
    """Create a server-side session and return the raw cookie token (only time it exists)."""
    token = new_token()
    db.add(
        UserSession(
            user_id=user.id,
            token_hash=hash_token(token),
            expires_at=now() + ttl,
            user_agent=user_agent[:400],
            ip_address=ip[:64],
        )
    )
    db.flush()
    return token


def resolve_session(db: Session, token: str | None) -> SessionInfo | None:
    if not token:
        return None
    row = db.execute(
        select(UserSession, User)
        .join(User, User.id == UserSession.user_id)
        .where(UserSession.token_hash == hash_token(token))
    ).first()
    if row is None:
        return None
    sess, user = row
    current = now()
    if sess.revoked_at is not None or sess.expires_at <= current:
        return None
    if current - sess.last_seen_at > LAST_SEEN_RESOLUTION:
        sess.last_seen_at = current
    return SessionInfo(
        user_id=user.id,
        session_id=sess.id,
        email=user.email,
        display_name=user.display_name,
        email_verified=user.email_verified_at is not None,
    )


def revoke_session(db: Session, token: str) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.token_hash == hash_token(token), UserSession.revoked_at.is_(None))
        .values(revoked_at=now())
    )


def revoke_all_sessions(db: Session, user_id: uuid.UUID) -> None:
    db.execute(
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=now())
    )
