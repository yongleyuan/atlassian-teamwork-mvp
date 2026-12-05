"""Unit tests for tracing, sanitisation, structured logs, request ids and /metrics."""

from __future__ import annotations

import json
import logging
import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.logging_setup import ContextFilter, JsonFormatter
from app.main import create_app
from app.telemetry import metrics
from app.telemetry.tracing import (
    MemorySink,
    current_trace_id,
    sanitize_attributes,
    set_sink,
    span,
    start_trace,
)


@pytest.fixture
def sink():
    memory = MemorySink()
    previous = set_sink(memory)
    yield memory
    set_sink(previous)


# --------------------------------------------------------------------------- spans
def test_nested_spans_form_a_tree(sink):
    uid = uuid.uuid4()
    with start_trace("chat", name="chat.answer", user_id=uid, question_chars=42) as trace:
        with span("retrieval") as outer:
            with span("retrieval.keyword", k=10) as inner:
                inner.set(hits=3)
        with span("llm.generate"):
            pass
    assert len(sink.traces) == 1
    t = sink.traces[0]
    assert t.trace_id == trace.trace_id and len(t.trace_id) == 32
    names = {s.name: s for s in t.spans}
    assert set(names) == {"retrieval", "retrieval.keyword", "llm.generate"}
    assert names["retrieval"].parent_span_id == t.root.span_id
    assert names["retrieval.keyword"].parent_span_id == outer.span_id
    assert names["retrieval.keyword"].attributes == {"k": 10, "hits": 3}
    assert all(s.duration_ms is not None and s.duration_ms >= 0 for s in t.spans)
    assert t.root.attributes == {"question_chars": 42}
    assert t.user_id == uid


def test_error_marks_span_and_trace_and_reraises(sink):
    with pytest.raises(ValueError), start_trace("sync", name="sync.run"), span("fetch"):
        raise ValueError("boom")
    t = sink.traces[0]
    assert t.status == "error" and "ValueError: boom" in t.root.error
    assert t.spans[0].status == "error"


def test_span_events_have_offsets(sink):
    with start_trace("sync", name="sync.run"), span("fetch") as sp:
        sp.event("page", n=1)
        sp.event("page", n=2)
    events = sink.traces[0].spans[0].events
    assert [e["n"] for e in events] == [1, 2]
    assert all(e["offset_ms"] >= 0 for e in events)


def test_span_outside_trace_is_harmless(sink):
    with span("standalone") as sp:
        sp.set(x=1)
    assert sink.traces == [] and sp.trace_id == ""


def test_nested_start_trace_becomes_child_span(sink):
    with start_trace("sync", name="outer"), start_trace("oauth", name="inner"):
        pass
    assert len(sink.traces) == 1
    assert [s.name for s in sink.traces[0].spans] == ["inner"]


def test_current_trace_id_scoped(sink):
    assert current_trace_id() is None
    with start_trace("x", name="x") as t:
        assert current_trace_id() == t.trace_id
    assert current_trace_id() is None


def test_sink_failure_never_breaks_caller():
    class Boom:
        def export(self, trace):  # noqa: ANN001
            raise RuntimeError("db down")

    previous = set_sink(Boom())
    try:
        with start_trace("x", name="x"):
            pass  # must not raise
    finally:
        set_sink(previous)


def test_span_feeds_prometheus_histogram(sink):
    def count() -> float:
        return (
            metrics.REGISTRY.get_sample_value(
                "span_duration_seconds_count", {"name": "unit.metric.probe", "status": "ok"}
            )
            or 0.0
        )

    before = count()
    with span("unit.metric.probe"):
        pass
    assert count() == before + 1


# --------------------------------------------------------------------------- sanitisation
def test_secret_like_attributes_are_redacted():
    out = sanitize_attributes(
        {
            "access_token": "ya29.x",
            "client_secret": "s",
            "password": "p",
            "authorization_code": "c",
            "prompt_tokens": 120,  # explicitly allowed metric
            "hits": 3,
        }
    )
    assert out["access_token"] == out["client_secret"] == out["password"] == "[REDACTED]"
    assert out["authorization_code"] == "[REDACTED]"
    assert out["prompt_tokens"] == 120 and out["hits"] == 3


def test_long_values_truncated_and_lists_capped():
    out = sanitize_attributes({"q": "x" * 2000, "ids": list(range(200)), "u": uuid.UUID(int=1)})
    assert len(out["q"]) <= 501
    assert len(out["ids"]) == 51 and "more" in out["ids"][-1]
    assert out["u"] == "00000000-0000-0000-0000-000000000001"


def test_nested_dict_sanitised():
    out = sanitize_attributes({"scores": {"refresh_token": "x", "rrf": 0.03}})
    assert out["scores"] == {"refresh_token": "[REDACTED]", "rrf": 0.03}


# --------------------------------------------------------------------------- logs
def test_json_formatter_includes_ids_and_redacts(sink):
    formatter, ctx = JsonFormatter(), ContextFilter()
    with start_trace("x", name="x") as t:
        record = logging.LogRecord(
            "t", logging.INFO, __file__, 1, "got %s", ('{"access_token": "abc"}',), None
        )
        record.telemetry = {"type": "span", "name": "demo"}
        ctx.filter(record)
        line = json.loads(formatter.format(record))
    assert line["trace_id"] == t.trace_id
    assert line["type"] == "span" and line["name"] == "demo"
    assert "abc" not in json.dumps(line)


# --------------------------------------------------------------------------- HTTP
def _client(**overrides) -> TestClient:  # noqa: ANN003
    params = {"_env_file": None, "app_env": "test", "telemetry_persist": False, **overrides}
    return TestClient(create_app(Settings(**params)))


def test_request_id_generated_and_echoed():
    r = _client().get("/health/live")
    assert len(r.headers["X-Request-ID"]) == 32


def test_valid_inbound_request_id_propagated_invalid_replaced():
    c = _client()
    assert c.get("/health/live", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"
    bad = c.get("/health/live", headers={"X-Request-ID": "x" * 100 + "<script>"}).headers["X-Request-ID"]
    assert "<" not in bad and len(bad) == 32


def test_access_log_omits_query_string(caplog):
    c = _client()
    with caplog.at_level(logging.INFO, logger="app.access"):
        c.get("/api/auth/me?code=SECRETCODE&state=xyz")
    assert "/api/auth/me" in caplog.text
    assert "SECRETCODE" not in caplog.text and "state=xyz" not in caplog.text


def test_metrics_endpoint_exposes_http_series():
    c = _client()
    c.get("/health/live")
    body = c.get("/metrics").text
    assert "http_requests_total" in body and 'route="/health/live"' in body


def test_metrics_token_enforced():
    c = _client(metrics_token="m-token")
    assert c.get("/metrics").status_code == 401
    assert c.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert c.get("/metrics", headers={"Authorization": "Bearer m-token"}).status_code == 200


def test_metrics_disabled_in_production_without_token():
    c = _client(
        app_env="production",
        session_secret="x" * 48,
        token_encryption_key="0IkWY0yDQ6tN6rkwQ1C1n1Pt7Hk4Sg0Ihj8UuAvP9Rk=",
        cookie_secure=True,
        app_base_url="https://a.example.com",
        atlassian_redirect_uri="https://a.example.com/cb",
        google_redirect_uri="https://a.example.com/cb",
    )
    assert c.get("/metrics").status_code == 404
