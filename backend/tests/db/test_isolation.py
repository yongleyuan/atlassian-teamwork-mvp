"""Multi-user isolation at the database layer (spec §10.3, §10.8, TC-06).

These tests deliberately issue queries WITHOUT any ``WHERE user_id = ...``
filter, to prove that Row-Level Security alone stops cross-user reads and
writes, and that composite foreign keys stop cross-user graph edges.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.db import system_session, user_session
from app.models import DataSource, DocumentChunk, Entity, Relationship, SyncJob


def _seed(app_engine, user_id: uuid.UUID, title: str) -> tuple[uuid.UUID, uuid.UUID]:
    with user_session(user_id, app_engine) as s:
        src = DataSource(user_id=user_id, source_type="local", name=f"{title} source")
        s.add(src)
        s.flush()
        ent = Entity(
            user_id=user_id, source_id=src.id, external_id=title, entity_type="Document", title=title
        )
        s.add(ent)
        s.flush()
        return src.id, ent.id


def test_user_sees_only_own_rows_even_without_filters(app_engine, make_user):
    alice, bob = make_user("alice@example.com"), make_user("bob@example.com")
    _seed(app_engine, alice, "alice-secret")
    _seed(app_engine, bob, "bob-secret")

    with user_session(alice, app_engine) as s:
        titles = s.scalars(select(Entity.title)).all()  # no user filter on purpose
        assert titles == ["alice-secret"]
        assert s.scalar(select(func.count()).select_from(DataSource)) == 1


def test_no_user_context_sees_nothing(app_engine, make_user):
    alice = make_user()
    _seed(app_engine, alice, "doc")
    with system_session(app_engine) as s:
        assert s.scalar(select(func.count()).select_from(Entity)) == 0


def test_context_survives_commit_and_new_transaction(app_engine, make_user):
    alice = make_user()
    _seed(app_engine, alice, "doc")
    with user_session(alice, app_engine) as s:
        assert s.scalar(select(func.count()).select_from(Entity)) == 1
        s.commit()  # new transaction starts; RLS context must be re-applied
        assert s.scalar(select(func.count()).select_from(Entity)) == 1


def test_cannot_insert_row_owned_by_another_user(app_engine, make_user):
    alice, bob = make_user(), make_user()
    with pytest.raises(DBAPIError, match="row-level security"), user_session(alice, app_engine) as s:
        s.add(DataSource(user_id=bob, source_type="local", name="forged"))
        s.flush()


def test_cannot_update_or_delete_other_users_rows(app_engine, make_user):
    alice, bob = make_user(), make_user()
    _, bob_entity = _seed(app_engine, bob, "bob-doc")
    with user_session(alice, app_engine) as s:
        updated = s.execute(text("UPDATE entities SET title='pwned' WHERE id=:id"), {"id": bob_entity})
        deleted = s.execute(text("DELETE FROM entities WHERE id=:id"), {"id": bob_entity})
        assert updated.rowcount == 0 and deleted.rowcount == 0
    with user_session(bob, app_engine) as s:
        assert s.get(Entity, bob_entity).title == "bob-doc"


def test_relationship_cannot_cross_users(app_engine, admin_engine, make_user):
    """Even a privileged writer (bypassing RLS) cannot link entities of two users."""
    alice, bob = make_user(), make_user()
    _, a_ent = _seed(app_engine, alice, "a")
    _, b_ent = _seed(app_engine, bob, "b")
    with pytest.raises(IntegrityError), system_session(admin_engine) as s:
        s.add(
            Relationship(user_id=alice, from_entity_id=a_ent, to_entity_id=b_ent, relation_type="REFERENCES")
        )
        s.flush()


def test_chunk_cannot_point_at_other_users_entity(admin_engine, app_engine, make_user):
    alice, bob = make_user(), make_user()
    _, b_ent = _seed(app_engine, bob, "b")
    with pytest.raises(IntegrityError), system_session(admin_engine) as s:
        s.add(DocumentChunk(user_id=alice, entity_id=b_ent, chunk_index=0, content="x"))
        s.flush()


def test_self_relationship_rejected(app_engine, make_user):
    alice = make_user()
    _, ent = _seed(app_engine, alice, "a")
    with pytest.raises(IntegrityError), user_session(alice, app_engine) as s:
        s.add(Relationship(user_id=alice, from_entity_id=ent, to_entity_id=ent, relation_type="RELATED_TO"))
        s.flush()


def test_sourced_entity_external_id_unique_per_source(app_engine, make_user):
    alice = make_user()
    src, _ = _seed(app_engine, alice, "dup")
    with pytest.raises(IntegrityError), user_session(alice, app_engine) as s:
        s.add(Entity(user_id=alice, source_id=src, external_id="dup", entity_type="Document", title="again"))
        s.flush()


def test_same_external_id_allowed_for_different_users(app_engine, make_user):
    alice, bob = make_user(), make_user()
    _seed(app_engine, alice, "APP-1")
    _seed(app_engine, bob, "APP-1")  # must not raise


def test_deleting_source_cascades_to_graph(app_engine, make_user):
    alice = make_user()
    src, ent = _seed(app_engine, alice, "a")
    with user_session(alice, app_engine) as s:
        s.add(DocumentChunk(user_id=alice, entity_id=ent, chunk_index=0, content="hello"))
        s.flush()
        s.delete(s.get(DataSource, src))
    with user_session(alice, app_engine) as s:
        assert s.scalar(select(func.count()).select_from(Entity)) == 0
        assert s.scalar(select(func.count()).select_from(DocumentChunk)) == 0


def test_claim_sync_job_crosses_users_but_returns_owner(app_engine, make_user):
    alice, bob = make_user(), make_user()
    a_src, _ = _seed(app_engine, alice, "a")
    b_src, _ = _seed(app_engine, bob, "b")
    with user_session(alice, app_engine) as s:
        s.add(SyncJob(user_id=alice, data_source_id=a_src))
    with user_session(bob, app_engine) as s:
        s.add(SyncJob(user_id=bob, data_source_id=b_src))

    claimed = []
    with app_engine.begin() as conn:
        for _ in range(3):
            row = conn.execute(text("SELECT * FROM claim_sync_job('w1')")).first()
            if row:
                claimed.append(row.job_user_id)
    assert sorted(map(str, claimed)) == sorted(map(str, [alice, bob]))


def test_tsvector_generated_for_chunks(app_engine, make_user):
    alice = make_user()
    _, ent = _seed(app_engine, alice, "a")
    with user_session(alice, app_engine) as s:
        s.add(DocumentChunk(user_id=alice, entity_id=ent, chunk_index=0, content="API integration plan"))
        s.flush()
        hit = s.scalar(
            select(func.count())
            .select_from(DocumentChunk)
            .where(DocumentChunk.tsv.op("@@")(func.plainto_tsquery("simple", "integration")))
        )
        assert hit == 1
