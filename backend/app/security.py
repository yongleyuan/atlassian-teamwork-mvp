"""Low-level security primitives: password hashing, random tokens, CSRF.

* Passwords: argon2id (``argon2-cffi`` defaults, OWASP-recommended).
* Opaque tokens (session cookie, OAuth ``state``, e-mail verification): 32
  random bytes, URL-safe. Only their SHA-256 is stored, so a database leak
  does not yield usable session cookies.
* CSRF: synchronizer token derived as HMAC(SESSION_SECRET, session token).
  It is exposed to JavaScript via a non-HttpOnly cookie and must be echoed
  in the ``X-CSRF-Token`` header on state-changing requests.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()
# Pre-computed hash used to equalise timing when the e-mail does not exist.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-real-password")

MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 256


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant-ish time verification; ``None`` hash still burns one argon2 run."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def password_problems(password: str) -> list[str]:
    problems = []
    if len(password) < MIN_PASSWORD_LENGTH:
        problems.append(f"must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        problems.append(f"must be at most {MAX_PASSWORD_LENGTH} characters")
    if password.strip() != password or not password.strip():
        problems.append("must not start or end with whitespace")
    return problems


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def csrf_token_for(session_token: str, secret: str) -> str:
    return hmac.new(secret.encode(), f"csrf:{session_token}".encode(), hashlib.sha256).hexdigest()


def csrf_valid(session_token: str, presented: str | None, secret: str) -> bool:
    if not presented:
        return False
    return hmac.compare_digest(csrf_token_for(session_token, secret), presented)
