"""Observability endpoints.

* ``GET /metrics`` — Prometheus exposition. If ``METRICS_TOKEN`` is set a
  matching bearer token is required; in production without a token the
  endpoint is disabled (404) so metrics are never public by accident.
* ``GET /api/telemetry/traces`` — the signed-in user's recent traces.
* ``GET /api/telemetry/traces/{trace_id}`` — one trace with all its spans,
  ordered for a waterfall view. RLS guarantees users only see their own runs.
"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import select

from app.api.deps import UserDB
from app.models import TraceRow, TraceSpanRow
from app.telemetry.metrics import REGISTRY

router = APIRouter(tags=["telemetry"])


@router.get("/metrics", include_in_schema=False)
def prometheus_metrics(request: Request) -> Response:
    settings = request.app.state.settings
    if settings.metrics_token:
        presented = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
        if not hmac.compare_digest(presented, settings.metrics_token):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Metrics token required")
    elif settings.is_production:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


def _trace_summary(row: TraceRow) -> dict:
    return {
        "trace_id": row.trace_id,
        "kind": row.kind,
        "name": row.name,
        "status": row.status,
        "error": row.error,
        "started_at": row.started_at.isoformat(),
        "duration_ms": row.duration_ms,
        "span_count": row.span_count,
        "attributes": row.attributes,
    }


@router.get("/api/telemetry/traces")
def list_traces(
    db: UserDB,
    kind: str | None = Query(default=None, max_length=30),
    status_filter: str | None = Query(default=None, alias="status", pattern="^(ok|error)$"),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    stmt = select(TraceRow).order_by(TraceRow.started_at.desc()).limit(limit)
    if kind:
        stmt = stmt.where(TraceRow.kind == kind)
    if status_filter:
        stmt = stmt.where(TraceRow.status == status_filter)
    return {"traces": [_trace_summary(r) for r in db.scalars(stmt)]}


@router.get("/api/telemetry/traces/{trace_id}")
def get_trace(trace_id: str, db: UserDB) -> dict:
    if not trace_id.isalnum() or len(trace_id) != 32:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Trace not found")
    row = db.get(TraceRow, trace_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Trace not found")
    spans = db.scalars(
        select(TraceSpanRow).where(TraceSpanRow.trace_id == trace_id).order_by(TraceSpanRow.started_at)
    ).all()
    return {
        **_trace_summary(row),
        "spans": [
            {
                "span_id": s.span_id,
                "parent_span_id": s.parent_span_id,
                "name": s.name,
                "status": s.status,
                "error": s.error,
                "started_at": s.started_at.isoformat(),
                "offset_ms": round((s.started_at - row.started_at).total_seconds() * 1000, 3),
                "duration_ms": s.duration_ms,
                "attributes": s.attributes,
                "events": s.events,
            }
            for s in spans
        ],
    }
