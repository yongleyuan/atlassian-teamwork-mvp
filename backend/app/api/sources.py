"""Data sources, selected resources, sync jobs and local file import (spec §4.2, §5.5).

Every handler uses ``UserDB`` (RLS-scoped to the session user). Ids in paths
are looked up through that session, so another user's id is simply "not found".
"""

from __future__ import annotations

import hashlib
import uuid
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, SettingsDep, UserDB
from app.ingest.local_files import SUPPORTED_EXTENSIONS, extension
from app.models import DataSource, Entity, LocalFile, SelectedResource, SyncJob

router = APIRouter(prefix="/api", tags=["sources"])

MAX_FILES_PER_UPLOAD = 20


# --------------------------------------------------------------------------- views
def job_view(job: SyncJob) -> dict:
    return {
        "id": str(job.id),
        "data_source_id": str(job.data_source_id),
        "status": job.status,
        "trigger": job.trigger,
        "attempts": job.attempts,
        "stats": job.stats,
        "error": job.error,
        "trace_id": job.trace_id or None,
        "created_at": job.created_at.isoformat(),
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def source_view(db: Session, src: DataSource) -> dict:
    last_job = db.scalar(
        select(SyncJob).where(SyncJob.data_source_id == src.id).order_by(SyncJob.created_at.desc()).limit(1)
    )
    counts = dict(
        db.execute(
            select(Entity.entity_type, func.count())
            .where(Entity.source_id == src.id)
            .group_by(Entity.entity_type)
        ).all()
    )
    resources = db.scalars(
        select(SelectedResource)
        .where(SelectedResource.data_source_id == src.id)
        .order_by(SelectedResource.display_name)
    ).all()
    files = (
        db.execute(
            select(LocalFile.id, LocalFile.filename, LocalFile.size_bytes, LocalFile.uploaded_at)
            .where(LocalFile.data_source_id == src.id)
            .order_by(LocalFile.filename)
        ).all()
        if src.source_type == "local"
        else []
    )
    return {
        "id": str(src.id),
        "name": src.name,
        "source_type": src.source_type,
        "status": src.status,
        "is_synthetic": src.is_synthetic,
        "connection_id": str(src.connection_id) if src.connection_id else None,
        "config": {k: v for k, v in (src.config or {}).items() if k in ("site_url", "site_name", "cloud_id")},
        "last_synced_at": src.last_synced_at.isoformat() if src.last_synced_at else None,
        "entity_counts": counts,
        "selected_resources": [
            {
                "id": str(r.id),
                "resource_type": r.resource_type,
                "external_id": r.external_id,
                "display_name": r.display_name,
            }
            for r in resources
        ],
        "files": [
            {
                "id": str(f.id),
                "filename": f.filename,
                "size_bytes": f.size_bytes,
                "uploaded_at": f.uploaded_at.isoformat(),
            }
            for f in files
        ],
        "last_job": job_view(last_job) if last_job else None,
    }


def get_source(db: Session, source_id: uuid.UUID) -> DataSource:
    src = db.get(DataSource, source_id)
    if src is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Data source not found")
    return src


def enqueue_sync(
    db: Session, user_id: uuid.UUID, source: DataSource, trigger: str = "manual"
) -> tuple[SyncJob, bool]:
    """Queue a sync unless one is already queued/running for this source (idempotent)."""
    active = db.scalar(
        select(SyncJob).where(SyncJob.data_source_id == source.id, SyncJob.status.in_(("queued", "running")))
    )
    if active is not None:
        return active, False
    job = SyncJob(user_id=user_id, data_source_id=source.id, trigger=trigger)
    db.add(job)
    source.status = "queued"
    db.flush()
    db.refresh(job)
    return job, True


# --------------------------------------------------------------------------- sources
@router.get("/sources")
def list_sources(db: UserDB) -> dict:
    sources = db.scalars(select(DataSource).order_by(DataSource.created_at)).all()
    return {"sources": [source_view(db, s) for s in sources]}


@router.get("/sources/{source_id}")
def read_source(source_id: uuid.UUID, db: UserDB) -> dict:
    return source_view(db, get_source(db, source_id))


@router.delete("/sources/{source_id}")
def delete_source(source_id: uuid.UUID, db: UserDB) -> dict:
    src = get_source(db, source_id)
    if src.source_type != "local":
        raise HTTPException(
            status.HTTP_409_CONFLICT, detail="Disconnect the integration to remove this source"
        )
    db.delete(src)  # cascades files, entities, chunks, relationships, jobs
    return {"deleted": True}


@router.post("/sources/{source_id}/sync", status_code=status.HTTP_202_ACCEPTED)
def trigger_sync(source_id: uuid.UUID, db: UserDB, user: CurrentUser) -> dict:
    src = get_source(db, source_id)
    job, created = enqueue_sync(db, user.user_id, src)
    return {"job": job_view(job), "created": created}


@router.get("/sources/{source_id}/jobs")
def list_jobs(source_id: uuid.UUID, db: UserDB, limit: int = Query(default=20, ge=1, le=100)) -> dict:
    get_source(db, source_id)
    jobs = db.scalars(
        select(SyncJob)
        .where(SyncJob.data_source_id == source_id)
        .order_by(SyncJob.created_at.desc())
        .limit(limit)
    ).all()
    return {"jobs": [job_view(j) for j in jobs]}


@router.get("/jobs/{job_id}")
def read_job(job_id: uuid.UUID, db: UserDB) -> dict:
    job = db.get(SyncJob, job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job_view(job)


@router.delete("/sources/{source_id}/resources/{resource_id}")
def remove_resource(source_id: uuid.UUID, resource_id: uuid.UUID, db: UserDB) -> dict:
    """De-select a Jira project / Drive file. Its synced data is removed immediately and it
    is never fetched again (spec §10.8: no further reads after revocation)."""
    get_source(db, source_id)
    res = db.get(SelectedResource, resource_id)
    if res is None or res.data_source_id != source_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Resource not found")
    removed = db.execute(
        Entity.__table__.delete().where(Entity.source_id == source_id, Entity.resource_key == res.external_id)
    ).rowcount
    db.delete(res)
    return {"deleted": True, "entities_removed": removed or 0}


# --------------------------------------------------------------------------- local import
@router.post("/ingestion/import", status_code=status.HTTP_202_ACCEPTED)
async def import_files(
    db: UserDB,
    user: CurrentUser,
    settings: SettingsDep,
    files: Annotated[list[UploadFile], File(description="JSON, CSV or Markdown files")],
    source_name: Annotated[str, Form(max_length=200)] = "Local uploads",
    synthetic: Annotated[bool, Form()] = False,
    source_id: Annotated[uuid.UUID | None, Form()] = None,
) -> dict:
    """Upload files into a local source (created on first use) and queue an import job.
    Re-uploading a file with the same name replaces it."""
    if not files or len(files) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Upload 1–{MAX_FILES_PER_UPLOAD} files"
        )
    if source_id is not None:
        src = get_source(db, source_id)
        if src.source_type != "local":
            raise HTTPException(status.HTTP_409_CONFLICT, detail="Files can only be added to a local source")
    else:
        src = DataSource(
            user_id=user.user_id,
            source_type="local",
            name=source_name.strip() or "Local uploads",
            is_synthetic=synthetic,
        )
        db.add(src)
        db.flush()

    stored = []
    for upload in files:
        name = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1][:255]
        if extension(name) not in SUPPORTED_EXTENSIONS:
            raise HTTPException(
                status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=f"Unsupported file type: {name}"
            )
        data = await upload.read(settings.max_upload_bytes + 1)
        if len(data) > settings.max_upload_bytes:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=f"{name} is too large")
        existing = db.scalar(
            select(LocalFile).where(LocalFile.data_source_id == src.id, LocalFile.filename == name)
        )
        if existing is None:
            existing = LocalFile(
                user_id=user.user_id,
                data_source_id=src.id,
                filename=name,
                content=b"",
                sha256="",
                size_bytes=0,
            )
            db.add(existing)
        existing.content, existing.size_bytes = data, len(data)
        existing.sha256 = hashlib.sha256(data).hexdigest()
        stored.append(name)
    db.flush()
    job, _ = enqueue_sync(db, user.user_id, src, trigger="import")
    return {"source_id": str(src.id), "files": stored, "job": job_view(job)}


@router.delete("/sources/{source_id}/files/{file_id}")
def delete_file(source_id: uuid.UUID, file_id: uuid.UUID, db: UserDB, user: CurrentUser) -> dict:
    src = get_source(db, source_id)
    f = db.get(LocalFile, file_id)
    if f is None or f.data_source_id != source_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="File not found")
    db.delete(f)
    db.flush()
    job, _ = enqueue_sync(db, user.user_id, src, trigger="import")  # mirror-deletes its entities
    return {"deleted": True, "job": job_view(job)}
