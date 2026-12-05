"""Ingestion end-to-end: upload → job → worker → graph (spec §6.3 TC-01, TC-02, TC-08)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select, text

from app.db import user_session
from app.models import Entity, Relationship, SyncJob, TraceRow, TraceSpanRow
from app.worker.loop import Worker
from tests.db.conftest import signup_and_login

SAMPLE = Path(__file__).resolve().parents[3] / "sample_data" / "northwind"


def sample_files() -> list[tuple[str, tuple[str, bytes, str]]]:
    return [("files", (p.name, p.read_bytes(), "application/octet-stream")) for p in sorted(SAMPLE.iterdir())]


def drain(client) -> int:  # noqa: ANN001
    """Run the worker in-process until the queue is empty."""
    worker = Worker(client.app.state.engine, client.app.state.settings)
    n = 0
    while worker.run_once():
        n += 1
    return n


@pytest.fixture
def user_client(client):
    me = signup_and_login(client, f"{uuid.uuid4().hex[:6]}@example.com")
    client.user_id = uuid.UUID(me["id"])
    return client


def import_sample(client, **form) -> dict:  # noqa: ANN001, ANN003
    data = {"synthetic": "true", "source_name": "Northwind (synthetic)", **form}
    r = client.post("/api/ingestion/import", files=sample_files(), data=data)
    assert r.status_code == 202, r.text
    return r.json()


def entity(db, key: str) -> Entity:  # noqa: ANN001
    return db.scalar(select(Entity).where(Entity.attributes["key"].astext == key))


def person(db, name: str) -> Entity:  # noqa: ANN001
    return db.scalar(select(Entity).where(Entity.entity_type == "Person", Entity.title == name))


def has_edge(db, a: Entity, rel: str, b: Entity) -> bool:  # noqa: ANN001
    return bool(
        db.scalar(
            select(func.count()).where(
                Relationship.from_entity_id == a.id,
                Relationship.to_entity_id == b.id,
                Relationship.relation_type == rel,
            )
        )
    )


# --------------------------------------------------------------------------- TC-01
def test_tc01_import_counts_match_input(user_client):
    body = import_sample(user_client)
    assert body["job"]["status"] == "queued"
    assert drain(user_client) == 1

    job = user_client.get(f"/api/jobs/{body['job']['id']}").json()
    assert job["status"] == "succeeded", job["error"]
    assert job["stats"]["entity_counts"] == {"Project": 3, "WorkItem": 10, "Document": 4, "Meeting": 1}
    assert job["stats"]["created"] == 18 and job["stats"]["failed"] == 0

    src = user_client.get(f"/api/sources/{body['source_id']}").json()
    assert src["is_synthetic"] is True and src["status"] == "ready" and len(src["files"]) == 6


def test_people_resolved_and_merged_across_files(user_client, app_engine):
    import_sample(user_client)
    drain(user_client)
    with user_session(user_client.user_id, app_engine) as db:
        people = db.scalars(select(Entity.title).where(Entity.entity_type == "Person")).all()
        # Attendees given only by e-mail merge with the named people from the JSON.
        assert sorted(people) == [
            "Alice Chen",
            "Bob Martinez",
            "Carol Singh",
            "David Kim",
            "Emma Novak",
            "Farah Haddad",
        ]


def test_relationships_built(user_client, app_engine):
    import_sample(user_client)
    drain(user_client)
    with user_session(user_client.user_id, app_engine) as db:
        app101, app102, app104, ori203 = (entity(db, k) for k in ("APP-101", "APP-102", "APP-104", "ORI-203"))
        apollo = db.scalar(select(Entity).where(Entity.external_id == "project:APP"))
        meeting = db.scalar(select(Entity).where(Entity.entity_type == "Meeting"))
        plan = db.scalar(select(Entity).where(Entity.title == "API Integration Plan"))
        assert has_edge(db, app101, "BELONGS_TO", apollo)
        assert has_edge(db, app102, "BLOCKS", app101)
        assert has_edge(db, ori203, "BLOCKS", app104)
        assert has_edge(db, app101, "ASSIGNED_TO", person(db, "David Kim"))
        assert has_edge(db, app101, "CREATED_BY", person(db, "Alice Chen"))
        assert has_edge(db, apollo, "OWNED_BY", person(db, "Alice Chen"))
        assert has_edge(db, app102, "RECORDED_IN", meeting)
        assert has_edge(db, plan, "REFERENCES", app101)
        assert has_edge(db, plan, "BELONGS_TO", apollo)
        # every edge stays inside this user (also enforced by FK)
        assert db.scalar(select(func.count()).where(Relationship.user_id != user_client.user_id)) == 0


# --------------------------------------------------------------------------- TC-02
def test_tc02_reimport_is_idempotent(user_client, app_engine):
    first = import_sample(user_client)
    drain(user_client)
    with user_session(user_client.user_id, app_engine) as db:
        before = db.scalar(select(func.count()).select_from(Entity))
        edges_before = db.scalar(select(func.count()).select_from(Relationship))

    r = user_client.post(f"/api/sources/{first['source_id']}/sync")
    assert r.status_code == 202
    drain(user_client)
    job = user_client.get(f"/api/jobs/{r.json()['job']['id']}").json()
    assert job["stats"]["created"] == 0 and job["stats"]["unchanged"] == 18 and job["stats"]["updated"] == 0
    with user_session(user_client.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).select_from(Entity)) == before
        assert db.scalar(select(func.count()).select_from(Relationship)) == edges_before


def test_changed_file_updates_only_changed_entities(user_client):
    first = import_sample(user_client)
    drain(user_client)
    changed = (SAMPLE / "checkout-redesign-spec.md").read_bytes().replace(b"15%", b"20%")
    r = user_client.post(
        "/api/ingestion/import",
        files=[("files", ("checkout-redesign-spec.md", changed, "text/markdown"))],
        data={"source_id": first["source_id"]},
    )
    drain(user_client)
    stats = user_client.get(f"/api/jobs/{r.json()['job']['id']}").json()["stats"]
    assert stats["updated"] == 1 and stats["created"] == 0 and stats["unchanged"] == 17


# --------------------------------------------------------------------------- TC-08
def test_tc08_deleting_file_removes_its_entities_and_orphans(user_client, app_engine):
    first = import_sample(user_client)
    drain(user_client)
    src = user_client.get(f"/api/sources/{first['source_id']}").json()
    vega = next(f for f in src["files"] if f["filename"] == "vega-architecture-decision.md")
    r = user_client.delete(f"/api/sources/{first['source_id']}/files/{vega['id']}")
    assert r.status_code == 200
    drain(user_client)
    stats = user_client.get(f"/api/jobs/{r.json()['job']['id']}").json()["stats"]
    assert stats["deleted"] == 1
    with user_session(user_client.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).where(Entity.title.like("Vega ADR%"))) == 0


def test_removing_json_garbage_collects_unreferenced_people(user_client, app_engine):
    r = user_client.post(
        "/api/ingestion/import",
        files=[
            ("files", ("one.json", b'{"work_items":[{"key":"Z-1","title":"t","assignee":"Zed Zulu"}]}', "x"))
        ],
    )
    drain(user_client)
    file_id = user_client.get(f"/api/sources/{r.json()['source_id']}").json()["files"][0]["id"]
    user_client.delete(f"/api/sources/{r.json()['source_id']}/files/{file_id}")
    drain(user_client)
    with user_session(user_client.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).select_from(Entity)) == 0  # work item and Zed both gone


# --------------------------------------------------------------------------- errors
def test_item_errors_reported_and_bad_file_does_not_delete_data(user_client, app_engine):
    first = import_sample(user_client)
    drain(user_client)
    # Corrupt northwind.json: file-level parse error → its entities must be KEPT.
    r = user_client.post(
        "/api/ingestion/import",
        files=[
            ("files", ("northwind.json", b"{broken", "application/json")),
            ("files", ("extra.json", b'{"work_items":[{"title":"no key"}]}', "application/json")),
        ],
        data={"source_id": first["source_id"]},
    )
    drain(user_client)
    job = user_client.get(f"/api/jobs/{r.json()['job']['id']}").json()
    assert job["status"] == "succeeded" and job["stats"]["partial"] is True
    errors = {e["resource"] for e in job["stats"]["item_errors"]}
    assert errors == {"northwind.json", "extra.json"}
    with user_session(user_client.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).where(Entity.entity_type == "WorkItem")) == 10


def test_cross_source_mentions_created(user_client, app_engine):
    import_sample(user_client)
    user_client.post(
        "/api/ingestion/import",
        files=[
            (
                "files",
                (
                    "retro.md",
                    b"---\ntitle: Release retro\ntype: document\n---\nThe audit APP-105 went well.",
                    "x",
                ),
            )
        ],
        data={"source_name": "Second source"},
    )
    drain(user_client)
    with user_session(user_client.user_id, app_engine) as db:
        retro = db.scalar(select(Entity).where(Entity.title == "Release retro"))
        app105 = entity(db, "APP-105")
        edge = db.scalar(
            select(Relationship).where(
                Relationship.from_entity_id == retro.id, Relationship.to_entity_id == app105.id
            )
        )
        # explicit REFERENCES from the body key (structural) — mention_scan never duplicates it
        assert edge is not None


def test_mention_scan_links_text_without_explicit_relation(user_client, app_engine):
    import_sample(user_client)
    drain(user_client)
    # A work item whose description mentions another key without any declared link.
    user_client.post(
        "/api/ingestion/import",
        files=[
            (
                "files",
                (
                    "x.json",
                    b'{"work_items":[{"key":"NEW-1","title":"Follow-up","description":"Retest after APP-105."}]}',
                    "x",
                ),
            )
        ],
        data={"source_name": "More"},
    )
    drain(user_client)
    with user_session(user_client.user_id, app_engine) as db:
        rel = db.scalar(
            select(Relationship).where(
                Relationship.from_entity_id == entity(db, "NEW-1").id,
                Relationship.to_entity_id == entity(db, "APP-105").id,
            )
        )
        assert rel.relation_type == "MENTIONS" and rel.provenance["rule"] == "mention_scan"


# --------------------------------------------------------------------------- API rules
def test_upload_validation(user_client, client_factory):
    r = user_client.post("/api/ingestion/import", files=[("files", ("x.exe", b"MZ", "x"))])
    assert r.status_code == 415
    small = client_factory(max_upload_bytes=10)
    signup_and_login(small, "small@example.com")
    r = small.post("/api/ingestion/import", files=[("files", ("x.json", b"{}" * 20, "x"))])
    assert r.status_code == 413


def test_sync_enqueue_is_idempotent_while_active(user_client):
    body = import_sample(user_client)
    r = user_client.post(f"/api/sources/{body['source_id']}/sync")
    assert r.json()["created"] is False and r.json()["job"]["id"] == body["job"]["id"]


def test_other_user_cannot_see_or_use_source(user_client, client_factory):
    body = import_sample(user_client)
    other = client_factory()
    signup_and_login(other, "intruder@example.com")
    assert other.get(f"/api/sources/{body['source_id']}").status_code == 404
    assert other.get(f"/api/jobs/{body['job']['id']}").status_code == 404
    assert other.post(f"/api/sources/{body['source_id']}/sync").status_code == 404
    r = other.post("/api/ingestion/import", files=sample_files(), data={"source_id": body["source_id"]})
    assert r.status_code == 404
    assert other.get("/api/sources").json() == {"sources": []}


def test_delete_local_source_cascades(user_client, app_engine):
    body = import_sample(user_client)
    drain(user_client)
    assert user_client.delete(f"/api/sources/{body['source_id']}").status_code == 200
    with user_session(user_client.user_id, app_engine) as db:
        non_person = db.scalar(select(func.count()).where(Entity.entity_type != "Person"))
        assert non_person == 0


# --------------------------------------------------------------------------- telemetry
def test_sync_produces_reviewable_trace(user_client, app_engine):
    body = import_sample(user_client)
    drain(user_client)
    job = user_client.get(f"/api/jobs/{body['job']['id']}").json()
    assert job["trace_id"]
    detail = user_client.get(f"/api/telemetry/traces/{job['trace_id']}").json()
    names = [s["name"] for s in detail["spans"]]
    for expected in (
        "sync.local",
        "sync.fetch",
        "sync.fetch.file",
        "sync.persist",
        "sync.upsert_entities",
        "sync.aliases",
        "sync.resolve_people",
        "sync.relationships",
        "sync.mentions",
        "sync.mirror_delete",
        "sync.gc_people",
        "sync.index",
    ):
        assert expected in names, expected
    upsert = next(s for s in detail["spans"] if s["name"] == "sync.upsert_entities")
    assert upsert["attributes"]["created"] == 18
    assert names.count("sync.fetch.file") == 6


def test_failed_job_records_error_and_trace(user_client, app_engine):
    body = import_sample(user_client)
    from app.ingest import runner

    original = runner.FETCHERS["local"]
    runner.FETCHERS["local"] = lambda *a: (_ for _ in ()).throw(RuntimeError("disk on fire"))
    try:
        drain(user_client)
    finally:
        runner.FETCHERS["local"] = original
    job = user_client.get(f"/api/jobs/{body['job']['id']}").json()
    assert job["status"] == "failed" and "disk on fire" in job["error"]
    with user_session(user_client.user_id, app_engine) as db:
        trace = db.get(TraceRow, job["trace_id"])
        assert trace.status == "error"
        failed = db.scalar(
            select(TraceSpanRow).where(
                TraceSpanRow.trace_id == trace.trace_id, TraceSpanRow.name == "sync.fetch"
            )
        )
        assert failed.status == "error"
    assert user_client.get(f"/api/sources/{body['source_id']}").json()["status"] == "error"


# --------------------------------------------------------------------------- worker
def test_worker_idle_returns_false(client):
    assert Worker(client.app.state.engine, client.app.state.settings).run_once() is False


def test_stale_running_job_requeued_by_housekeeping(user_client, app_engine, admin_engine):
    body = import_sample(user_client)
    with admin_engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE sync_jobs SET status='running', attempts=1, heartbeat_at = now() - interval '1 hour'"
            )
        )
    worker = Worker(app_engine, user_client.app.state.settings)
    assert worker.housekeeping(force=True)["requeued"] == 1
    assert worker.run_once() is True
    with user_session(user_client.user_id, app_engine) as db:
        job = db.get(SyncJob, uuid.UUID(body["job"]["id"]))
        assert job.status == "succeeded" and job.attempts == 2
