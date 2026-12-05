"""Unit tests for password hashing, tokens, CSRF and the rate limiter."""

import pytest

from app.ratelimit import RateLimiter
from app.security import (
    csrf_token_for,
    csrf_valid,
    hash_password,
    hash_token,
    new_token,
    password_problems,
    verify_password,
)


def test_password_hash_roundtrip_and_salting():
    h1, h2 = hash_password("correct horse battery"), hash_password("correct horse battery")
    assert h1 != h2  # random salt
    assert h1.startswith("$argon2id$")
    assert verify_password(h1, "correct horse battery")
    assert not verify_password(h1, "wrong password!")


def test_verify_with_missing_hash_is_false():
    assert verify_password(None, "anything at all") is False


def test_verify_with_garbage_hash_is_false():
    assert verify_password("not-a-hash", "anything at all") is False


@pytest.mark.parametrize(
    "pw, ok",
    [("short", False), ("long enough pw", True), (" leading-space-pw", False), ("x" * 257, False)],
)
def test_password_policy(pw, ok):
    assert (password_problems(pw) == []) is ok


def test_tokens_are_random_and_hash_is_stable():
    a, b = new_token(), new_token()
    assert a != b and len(a) >= 40
    assert hash_token(a) == hash_token(a)
    assert len(hash_token(a)) == 64 and a not in hash_token(a)


def test_csrf_bound_to_session_and_secret():
    tok = csrf_token_for("session-1", "secret")
    assert csrf_valid("session-1", tok, "secret")
    assert not csrf_valid("session-2", tok, "secret")
    assert not csrf_valid("session-1", tok, "other-secret")
    assert not csrf_valid("session-1", None, "secret")
    assert not csrf_valid("session-1", "", "secret")


def test_rate_limiter_window():
    t = [0.0]
    rl = RateLimiter(clock=lambda: t[0])
    assert all(rl.hit("k", 3) for _ in range(3))
    assert rl.hit("k", 3) is False
    assert rl.retry_after("k") >= 1
    assert rl.hit("other", 3) is True  # independent keys
    t[0] = 61.0
    assert rl.hit("k", 3) is True  # window slid


def test_rate_limiter_reset():
    rl = RateLimiter()
    rl.hit("k", 1)
    assert not rl.hit("k", 1)
    rl.reset()
    assert rl.hit("k", 1)
