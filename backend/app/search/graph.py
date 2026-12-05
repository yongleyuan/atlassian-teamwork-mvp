"""Graph neighbourhood queries for the Graph Explorer (spec §5.2 Graph Service, TC-03)."""

from __future__ import annotations

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.models import DataSource, Entity, Relationship

MAX_NODES = 150


def node_view(e: Entity, source: DataSource | None) -> dict:
    attrs = e.attributes or {}
    return {
        "id": str(e.id),
        "entity_type": e.entity_type,
        "title": e.title,
        "key": attrs.get("key"),
        "status": attrs.get("status"),
        "source_url": e.source_url,
        "source_type": source.source_type if source else None,
        "source_name": source.name if source else None,
        "is_synthetic": bool(source and source.is_synthetic),
    }


def edge_view(r: Relationship) -> dict:
    return {
        "id": str(r.id),
        "from": str(r.from_entity_id),
        "to": str(r.to_entity_id),
        "relation_type": r.relation_type,
        "rule": (r.provenance or {}).get("rule"),
    }


def neighbourhood(
    db: Session, entity_id: uuid.UUID, depth: int = 1, max_nodes: int = MAX_NODES
) -> dict | None:
    """Breadth-first expansion over relationships in both directions."""
    root = db.get(Entity, entity_id)
    if root is None:
        return None
    seen: set[uuid.UUID] = {root.id}
    frontier: set[uuid.UUID] = {root.id}
    edges: dict[uuid.UUID, Relationship] = {}
    truncated = False
    for _ in range(max(1, min(depth, 3))):
        if not frontier:
            break
        rels = db.scalars(
            select(Relationship).where(
                or_(Relationship.from_entity_id.in_(frontier), Relationship.to_entity_id.in_(frontier))
            )
        ).all()
        nxt: set[uuid.UUID] = set()
        for r in rels:
            for other in (r.from_entity_id, r.to_entity_id):
                if other not in seen:
                    if len(seen) >= max_nodes:
                        truncated = True
                        continue
                    seen.add(other)
                    nxt.add(other)
            if r.from_entity_id in seen and r.to_entity_id in seen:
                edges[r.id] = r
        frontier = nxt
    rows = db.execute(
        select(Entity, DataSource)
        .outerjoin(DataSource, DataSource.id == Entity.source_id)
        .where(Entity.id.in_(seen))
    ).all()
    return {
        "root": str(root.id),
        "nodes": [node_view(e, s) for e, s in rows],
        "edges": [edge_view(r) for r in edges.values()],
        "truncated": truncated,
    }
