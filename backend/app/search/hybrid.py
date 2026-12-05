"""Hybrid retrieval: full-text + vector + exact-key lookup, fused with RRF (spec §5.6).

Channels (each traced as its own span with its candidate count):

* ``search.keyword`` — PostgreSQL ``websearch_to_tsquery('simple', q)`` over the
  chunk ``tsvector`` ranked by ``ts_rank_cd``; for CJK queries (which the
  ``simple`` parser cannot segment) a trigram/ILIKE fallback is used.
* ``search.vector`` — cosine distance on ``document_chunks.embedding`` for
  the active embedding model only (ADR-003).
* ``search.key_lookup`` — issue keys in the query (``APP-101``) resolved via
  aliases; those entities are pinned to the top (TC-04).
* ``search.fuse`` — Reciprocal Rank Fusion ``Σ 1/(k + rank)``, then one best
  chunk per entity.

Isolation: the session is RLS-scoped *and* every query filters by
``user_id`` explicitly, so access control happens before ranking and before
anything can reach an LLM (spec §5.6 security constraint).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, literal, or_, select
from sqlalchemy.orm import Session

from app.ai.embeddings import STOP_WORDS, EmbeddingProvider
from app.ingest.text import find_issue_keys
from app.models import DataSource, DocumentChunk, Entity, EntityAlias
from app.telemetry import metrics
from app.telemetry.tracing import span

_CJK = re.compile(r"[㐀-䶿一-鿿぀-ヿ가-힯]")
KEY_BOOST = 1.0  # larger than any achievable RRF score → pinned first


@dataclass
class SearchFilters:
    entity_types: list[str] | None = None
    source_ids: list[uuid.UUID] | None = None
    project_key: str | None = None


@dataclass
class Hit:
    entity_id: uuid.UUID
    chunk_id: uuid.UUID | None
    score: float
    chunk_text: str = ""
    channels: dict[str, int] = field(default_factory=dict)  # channel → 1-based rank
    # filled by hydrate()
    title: str = ""
    entity_type: str = ""
    source_url: str = ""
    source_id: uuid.UUID | None = None
    source_name: str = ""
    source_type: str = ""
    is_synthetic: bool = False
    attributes: dict = field(default_factory=dict)
    snippet: str = ""


def _apply_filters(stmt, filters: SearchFilters):  # noqa: ANN001, ANN202
    if filters.entity_types:
        stmt = stmt.where(Entity.entity_type.in_(filters.entity_types))
    if filters.source_ids:
        stmt = stmt.where(Entity.source_id.in_(filters.source_ids))
    if filters.project_key:
        stmt = stmt.where(
            or_(
                Entity.attributes["project_key"].astext == filters.project_key,
                Entity.attributes["key"].astext == filters.project_key,
            )
        )
    return stmt


def query_terms(query: str) -> list[str]:
    """Lower-cased search terms without stop words; only [\\w-] characters survive (safe for tsquery)."""
    words = re.findall(r"[0-9A-Za-z\u00C0-\u024F][\w-]*", query.lower())
    return list(dict.fromkeys(w.strip("-") for w in words if w not in STOP_WORDS and len(w.strip("-")) > 1))[
        :20
    ]


def keyword_channel(
    db: Session, user_id: uuid.UUID, query: str, k: int, filters: SearchFilters
) -> list[tuple]:
    base = select(DocumentChunk.id, DocumentChunk.entity_id, DocumentChunk.content).join(
        Entity, Entity.id == DocumentChunk.entity_id
    )
    base = _apply_filters(base.where(DocumentChunk.user_id == user_id), filters)
    if _CJK.search(query):
        terms = [t for t in re.split(r"\s+", query.strip()) if t][:5]
        sim = func.greatest(*[func.similarity(DocumentChunk.content, t) for t in terms], literal(0.0))
        stmt = (
            base.add_columns(sim.label("rank"))
            .where(or_(*[DocumentChunk.content.ilike(f"%{t}%") for t in terms]))
            .order_by(sim.desc())
            .limit(k)
        )
    else:
        terms = query_terms(query)
        if not terms:
            return []
        tsq = func.websearch_to_tsquery("simple", query)
        # OR the (stop-word-free) terms: questions rarely contain every word of the answer.
        or_query = func.to_tsquery("simple", " | ".join(f"'{t}'" for t in terms))
        rank = func.ts_rank_cd(DocumentChunk.tsv, or_query) + 2 * func.ts_rank_cd(DocumentChunk.tsv, tsq)
        stmt = (
            base.add_columns(rank.label("rank"))
            .where(DocumentChunk.tsv.op("@@")(or_query))
            .order_by(rank.desc())
            .limit(k)
        )
    return list(db.execute(stmt).all())


def vector_channel(
    db: Session, user_id: uuid.UUID, qvec: list[float], model_id: str, k: int, filters: SearchFilters
) -> list[tuple]:
    distance = DocumentChunk.embedding.cosine_distance(qvec)
    stmt = (
        select(DocumentChunk.id, DocumentChunk.entity_id, DocumentChunk.content, distance.label("distance"))
        .join(Entity, Entity.id == DocumentChunk.entity_id)
        .where(DocumentChunk.user_id == user_id, DocumentChunk.embedding_model == model_id)
        .order_by(distance)
        .limit(k)
    )
    return list(db.execute(_apply_filters(stmt, filters)).all())


def key_channel(db: Session, user_id: uuid.UUID, query: str, filters: SearchFilters) -> list[uuid.UUID]:
    keys = find_issue_keys(query.upper())
    if not keys:
        return []
    stmt = (
        select(EntityAlias.entity_id)
        .join(Entity, Entity.id == EntityAlias.entity_id)
        .where(
            EntityAlias.user_id == user_id,
            EntityAlias.alias_type == "issue_key",
            EntityAlias.alias_value.in_(keys),
        )
    )
    return list(db.scalars(_apply_filters(stmt, filters)))


def rrf_fuse(channels: dict[str, list[tuple]], rrf_k: int) -> dict[uuid.UUID, Hit]:
    """Chunk-level RRF, then keep the best-scoring chunk per entity."""
    chunk_scores: dict[uuid.UUID, Hit] = {}
    for name, rows in channels.items():
        for rank, row in enumerate(rows, start=1):
            chunk_id, entity_id, content = row[0], row[1], row[2]
            hit = chunk_scores.setdefault(
                chunk_id, Hit(entity_id=entity_id, chunk_id=chunk_id, score=0.0, chunk_text=content)
            )
            hit.score += 1.0 / (rrf_k + rank)
            hit.channels[name] = rank
    best: dict[uuid.UUID, Hit] = {}
    for hit in chunk_scores.values():
        current = best.get(hit.entity_id)
        if current is None or hit.score > current.score:
            if current is not None:
                hit.channels = {**current.channels, **hit.channels}
            best[hit.entity_id] = hit
        else:
            current.channels = {**hit.channels, **current.channels}
    return best


def make_snippet(text: str, query: str, width: int = 280) -> str:
    body = text.split("\n\n", 1)[1] if "\n\n" in text else text
    terms = [t for t in re.findall(r"\w[\w-]*", query.lower()) if len(t) > 2]
    lowered = body.lower()
    pos = min((lowered.find(t) for t in terms if lowered.find(t) >= 0), default=0)
    start = max(0, pos - width // 3)
    snippet = body[start : start + width].strip()
    return ("…" if start > 0 else "") + snippet + ("…" if start + width < len(body) else "")


def hydrate(db: Session, hits: list[Hit], query: str) -> list[Hit]:
    if not hits:
        return hits
    rows = db.execute(
        select(Entity, DataSource.name, DataSource.source_type, DataSource.is_synthetic)
        .outerjoin(DataSource, DataSource.id == Entity.source_id)
        .where(Entity.id.in_([h.entity_id for h in hits]))
    ).all()
    info = {e.id: (e, name, stype, synth) for e, name, stype, synth in rows}
    for h in hits:
        e, name, stype, synth = info[h.entity_id]
        h.title, h.entity_type, h.source_url, h.attributes = (
            e.title,
            e.entity_type,
            e.source_url,
            e.attributes,
        )
        h.source_id, h.source_name, h.source_type, h.is_synthetic = (
            e.source_id,
            name or "",
            stype or "",
            bool(synth),
        )
        if not h.chunk_text:
            h.chunk_text = (
                db.scalar(
                    select(DocumentChunk.content)
                    .where(DocumentChunk.entity_id == e.id)
                    .order_by(DocumentChunk.chunk_index)
                    .limit(1)
                )
                or f"[{e.entity_type}] {e.title}\n\n{e.content[:500]}"
            )
        h.snippet = make_snippet(h.chunk_text, query)
    return hits


def hybrid_search(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    embedder: EmbeddingProvider,
    *,
    keyword_k: int = 10,
    vector_k: int = 10,
    limit: int = 10,
    rrf_k: int = 60,
    filters: SearchFilters | None = None,
) -> list[Hit]:
    filters = filters or SearchFilters()
    query = query.strip()[:500]
    if not query:
        return []
    with span("search.keyword", k=keyword_k) as sp:
        kw = keyword_channel(db, user_id, query, keyword_k, filters)
        sp.set(candidates=len(kw), cjk=bool(_CJK.search(query)))
        metrics.RETRIEVAL_RESULTS.labels("keyword").observe(len(kw))
    with span("search.vector", k=vector_k, model=embedder.model_id) as sp:
        qvec = embedder.embed([query])[0]
        vec = vector_channel(db, user_id, qvec, embedder.model_id, vector_k, filters)
        sp.set(candidates=len(vec), best_distance=round(float(vec[0][3]), 4) if vec else None)
        metrics.RETRIEVAL_RESULTS.labels("vector").observe(len(vec))
    with span("search.key_lookup") as sp:
        pinned = key_channel(db, user_id, query, filters)
        sp.set(keys=len(pinned))
    with span("search.fuse", rrf_k=rrf_k) as sp:
        fused = rrf_fuse({"keyword": kw, "vector": vec}, rrf_k)
        for rank, eid in enumerate(pinned, start=1):
            hit = fused.setdefault(eid, Hit(entity_id=eid, chunk_id=None, score=0.0))
            hit.score += KEY_BOOST
            hit.channels["key"] = rank
        ranked = sorted(fused.values(), key=lambda h: h.score, reverse=True)[:limit]
        sp.set(
            entities=len(fused),
            returned=len(ranked),
            top=[
                {"entity_id": str(h.entity_id), "score": round(h.score, 5), "channels": h.channels}
                for h in ranked[:8]
            ],
        )
    return hydrate(db, ranked, query)
