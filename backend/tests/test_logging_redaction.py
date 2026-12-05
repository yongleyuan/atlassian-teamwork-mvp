"""Logs must never contain tokens, codes or secrets (spec §10.7, §10.8)."""

import logging

import pytest

from app.logging_setup import REDACTED, RedactingFilter, redact


@pytest.mark.parametrize(
    "raw, secret",
    [
        ('{"access_token": "ya29.SECRET", "expires_in": 3599}', "ya29.SECRET"),
        ('{"refresh_token":"1//REFRESH"}', "1//REFRESH"),
        ("POST /callback?code=AUTHCODE123&state=abc", "AUTHCODE123"),
        ("client_secret=GOCSPX-xyz&grant_type=refresh_token", "GOCSPX-xyz"),
        ("Authorization: Bearer eyJhbGciOi.payload.sig", "eyJhbGciOi.payload.sig"),
        ("{'refresh_token': 'abc-def'}", "abc-def"),
        ('{"password": "hunter2"}', "hunter2"),
    ],
)
def test_redact_masks_secret_values(raw, secret):
    out = redact(raw)
    assert secret not in out
    assert REDACTED in out


def test_redact_leaves_ordinary_text_alone():
    text = "Synced 12 issues from project APP in 1.2s"
    assert redact(text) == text


def test_filter_rewrites_log_records(caplog):
    logger = logging.getLogger("test.redaction")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="test.redaction"):
        logger.info("token response %s", '{"access_token": "LEAKME"}')
    assert "LEAKME" not in caplog.text
    assert REDACTED in caplog.text
