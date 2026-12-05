"""Execute one sync job end-to-end (fetch → persist → index), fully traced.

The worker claims a job (see ``app.worker``) and calls :func:`run_job`.
Each job produces one trace (kind ``sync``) whose id is stored on the job
row immediately, so a reviewer can open the trace even while it runs.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx
from sqlalchemy import Engine, select, update

from app.config import Settings
from app.crypto import TokenCipher
from app.db import user_session
from app.ingest import local_files
from app.ingest.pipeline import entity_counts, persist
from app.ingest.types import FetchResult, ItemError
from app.integrations.providers import ProviderError, ReauthorizationRequired
from app.models import DataSource, LocalFile, SelectedResource, SyncJob
from app.telemetry import metrics
from app.telemetry.tracing import span, start_trace

log = logging.getLogger(__name__)

MAX_REPORTED_ERRORS = 50


@dataclass
class SyncContext:
    engine: Engine
    settings: Settings
    http: httpx.Client
    cipher: TokenCipher
    user_id: uuid.UUID
    job_id: uuid.UUID

    def heartbeat(self, **progress: object) -> None:
        """Mark the job alive (and optionally record progress) in its own short transaction."""
        with user_session(self.user_id, self.engine) as db:
            values: dict = {"heartbeat_at": datetime.now(UTC)}
            if progress:
                job = db.get(SyncJob, self.job_id)
                values["stats"] = {**(job.stats or {}), "progress": progress}
            db.execute(update(SyncJob).where(SyncJob.id == self.job_id).values(**values))


# A fetcher reads the source's selection and returns normalized records.
Fetcher = Callable[[SyncContext, DataSource, list[SelectedResource]], tuple[FetchResult, set[str] | None]]


def fetch_local(
    ctx: SyncContext, source: DataSource, _: list[SelectedResource]
) -> tuple[FetchResult, set[str]]:
    combined = FetchResult()
    with user_session(ctx.user_id, ctx.engine) as db:
        files = db.scalars(select(LocalFile).where(LocalFile.data_source_id == source.id)).all()
        payloads = [(f.filename, bytes(f.content)) for f in files]
    for filename, data in payloads:
        with span("sync.fetch.file", file_type=local_files.extension(filename), size_bytes=len(data)) as sp:
            try:
                part = local_files.parse_file(filename, data)
            except local_files.FileFormatError as exc:
                combined.errors.append(ItemError(filename, filename, str(exc)))
                sp.fail(str(exc))
                continue
            combined.records.extend(part.records)
            combined.errors.extend(part.errors)
            combined.stats.setdefault("people", []).extend(part.stats.get("people", []))
            combined.complete_resources.add(filename)
            sp.set(records=len(part.records), item_errors=len(part.errors))
    return combined, {name for name, _ in payloads}


FETCHERS: dict[str, Fetcher] = {"local": fetch_local}


def register_fetcher(source_type: str, fetcher: Fetcher) -> None:
    FETCHERS[source_type] = fetcher


def index_changed(ctx: SyncContext, db, entity_ids: list[uuid.UUID]) -> dict:  # noqa: ANN001
    """Chunk + embed changed entities, their neighbours and anything not yet indexed."""
    from app.ai.embeddings import get_embedder
    from app.index.indexer import entities_to_index, index_entities

    embedder = get_embedder(ctx.settings)
    targets = entities_to_index(db, entity_ids, embedder.model_id)
    return index_entities(db, ctx.user_id, targets, embedder, ctx.settings)


def _finish(ctx: SyncContext, status: str, stats: dict, error: str = "") -> None:
    with user_session(ctx.user_id, ctx.engine) as db:
        job = db.get(SyncJob, ctx.job_id)
        job.status, job.stats, job.error, job.finished_at = status, stats, error[:2000], datetime.now(UTC)
        source = db.get(DataSource, job.data_source_id)
        if source is not None:
            source.status = {"succeeded": "ready", "failed": "error"}.get(status, source.status)
            if status == "succeeded":
                source.last_synced_at = job.finished_at


def run_job(ctx: SyncContext) -> str:
    """Run a claimed job. Returns the final status. Never raises."""
    with user_session(ctx.user_id, ctx.engine) as db:
        job = db.get(SyncJob, ctx.job_id)
        source = db.get(DataSource, job.data_source_id) if job else None
        if job is None or source is None:
            return "cancelled"
        source.status = "syncing"
        source_type, source_id = source.source_type, source.id
        resources = db.scalars(
            select(SelectedResource).where(SelectedResource.data_source_id == source.id)
        ).all()
        db.expunge_all()

    stats: dict = {}
    status, error = "failed", ""
    with start_trace(
        "sync",
        name=f"sync.{source_type}",
        user_id=ctx.user_id,
        job_id=ctx.job_id,
        source_id=source_id,
        source_type=source_type,
    ) as trace:
        with user_session(ctx.user_id, ctx.engine) as db:
            db.execute(update(SyncJob).where(SyncJob.id == ctx.job_id).values(trace_id=trace.trace_id))
        try:
            fetcher = FETCHERS.get(source_type)
            if fetcher is None:
                raise ProviderError(f"no connector registered for source type '{source_type}'")

            with span("sync.fetch", resources=len(resources)) as sp:
                result, selected = fetcher(ctx, source, resources)
                sp.set(
                    records=len(result.records),
                    item_errors=len(result.errors),
                    complete_resources=len(result.complete_resources),
                )
            ctx.heartbeat(stage="persist", records=len(result.records))

            with user_session(ctx.user_id, ctx.engine) as db, span("sync.persist") as sp:
                src = db.get(DataSource, source_id)
                persisted = persist(db, ctx.user_id, src, ctx.job_id, result, selected)
                with span("sync.index", entities=len(persisted.changed_entity_ids)) as isp:
                    index_stats = index_changed(ctx, db, persisted.changed_entity_ids)
                    isp.set(**index_stats)
                counts = entity_counts(db, source_id)
                sp.set(**persisted.as_dict())

            stats = {
                **persisted.as_dict(),
                **index_stats,
                "records": len(result.records),
                "entity_counts": counts,
                "failed": len(result.errors),
                "item_errors": [e.as_dict() for e in result.errors[:MAX_REPORTED_ERRORS]],
                "partial": bool(result.errors),
                **{k: v for k, v in result.stats.items() if k != "people"},
            }
            for outcome in ("created", "updated", "unchanged", "deleted", "failed"):
                metrics.SYNC_ITEMS.labels(source_type, outcome).inc(stats.get(outcome, 0))
            status = "succeeded"
            trace.set(outcome="succeeded", partial=stats["partial"])
        except ReauthorizationRequired as exc:
            error = f"Re-authorisation required: {exc}"
            trace.root.fail(error)
        except ProviderError as exc:
            error = str(exc)
            trace.root.fail(error)
        except Exception as exc:  # unexpected bug: record type + message, keep the worker alive
            log.exception("sync job %s crashed", ctx.job_id)
            error = f"Internal error: {type(exc).__name__}: {exc}"
            trace.root.fail(error)
        stats["trace_id"] = trace.trace_id

    _finish(ctx, status, stats, error)
    metrics.SYNC_JOBS.labels(source_type, status).inc()
    return status
