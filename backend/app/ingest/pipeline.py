"""Persist a :class:`FetchResult` into the graph (spec §5.2, §5.6 offline indexing steps 1–7).

Stages (each is a traced span, see docs/observability.md):

1. ``sync.upsert_entities`` — idempotent upsert keyed on (user, source, external_id);
   a content hash classifies created / updated / unchanged.
2. ``sync.aliases`` — identity keys (issue_key, project_key, drive_file, …).
3. ``sync.resolve_people`` — PersonRefs → shared Person entities (ADR-005).
4. ``sync.relationships`` — this source's structural edges are rebuilt from scratch.
5. ``sync.mentions`` — cross-source MENTIONS from text (issue keys, Drive links).
6. ``sync.mirror_delete`` — remove entities no longer present in fully-fetched
   resources or in resources the user de-selected.
7. ``sync.gc_people`` — drop Person entities left without any relationship.

All of it runs in ONE transaction (the caller's session), so a failed sync
leaves the previous graph untouched.
"""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import and_, delete, exists, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.ingest.text import content_hash, find_drive_ids, find_issue_keys, normalize_name
from app.ingest.types import FetchResult, NormalizedRecord, PersonRef
from app.models import DataSource, Entity, EntityAlias, Relationship
from app.telemetry.tracing import span

STRUCTURAL = "structural"
MENTION_SCAN = "mention_scan"


@dataclass
class PersistStats:
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0
    people_created: int = 0
    people_deleted: int = 0
    relationships: int = 0
    unresolved_links: int = 0
    mentions: int = 0
    changed_entity_ids: list[uuid.UUID] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = dict(self.__dict__)
        d.pop("changed_entity_ids")
        return d


def _now() -> datetime:
    return datetime.now(UTC)


# --------------------------------------------------------------------------- 1. entities
def upsert_entities(
    db: Session, user_id: uuid.UUID, source_id: uuid.UUID, job_id: uuid.UUID, records: list[NormalizedRecord]
) -> tuple[dict[str, uuid.UUID], PersistStats]:
    stats = PersistStats()
    existing = {
        ext: (eid, h)
        for ext, eid, h in db.execute(
            select(Entity.external_id, Entity.id, Entity.content_hash).where(Entity.source_id == source_id)
        )
    }
    ids: dict[str, uuid.UUID] = {}
    # Last record wins if a source yields the same external id twice.
    deduped = {r.external_id: r for r in records}
    for rec in deduped.values():
        # Edges are part of the hash: a new assignee must re-index the item even if its text is unchanged.
        digest = content_hash(
            rec.entity_type,
            rec.title,
            rec.content,
            rec.source_url,
            rec.attributes,
            sorted((rel, p.email, p.account_id, p.display_name) for rel, p in rec.people),
            sorted((lk.relation_type, lk.target, lk.alias_type, lk.reverse) for lk in rec.links),
        )
        values = dict(
            entity_type=rec.entity_type,
            title=rec.title,
            content=rec.content,
            source_url=rec.source_url,
            attributes=rec.attributes,
            content_hash=digest,
            resource_key=rec.resource_key[:255],
            last_sync_job_id=job_id,
        )
        if rec.external_id in existing:
            eid, old_hash = existing[rec.external_id]
            if old_hash == digest:
                db.execute(
                    update(Entity)
                    .where(Entity.id == eid)
                    .values(last_sync_job_id=job_id, resource_key=values["resource_key"])
                )
                stats.unchanged += 1
            else:
                db.execute(update(Entity).where(Entity.id == eid).values(**values, updated_at=_now()))
                stats.updated += 1
                stats.changed_entity_ids.append(eid)
            ids[rec.external_id] = eid
        else:
            eid = db.scalar(
                insert(Entity)
                .values(user_id=user_id, source_id=source_id, external_id=rec.external_id, **values)
                .returning(Entity.id)
            )
            stats.created += 1
            stats.changed_entity_ids.append(eid)
            ids[rec.external_id] = eid
    return ids, stats


# --------------------------------------------------------------------------- 2. aliases
def upsert_alias(db: Session, user_id: uuid.UUID, entity_id: uuid.UUID, alias_type: str, value: str) -> None:
    value = value.strip()[:500]
    if not value:
        return
    stmt = insert(EntityAlias).values(
        user_id=user_id, entity_id=entity_id, alias_type=alias_type, alias_value=value
    )
    db.execute(
        stmt.on_conflict_do_update(
            constraint="uq_alias_per_user", set_={"entity_id": stmt.excluded.entity_id}
        )
    )


def lookup_alias(db: Session, alias_type: str, value: str) -> uuid.UUID | None:
    return db.scalar(
        select(EntityAlias.entity_id).where(
            EntityAlias.alias_type == alias_type, EntityAlias.alias_value == value
        )
    )


# --------------------------------------------------------------------------- 3. people
class PersonResolver:
    """Resolve PersonRefs to shared Person entities: e-mail → account id → normalised name."""

    def __init__(self, db: Session, user_id: uuid.UUID) -> None:
        self.db, self.user_id = db, user_id
        self.cache: dict[PersonRef, uuid.UUID] = {}
        self.created = 0
        self.rules: Counter[str] = Counter()

    def _keys(self, ref: PersonRef) -> list[tuple[str, str]]:
        keys: list[tuple[str, str]] = []
        if ref.email:
            keys.append(("email", ref.email.lower()))
        if ref.account_type and ref.account_id:
            keys.append((ref.account_type, ref.account_id))
        if ref.display_name.strip():
            keys.append(("name", normalize_name(ref.display_name)))
        return keys

    def resolve(self, ref: PersonRef) -> uuid.UUID | None:
        if ref.is_empty():
            return None
        if ref in self.cache:
            return self.cache[ref]
        keys = self._keys(ref)
        entity_id = None
        for alias_type, value in keys:
            entity_id = lookup_alias(self.db, alias_type, value)
            if entity_id:
                self.rules[f"matched_{alias_type if alias_type in ('email', 'name') else 'account'}"] += 1
                break
        if entity_id is None:
            alias_type, value = keys[0]
            external_id = f"person:{alias_type}:{value}"
            entity_id = self.db.scalar(
                insert(Entity)
                .values(
                    user_id=self.user_id,
                    source_id=None,
                    external_id=external_id[:500],
                    entity_type="Person",
                    title=ref.display_name.strip() or (ref.email or ref.account_id or "Unknown"),
                    attributes={"emails": [ref.email] if ref.email else []},
                )
                .on_conflict_do_nothing()
                .returning(Entity.id)
            ) or self.db.scalar(
                select(Entity.id).where(
                    Entity.source_id.is_(None),
                    Entity.entity_type == "Person",
                    Entity.external_id == external_id,
                )
            )
            self.created += 1
            self.rules["created"] += 1
        else:
            self._enrich(entity_id, ref)
        for alias_type, value in keys:
            stmt = insert(EntityAlias).values(
                user_id=self.user_id, entity_id=entity_id, alias_type=alias_type, alias_value=value[:500]
            )
            self.db.execute(stmt.on_conflict_do_nothing())
        self.cache[ref] = entity_id
        return entity_id

    def _enrich(self, entity_id: uuid.UUID, ref: PersonRef) -> None:
        person = self.db.get(Entity, entity_id)
        changed = False
        name = ref.display_name.strip()
        # Prefer a real "First Last" name over an e-mail local part / account id.
        if name and " " in name and " " not in person.title:
            person.title, changed = name, True
        if ref.email:
            emails = list(person.attributes.get("emails", []))
            if ref.email not in emails:
                person.attributes = {**person.attributes, "emails": [*emails, ref.email]}
                changed = True
        if changed:
            person.updated_at = _now()


# --------------------------------------------------------------------------- 4. relationships
def _add_edge(
    db: Session,
    user_id: uuid.UUID,
    source_id: uuid.UUID | None,
    from_id: uuid.UUID,
    to_id: uuid.UUID,
    relation: str,
    provenance: dict,
) -> bool:
    if from_id == to_id:
        return False
    result = db.execute(
        insert(Relationship)
        .values(
            user_id=user_id,
            source_id=source_id,
            from_entity_id=from_id,
            to_entity_id=to_id,
            relation_type=relation,
            provenance=provenance,
        )
        .on_conflict_do_nothing(constraint="uq_relationship")
    )
    return (result.rowcount or 0) > 0


def build_relationships(
    db: Session,
    user_id: uuid.UUID,
    source_id: uuid.UUID,
    records: list[NormalizedRecord],
    ids: dict[str, uuid.UUID],
    resolver: PersonResolver,
    stats: PersistStats,
) -> None:
    db.execute(
        delete(Relationship).where(
            Relationship.source_id == source_id, Relationship.provenance["rule"].astext == STRUCTURAL
        )
    )
    for rec in records:
        me = ids.get(rec.external_id)
        if me is None:
            continue
        for relation, person in rec.people:
            pid = resolver.resolve(person)
            if pid and _add_edge(
                db, user_id, source_id, me, pid, relation, {"rule": STRUCTURAL, "field": relation}
            ):
                stats.relationships += 1
        for link in rec.links:
            if link.alias_type:
                target = lookup_alias(db, link.alias_type, link.target)
            else:
                target = ids.get(link.target)
            if target is None:
                stats.unresolved_links += 1
                continue
            a, b = (target, me) if link.reverse else (me, target)
            prov = {"rule": STRUCTURAL, **link.provenance}
            if _add_edge(db, user_id, source_id, a, b, link.relation_type, prov):
                stats.relationships += 1


# --------------------------------------------------------------------------- 5. mentions
def rebuild_mentions(db: Session, user_id: uuid.UUID) -> int:
    """Re-derive MENTIONS edges across ALL of the user's sources from text.

    Runs after every sync so that a Drive doc mentioning ``APP-7`` gets linked
    as soon as either side is synced. Pairs that already have a structural
    edge (in either direction) are skipped to keep the graph readable.
    """
    db.execute(delete(Relationship).where(Relationship.provenance["rule"].astext == MENTION_SCAN))
    keys = dict(
        db.execute(
            select(EntityAlias.alias_value, EntityAlias.entity_id).where(
                EntityAlias.alias_type == "issue_key"
            )
        ).all()
    )
    drive = dict(
        db.execute(
            select(EntityAlias.alias_value, EntityAlias.entity_id).where(
                EntityAlias.alias_type == "drive_file"
            )
        ).all()
    )
    if not keys and not drive:
        return 0
    linked = {
        frozenset((a, b))
        for a, b in db.execute(select(Relationship.from_entity_id, Relationship.to_entity_id))
    }
    created = 0
    rows = db.execute(
        select(Entity.id, Entity.source_id, Entity.title, Entity.content).where(
            Entity.entity_type != "Person"
        )
    )
    for eid, src, title, content in rows:
        text = f"{title}\n{content}"
        targets = {(keys[k], "issue_key", k) for k in find_issue_keys(text) if k in keys}
        targets |= {(drive[d], "drive_file", d) for d in find_drive_ids(text) if d in drive}
        for target_id, kind, value in targets:
            pair = frozenset((eid, target_id))
            if target_id == eid or pair in linked:
                continue
            if _add_edge(db, user_id, src, eid, target_id, "MENTIONS", {"rule": MENTION_SCAN, kind: value}):
                linked.add(pair)
                created += 1
    return created


# --------------------------------------------------------------------------- 6/7. cleanup
def mirror_delete(
    db: Session,
    source_id: uuid.UUID,
    job_id: uuid.UUID,
    complete_resources: set[str],
    selected_resources: set[str] | None,
) -> int:
    """Delete stale entities, but only where we are sure they are gone.

    * resource fully fetched this run and entity not seen → deleted upstream;
    * resource no longer selected → user removed it (spec §10.3 data cleanup).
    Resources that failed to fetch are left alone (no data loss on outages).
    """
    stale = and_(
        Entity.source_id == source_id,
        or_(Entity.last_sync_job_id.is_(None), Entity.last_sync_job_id != job_id),
    )
    scope = []
    if complete_resources:
        scope.append(Entity.resource_key.in_(complete_resources))
    if selected_resources is not None:
        scope.append(
            Entity.resource_key.not_in(selected_resources) if selected_resources else Entity.id.is_not(None)
        )
    if not scope:
        return 0
    result = db.execute(delete(Entity).where(stale, or_(*scope)))
    return result.rowcount or 0


def gc_people(db: Session) -> int:
    has_edge = exists().where(
        or_(Relationship.from_entity_id == Entity.id, Relationship.to_entity_id == Entity.id)
    )
    result = db.execute(
        delete(Entity).where(Entity.entity_type == "Person", Entity.source_id.is_(None), ~has_edge)
    )
    return result.rowcount or 0


# --------------------------------------------------------------------------- orchestration
def persist(
    db: Session,
    user_id: uuid.UUID,
    source: DataSource,
    job_id: uuid.UUID,
    result: FetchResult,
    selected_resources: set[str] | None,
) -> PersistStats:
    records = result.records
    with span("sync.upsert_entities", records=len(records)) as sp:
        ids, stats = upsert_entities(db, user_id, source.id, job_id, records)
        sp.set(created=stats.created, updated=stats.updated, unchanged=stats.unchanged)

    with span("sync.aliases") as sp:
        n = 0
        for rec in records:
            for alias_type, value in rec.aliases:
                upsert_alias(db, user_id, ids[rec.external_id], alias_type, value)
                n += 1
        sp.set(aliases=n)

    resolver = PersonResolver(db, user_id)
    with span("sync.resolve_people") as sp:
        for person in result.stats.get("people", []):
            resolver.resolve(person)
        for rec in records:
            for _, person in rec.people:
                resolver.resolve(person)
        sp.set(people_seen=len(resolver.cache), people_created=resolver.created, rules=dict(resolver.rules))
        stats.people_created = resolver.created

    with span("sync.relationships") as sp:
        build_relationships(db, user_id, source.id, records, ids, resolver, stats)
        sp.set(created=stats.relationships, unresolved=stats.unresolved_links)

    with span("sync.mentions") as sp:
        stats.mentions = rebuild_mentions(db, user_id)
        sp.set(mentions=stats.mentions)

    with span(
        "sync.mirror_delete",
        complete_resources=sorted(result.complete_resources),
        selected_resources=None if selected_resources is None else sorted(selected_resources),
    ) as sp:
        stats.deleted = mirror_delete(db, source.id, job_id, result.complete_resources, selected_resources)
        sp.set(deleted=stats.deleted)

    with span("sync.gc_people") as sp:
        stats.people_deleted = gc_people(db)
        sp.set(deleted=stats.people_deleted)

    db.flush()
    return stats


def entity_counts(db: Session, source_id: uuid.UUID) -> dict[str, int]:
    rows = db.execute(
        select(Entity.entity_type, func.count())
        .where(Entity.source_id == source_id)
        .group_by(Entity.entity_type)
    )
    return dict(rows.all())
