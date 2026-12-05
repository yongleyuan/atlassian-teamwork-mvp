"""Logging configuration with secret redaction (spec §10.7).

Every log record passes through :class:`RedactingFilter`, which masks OAuth
tokens, authorization codes, client secrets, bearer headers and cookies,
so a stray ``logger.info(response.text)`` cannot leak credentials.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime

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


class ContextFilter(logging.Filter):
    """Attach request_id / trace_id (from contextvars) to every record."""

    def filter(self, record: logging.LogRecord) -> bool:
        from app.telemetry.tracing import current_request_id, current_trace_id

        record.request_id = current_request_id() or "-"
        record.trace_id = current_trace_id() or "-"
        return True


class JsonFormatter(logging.Formatter):
    """One JSON object per line; structured ``telemetry`` extras are merged in."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": redact(record.getMessage()),
            "request_id": getattr(record, "request_id", "-"),
            "trace_id": getattr(record, "trace_id", "-"),
        }
        extra = getattr(record, "telemetry", None)
        if isinstance(extra, dict):
            entry.update(extra)
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return redact(json.dumps(entry, default=str, ensure_ascii=False))


def configure_logging(level: str = "INFO", fmt: str = "text") -> None:
    handler = logging.StreamHandler()
    if fmt == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s %(levelname)s %(name)s [req=%(request_id)s trace=%(trace_id)s]: %(message)s"
            )
        )
    handler.addFilter(ContextFilter())
    handler.addFilter(RedactingFilter())
    handler._teamwork_handler = True  # type: ignore[attr-defined]
    root = logging.getLogger()
    # Replace only our own handler (idempotent across create_app() calls); keep others such as test capture.
    root.handlers = [h for h in root.handlers if not getattr(h, "_teamwork_handler", False)] + [handler]
    root.setLevel(level.upper())
    # httpx logs full URLs at INFO; keep it quiet so query strings never reach logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
