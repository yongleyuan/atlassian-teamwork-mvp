"""Logging configuration with secret redaction (spec §10.7).

Every log record passes through :class:`RedactingFilter`, which masks OAuth
tokens, authorization codes, client secrets, bearer headers and cookies,
so a stray ``logger.info(response.text)`` cannot leak credentials.
"""

from __future__ import annotations

import logging
import re

REDACTED = "[REDACTED]"

_KEYS = (
    r"access_token|refresh_token|id_token|client_secret|code|code_verifier|"
    r"password|session|csrf_token|api_key|apikey|token_encryption_key|authorization"
)
_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    # JSON style: "access_token": "abc"
    (re.compile(rf'("(?:{_KEYS})"\s*:\s*")([^"]+)(")', re.IGNORECASE), rf"\1{REDACTED}\3"),
    # query/form style: access_token=abc&...
    (re.compile(rf"\b((?:{_KEYS})=)([^&\s\"']+)", re.IGNORECASE), rf"\1{REDACTED}"),
    # Authorization: Bearer xyz
    (re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE), rf"\1{REDACTED}"),
    # Python repr style: 'refresh_token': 'abc'
    (re.compile(rf"('(?:{_KEYS})'\s*:\s*')([^']+)(')", re.IGNORECASE), rf"\1{REDACTED}\3"),
]


def redact(text: str) -> str:
    """Return ``text`` with credential-looking values masked."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - malformed record; let logging handle it
            return True
        redacted = redact(message)
        if redacted != message:
            record.msg = redacted
            record.args = None
        return True


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    handler._teamwork_handler = True  # type: ignore[attr-defined]
    root = logging.getLogger()
    # Replace only our own handler (idempotent across create_app() calls); keep others such as test capture.
    root.handlers = [h for h in root.handlers if not getattr(h, "_teamwork_handler", False)] + [handler]
    root.setLevel(level.upper())
    # httpx logs full URLs at INFO; keep it quiet so query strings never reach logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
