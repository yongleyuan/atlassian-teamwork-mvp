"""Persist finished traces so intermediate steps can be reviewed later.

Traces are user data: rows carry ``user_id`` and live under Row-Level
Security, so a user can only review their own runs. Traces without a user
(e.g. anonymous health checks) are not persisted.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, delete

from app.db import user_session
from app.models import TraceRow, TraceSpanRow
from app.telemetry.tracing import Trace

log = logging.getLogger(__name__)


class DatabaseSink:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def export(self, trace: Trace) -> None:
        if trace.user_id is None:
            return
        root = trace.root
        with user_session(trace.user_id, self.engine) as db:
            db.add(
                TraceRow(
                    trace_id=trace.trace_id,
                    user_id=trace.user_id,
                    kind=trace.kind,
                    name=trace.name,
                    status=root.status,
                    error=root.error,
                    started_at=root.started_at,
                    duration_ms=root.duration_ms or 0.0,
                    attributes=root.attributes,
                    span_count=len(trace.spans) + 1,
                )
            )
            for record in [root, *trace.spans]:
                db.add(
                    TraceSpanRow(
                        trace_id=trace.trace_id,
                        user_id=trace.user_id,
                        span_id=record.span_id,
                        parent_span_id=record.parent_span_id,
                        name=record.name,
                        status=record.status,
                        error=record.error,
                        started_at=record.started_at,
                        duration_ms=record.duration_ms or 0.0,
                        attributes=record.attributes,
                        events=record.events,
                    )
                )


def prune_traces(engine: Engine, user_id, retention_days: int) -> int:  # noqa: ANN001
    """Delete one user's traces older than the retention window (spans cascade)."""
    cutoff = datetime.now(UTC) - timedelta(days=retention_days)
    with user_session(user_id, engine) as db:
        result = db.execute(delete(TraceRow).where(TraceRow.started_at < cutoff))
        return result.rowcount or 0
