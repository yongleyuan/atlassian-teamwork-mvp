"""Lightweight tracing for step-level observability.

Vocabulary follows OpenTelemetry (trace id = 32 hex chars, span id = 16 hex
chars, parent/child spans, status, attributes) so traces can later be
exported to an OTel backend without changing call sites.

Usage::

    with start_trace("chat", name="POST /api/chat", user_id=uid) as trace:
        with span("retrieval.keyword", k=10) as sp:
            hits = keyword_search(...)
            sp.set(hits=len(hits))
    trace.trace_id  # returned to the client so the run can be reviewed

* Every finished span is logged as one structured line and observed in the
  ``span_duration_seconds`` Prometheus histogram.
* When the root trace finishes it is handed to a :class:`TraceSink`
  (the database sink stores it per user, under RLS, for later review).
* ``span()`` outside any trace is a cheap no-op recorder, so library code can
  be instrumented unconditionally.

Privacy (spec §10.7): attributes are sanitised — keys that look like secrets
are dropped, strings are truncated, and callers must pass ids/counts/scores,
never document bodies or tokens.
"""

from __future__ import annotations

import contextvars
import logging
import secrets
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Protocol

from app.telemetry import metrics

log = logging.getLogger("app.telemetry")

MAX_STRING = 500
MAX_LIST = 50
MAX_ATTRS = 40
_SECRET_KEY_HINTS = ("token", "secret", "password", "authorization", "cookie", "api_key", "code_verifier")
_ALLOWED_KEYS_WITH_HINT = {"prompt_tokens", "completion_tokens", "total_tokens", "token_version", "tokens"}


def _sanitize_value(value: Any) -> Any:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, str):
        return value if len(value) <= MAX_STRING else value[:MAX_STRING] + "…"
    if isinstance(value, uuid.UUID | datetime):
        return str(value)
    if isinstance(value, list | tuple | set):
        items = list(value)
        out = [_sanitize_value(v) for v in items[:MAX_LIST]]
        if len(items) > MAX_LIST:
            out.append(f"…(+{len(items) - MAX_LIST} more)")
        return out
    if isinstance(value, dict):
        return sanitize_attributes(value)
    return _sanitize_value(str(value))


def sanitize_attributes(attrs: dict[str, Any]) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for key, value in list(attrs.items())[:MAX_ATTRS]:
        lowered = str(key).lower()
        if lowered not in _ALLOWED_KEYS_WITH_HINT and any(h in lowered for h in _SECRET_KEY_HINTS):
            clean[str(key)] = "[REDACTED]"
            continue
        clean[str(key)] = _sanitize_value(value)
    return clean


@dataclass
class SpanRecord:
    name: str
    trace_id: str
    span_id: str
    parent_span_id: str | None
    started_at: datetime
    attributes: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    duration_ms: float | None = None
    status: str = "ok"
    error: str = ""
    _t0: float = field(default_factory=time.perf_counter, repr=False)

    def set(self, **attrs: Any) -> SpanRecord:
        self.attributes.update(sanitize_attributes(attrs))
        return self

    def event(self, name: str, **attrs: Any) -> None:
        offset = round((time.perf_counter() - self._t0) * 1000, 3)
        self.events.append({"name": name, "offset_ms": offset, **sanitize_attributes(attrs)})

    def fail(self, error: str) -> None:
        self.status = "error"
        self.error = error[:MAX_STRING]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "started_at": self.started_at.isoformat(),
            "duration_ms": self.duration_ms,
            "status": self.status,
            "error": self.error,
            "attributes": self.attributes,
            "events": self.events,
        }


@dataclass
class Trace:
    trace_id: str
    kind: str
    name: str
    user_id: uuid.UUID | None
    root: SpanRecord
    spans: list[SpanRecord] = field(default_factory=list)

    @property
    def status(self) -> str:
        return self.root.status

    def set(self, **attrs: Any) -> Trace:
        self.root.set(**attrs)
        return self


class TraceSink(Protocol):
    def export(self, trace: Trace) -> None: ...


class NullSink:
    def export(self, trace: Trace) -> None:  # noqa: D401 - protocol impl
        return None


class MemorySink:
    """Keeps finished traces in memory (tests, debugging)."""

    def __init__(self) -> None:
        self.traces: list[Trace] = []

    def export(self, trace: Trace) -> None:
        self.traces.append(trace)


_current_trace: contextvars.ContextVar[Trace | None] = contextvars.ContextVar("current_trace", default=None)
_current_span: contextvars.ContextVar[SpanRecord | None] = contextvars.ContextVar(
    "current_span", default=None
)
_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
_sink: TraceSink = NullSink()


def set_sink(sink: TraceSink) -> TraceSink:
    """Install the global sink; returns the previous one (handy for tests)."""
    global _sink
    previous, _sink = _sink, sink
    return previous


def get_sink() -> TraceSink:
    return _sink


def current_trace_id() -> str | None:
    trace = _current_trace.get()
    return trace.trace_id if trace else None


def current_request_id() -> str | None:
    return _request_id.get()


def set_request_id(value: str | None) -> contextvars.Token:
    return _request_id.set(value)


def reset_request_id(token: contextvars.Token) -> None:
    _request_id.reset(token)


def _new_trace_id() -> str:
    return secrets.token_hex(16)


def _new_span_id() -> str:
    return secrets.token_hex(8)


def _finish(record: SpanRecord, kind: str) -> None:
    record.duration_ms = round((time.perf_counter() - record._t0) * 1000, 3)
    metrics.SPAN_DURATION.labels(name=record.name, status=record.status).observe(record.duration_ms / 1000)
    log.info(
        "span %s %s %.1fms",
        record.name,
        record.status,
        record.duration_ms,
        extra={
            "telemetry": {
                "type": "span",
                "kind": kind,
                "trace_id": record.trace_id,
                "span_id": record.span_id,
                "parent_span_id": record.parent_span_id,
                "name": record.name,
                "status": record.status,
                "duration_ms": record.duration_ms,
                "attributes": record.attributes,
                **({"error": record.error} if record.error else {}),
            }
        },
    )


@contextmanager
def start_trace(
    kind: str, *, name: str, user_id: uuid.UUID | None = None, sink: TraceSink | None = None, **attrs: Any
) -> Iterator[Trace]:
    """Open a root span. Nested ``start_trace`` calls degrade to child spans."""
    parent = _current_trace.get()
    if parent is not None:
        with span(name, **attrs) as sp:
            yield Trace(parent.trace_id, kind, name, user_id, sp, parent.spans)
        return

    trace_id = _new_trace_id()
    root = SpanRecord(name, trace_id, _new_span_id(), None, datetime.now(UTC), sanitize_attributes(attrs))
    trace = Trace(trace_id, kind, name, user_id, root)
    t_tok, s_tok = _current_trace.set(trace), _current_span.set(root)
    try:
        yield trace
    except BaseException as exc:
        root.fail(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        _current_span.reset(s_tok)
        _current_trace.reset(t_tok)
        _finish(root, kind)
        try:
            (sink or _sink).export(trace)
        except Exception:  # telemetry must never break the request
            log.exception("trace export failed for %s", trace_id)


@contextmanager
def span(name: str, **attrs: Any) -> Iterator[SpanRecord]:
    trace = _current_trace.get()
    parent = _current_span.get()
    record = SpanRecord(
        name=name,
        trace_id=trace.trace_id if trace else "",
        span_id=_new_span_id(),
        parent_span_id=parent.span_id if parent else None,
        started_at=datetime.now(UTC),
        attributes=sanitize_attributes(attrs),
    )
    token = _current_span.set(record)
    try:
        yield record
    except BaseException as exc:
        record.fail(f"{type(exc).__name__}: {exc}")
        raise
    finally:
        _current_span.reset(token)
        _finish(record, trace.kind if trace else "untraced")
        if trace is not None:
            trace.spans.append(record)
