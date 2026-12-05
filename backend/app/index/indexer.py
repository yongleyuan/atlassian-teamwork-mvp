"""Chunk + embed entities into ``document_chunks`` (spec §5.6 offline steps 3–4).

Which entities are (re)indexed in a sync:

1. entities whose content/edges changed in this sync;
2. their direct neighbours (headers mention neighbour titles, e.g. a Person's
   "Assigned work" list) — keeps headers fresh;
3. any entity of the user with no chunks for the *current* embedding model
   (new people, or everything after switching models).
"""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import delete, exists, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ai.embeddings import EmbeddingProvider
from app.config import Settings
from app.index.chunker import Neighbor, chunk_entity
from app.models import DocumentChunk, Entity, Relationship
from app.telemetry.tracing import span

EMBED_BATCH = 64


def entities_to_index(db: Session, changed: list[uuid.UUID], model_id: str) -> set[uuid.UUID]:
    targets = set(changed)
    if changed:
        rows = db.execute(
            select(Relationship.from_entity_id, Relationship.to_entity_id).where(
                or_(Relationship.from_entity_id.in_(changed), Relationship.to_entity_id.in_(changed))
            )
        )
        for a, b in rows:
            targets.update((a, b))
    has_current = exists().where(
        DocumentChunk.entity_id == Entity.id, DocumentChunk.embedding_model == model_id
    )
    targets.update(db.scalars(select(Entity.id).where(~has_current)))
    return targets


def load_neighbors(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, list[Neighbor]]:
    out: dict[uuid.UUID, list[Neighbor]] = defaultdict(list)
    if not ids:
        return out
    other = Entity.__table__.alias("other")
    for direction, mine, theirs in (
        ("out", Relationship.from_entity_id, Relationship.to_entity_id),
        ("in", Relationship.to_entity_id, Relationship.from_entity_id),
    ):
        rows = db.execute(
            select(mine, Relationship.relation_type, other.c.title, other.c.attributes, other.c.entity_type)
            .join(other, other.c.id == theirs)
            .where(mine.in_(ids))
            .order_by(other.c.title)
        )
        for eid, rel, title, attrs, etype in rows:
            out[eid].append(Neighbor(rel, direction, title, (attrs or {}).get("key"), etype))
    return out


def index_entities(
    db: Session,
    user_id: uuid.UUID,
    entity_ids: set[uuid.UUID],
    embedder: EmbeddingProvider,
    settings: Settings,
) -> dict:
    if not entity_ids:
        return {"indexed_entities": 0, "chunks": 0, "embedding_model": embedder.model_id}
    with span("index.chunk", entities=len(entity_ids)) as sp:
        entities = db.scalars(select(Entity).where(Entity.id.in_(entity_ids))).all()
        neighbors = load_neighbors(db, {e.id for e in entities})
        pending: list[tuple[uuid.UUID, int, str]] = []
        for e in entities:
            attrs = dict(e.attributes or {})
            texts = chunk_entity(
                e.entity_type,
                e.title,
                e.content,
                attrs,
                neighbors.get(e.id, []),
                settings.chunk_size_chars,
                settings.chunk_overlap_chars,
            )
            pending.extend((e.id, i, t) for i, t in enumerate(texts))
        sp.set(chunks=len(pending))

    db.execute(delete(DocumentChunk).where(DocumentChunk.entity_id.in_([e.id for e in entities])))

    with span("index.embed", chunks=len(pending), model=embedder.model_id) as sp:
        vectors: list[list[float]] = []
        for i in range(0, len(pending), EMBED_BATCH):
            vectors.extend(embedder.embed([t for _, _, t in pending[i : i + EMBED_BATCH]]))
        sp.set(dim=len(vectors[0]) if vectors else 0)

    with span("index.write", chunks=len(pending)):
        for (eid, idx, text), vec in zip(pending, vectors, strict=True):
            db.execute(
                insert(DocumentChunk).values(
                    user_id=user_id,
                    entity_id=eid,
                    chunk_index=idx,
                    content=text,
                    embedding=vec,
                    embedding_model=embedder.model_id,
                )
            )
    return {"indexed_entities": len(entities), "chunks": len(pending), "embedding_model": embedder.model_id}
