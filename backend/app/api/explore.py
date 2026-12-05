"""Read APIs for the UI: dashboard stats, entities, entity detail, graph, search (spec §5.5, §5.7)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select

from app.ai.embeddings import get_embedder
from app.api.deps import CurrentUser, SettingsDep, UserDB
from app.ingest.types import ENTITY_TYPES
from app.models import DataSource, DocumentChunk, Entity, Relationship, SyncJob
from app.search.graph import neighbourhood, node_view
from app.search.hybrid import SearchFilters, hybrid_search
from app.telemetry.tracing import start_trace

router = APIRouter(prefix="/api", tags=["explore"])


def _types(raw: str | None) -> list[str] | None:
    if not raw:
        return None
    types = [t.strip() for t in raw.split(",") if t.strip()]
    bad = [t for t in types if t not in ENTITY_TYPES]
    if bad:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"Unknown entity type(s): {bad}")
    return types


@router.get("/stats/overview")
def overview(db: UserDB) -> dict:
    by_type = dict(db.execute(select(Entity.entity_type, func.count()).group_by(Entity.entity_type)).all())
    sources = db.execute(
        select(
            DataSource.id,
            DataSource.name,
            DataSource.source_type,
            DataSource.status,
            DataSource.is_synthetic,
            DataSource.last_synced_at,
        ).order_by(DataSource.created_at)
    ).all()
    recent = db.scalars(select(SyncJob).order_by(SyncJob.created_at.desc()).limit(5)).all()
    return {
        "entity_counts": {t: by_type.get(t, 0) for t in ENTITY_TYPES},
        "relationships": db.scalar(select(func.count()).select_from(Relationship)) or 0,
        "chunks": db.scalar(select(func.count()).select_from(DocumentChunk)) or 0,
        "sources": [
            {
                "id": str(s.id),
                "name": s.name,
                "source_type": s.source_type,
                "status": s.status,
                "is_synthetic": s.is_synthetic,
                "last_synced_at": s.last_synced_at.isoformat() if s.last_synced_at else None,
            }
            for s in sources
        ],
        "recent_jobs": [
            {
                "id": str(j.id),
                "data_source_id": str(j.data_source_id),
                "status": j.status,
                "created_at": j.created_at.isoformat(),
                "finished_at": j.finished_at.isoformat() if j.finished_at else None,
                "trace_id": j.trace_id or None,
            }
            for j in recent
        ],
    }


@router.get("/entities")
def list_entities(
    db: UserDB,
    type: str | None = Query(default=None, description="Comma-separated entity types"),  # noqa: A002
    source_id: uuid.UUID | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    stmt = select(Entity, DataSource).outerjoin(DataSource, DataSource.id == Entity.source_id)
    types = _types(type)
    if types:
        stmt = stmt.where(Entity.entity_type.in_(types))
    if source_id:
        stmt = stmt.where(Entity.source_id == source_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(Entity.title.ilike(like), Entity.attributes["key"].astext.ilike(like)))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.execute(stmt.order_by(Entity.entity_type, Entity.title).limit(limit).offset(offset)).all()
    return {"total": total, "items": [node_view(e, s) for e, s in rows]}


@router.get("/entities/{entity_id}")
def entity_detail(entity_id: uuid.UUID, db: UserDB) -> dict:
    row = db.execute(
        select(Entity, DataSource)
        .outerjoin(DataSource, DataSource.id == Entity.source_id)
        .where(Entity.id == entity_id)
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Entity not found")
    entity, source = row
    other = Entity.__table__.alias("other")
    relations = []
    for direction, mine, theirs in (
        ("outgoing", Relationship.from_entity_id, Relationship.to_entity_id),
        ("incoming", Relationship.to_entity_id, Relationship.from_entity_id),
    ):
        for rel, oid, otitle, otype, oattrs in db.execute(
            select(Relationship, other.c.id, other.c.title, other.c.entity_type, other.c.attributes)
            .join(other, other.c.id == theirs)
            .where(mine == entity_id)
            .order_by(Relationship.relation_type, other.c.title)
        ):
            relations.append(
                {
                    "direction": direction,
                    "relation_type": rel.relation_type,
                    "rule": (rel.provenance or {}).get("rule"),
                    "entity": {
                        "id": str(oid),
                        "title": otitle,
                        "entity_type": otype,
                        "key": (oattrs or {}).get("key"),
                    },
                }
            )
    return {
        **node_view(entity, source),
        "external_id": entity.external_id,
        "content": entity.content,
        "attributes": entity.attributes,
        "created_at": entity.created_at.isoformat(),
        "updated_at": entity.updated_at.isoformat(),
        "relationships": relations,
        "chunk_count": db.scalar(select(func.count()).where(DocumentChunk.entity_id == entity_id)),
    }


@router.get("/graph")
def graph(entity_id: uuid.UUID, db: UserDB, depth: int = Query(default=1, ge=1, le=2)) -> dict:
    data = neighbourhood(db, entity_id, depth)
    if data is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Entity not found")
    return data


@router.get("/search")
def search(
    request: Request,
    db: UserDB,
    user: CurrentUser,
    settings: SettingsDep,
    q: str = Query(min_length=1, max_length=500),
    type: str | None = Query(default=None),  # noqa: A002
    source_id: uuid.UUID | None = None,
    project: str | None = Query(default=None, max_length=50),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict:
    filters = SearchFilters(
        entity_types=_types(type), source_ids=[source_id] if source_id else None, project_key=project
    )
    with start_trace("search", name="search.query", user_id=user.user_id, query=q, limit=limit) as trace:
        hits = hybrid_search(
            db,
            user.user_id,
            q,
            get_embedder(settings),
            keyword_k=max(settings.retrieval_keyword_k, limit),
            vector_k=max(settings.retrieval_vector_k, limit),
            limit=limit,
            rrf_k=settings.rrf_k,
            filters=filters,
        )
        trace.set(results=len(hits))
    return {
        "query": q,
        "trace_id": trace.trace_id,
        "results": [
            {
                "entity_id": str(h.entity_id),
                "title": h.title,
                "entity_type": h.entity_type,
                "key": h.attributes.get("key"),
                "status": h.attributes.get("status"),
                "source_url": h.source_url,
                "source_id": str(h.source_id) if h.source_id else None,
                "source_name": h.source_name,
                "source_type": h.source_type,
                "is_synthetic": h.is_synthetic,
                "snippet": h.snippet,
                "score": round(h.score, 6),
                "channels": h.channels,
            }
            for h in hits
        ],
    }
