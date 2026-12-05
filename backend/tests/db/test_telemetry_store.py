"""Persisted traces: storage, per-user isolation, review API, retention."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select, update

from app.db import user_session
from app.models import TraceRow, TraceSpanRow
from app.telemetry.store import DatabaseSink, prune_traces
from app.telemetry.tracing import span, start_trace
from tests.db.conftest import signup_and_login


def _record(app_engine, user_id, name="chat.answer") -> str:
    with start_trace("chat", name=name, user_id=user_id, sink=DatabaseSink(app_engine)) as t:
        with span("retrieval.keyword", k=10) as sp:
            sp.set(hits=4)
        with span("llm.generate", provider="extractive"):
            pass
    return t.trace_id


def test_trace_and_spans_persisted(app_engine, make_user):
    uid = make_user()
    trace_id = _record(app_engine, uid)
    with user_session(uid, app_engine) as db:
        row = db.get(TraceRow, trace_id)
        assert row.kind == "chat" and row.status == "ok" and row.span_count == 3
        spans = db.scalars(select(TraceSpanRow).where(TraceSpanRow.trace_id == trace_id)).all()
        by_name = {s.name: s for s in spans}
        assert by_name["retrieval.keyword"].attributes == {"k": 10, "hits": 4}
        assert by_name["retrieval.keyword"].parent_span_id == by_name["chat.answer"].span_id


def test_traces_isolated_per_user(app_engine, make_user):
    alice, bob = make_user(), make_user()
    _record(app_engine, alice)
    with user_session(bob, app_engine) as db:
        assert db.scalar(select(func.count()).select_from(TraceRow)) == 0
        assert db.scalar(select(func.count()).select_from(TraceSpanRow)) == 0


def test_anonymous_trace_not_persisted(app_engine, make_user):
    uid = make_user()
    _record(app_engine, None)
    with user_session(uid, app_engine) as db:
        assert db.scalar(select(func.count()).select_from(TraceRow)) == 0


def test_review_api_lists_and_returns_waterfall(client, app_engine):
    me = signup_and_login(client, "trace@example.com")
    import uuid

    trace_id = _record(app_engine, uuid.UUID(me["id"]))
    listing = client.get("/api/telemetry/traces").json()["traces"]
    assert [t["trace_id"] for t in listing] == [trace_id]

    detail = client.get(f"/api/telemetry/traces/{trace_id}").json()
    assert detail["span_count"] == 3
    names = [s["name"] for s in detail["spans"]]
    assert names[0] == "chat.answer" and set(names) == {"chat.answer", "retrieval.keyword", "llm.generate"}
    assert all(s["offset_ms"] >= 0 for s in detail["spans"])

    assert client.get("/api/telemetry/traces?kind=sync").json()["traces"] == []
    assert len(client.get("/api/telemetry/traces?status=ok").json()["traces"]) == 1


def test_review_api_hides_other_users_traces(client_factory, app_engine, make_user):
    other = make_user()
    foreign = _record(app_engine, other)
    client = client_factory()
    signup_and_login(client, "nosy@example.com")
    assert client.get(f"/api/telemetry/traces/{foreign}").status_code == 404
    assert client.get("/api/telemetry/traces").json()["traces"] == []


def test_review_api_requires_login(client):
    assert client.get("/api/telemetry/traces").status_code == 401


def test_prune_removes_old_traces_and_spans(app_engine, make_user):
    uid = make_user()
    old, fresh = _record(app_engine, uid, "old"), _record(app_engine, uid, "fresh")
    with user_session(uid, app_engine) as db:
        db.execute(
            update(TraceRow)
            .where(TraceRow.trace_id == old)
            .values(started_at=datetime.now(UTC) - timedelta(days=30))
        )
    assert prune_traces(app_engine, uid, retention_days=14) == 1
    with user_session(uid, app_engine) as db:
        assert db.get(TraceRow, old) is None and db.get(TraceRow, fresh) is not None
        assert db.scalar(select(func.count()).where(TraceSpanRow.trace_id == old)) == 0
