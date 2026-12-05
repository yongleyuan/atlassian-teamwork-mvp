"""Indexing, hybrid search, graph and entity APIs + the Recall@5 quality gate (spec §6.2, TC-03/04)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.ai.embeddings import HashEmbedding
from app.db import user_session
from app.evaluation.retrieval import evaluate, format_report
from app.models import DocumentChunk, Entity
from tests.db.conftest import signup_and_login
from tests.db.test_ingestion import drain, import_sample


@pytest.fixture
def loaded(client):
    me = signup_and_login(client, f"{uuid.uuid4().hex[:6]}@example.com")
    client.user_id = uuid.UUID(me["id"])
    client.import_result = import_sample(client)
    drain(client)
    return client


def eid(db, key: str) -> uuid.UUID:  # noqa: ANN001
    return db.scalar(select(Entity.id).where(Entity.attributes["key"].astext == key))


# --------------------------------------------------------------------------- indexing
def test_every_entity_is_indexed_with_graph_header(loaded, app_engine):
    with user_session(loaded.user_id, app_engine) as db:
        total = db.scalar(select(func.count()).select_from(Entity))
        indexed = db.scalar(select(func.count(func.distinct(DocumentChunk.entity_id))))
        assert indexed == total  # incl. people
        chunk = db.scalar(select(DocumentChunk.content).where(DocumentChunk.entity_id == eid(db, "APP-101")))
        assert chunk.startswith("[WorkItem] Integrate payment gateway API")
        assert "Assignee: David Kim" in chunk and "Blocked by: APP-102" in chunk
        person = db.scalar(select(DocumentChunk.content).join(Entity).where(Entity.title == "David Kim"))
        assert "Assigned work:" in person and "APP-101" in person
        models = set(db.scalars(select(DocumentChunk.embedding_model)))
        assert models == {HashEmbedding(512).model_id}


def test_reimport_does_not_reindex_unchanged(loaded):
    r = loaded.post(f"/api/sources/{loaded.import_result['source_id']}/sync")
    drain(loaded)
    stats = loaded.get(f"/api/jobs/{r.json()['job']['id']}").json()["stats"]
    assert stats["indexed_entities"] == 0


def test_changed_entity_and_neighbours_reindexed(loaded, app_engine):
    from pathlib import Path

    src = Path(__file__).resolve().parents[3] / "sample_data" / "northwind" / "northwind.json"
    changed = src.read_bytes().replace(
        b'"assignee": {"name": "Farah Haddad", "email": "farah.haddad@northwind.example"},\n      "reporter": {"name": "Alice Chen", "email": "alice.chen@northwind.example"},\n      "labels": ["ux"]',
        b'"assignee": {"name": "Bob Martinez", "email": "bob.martinez@northwind.example"},\n      "reporter": {"name": "Alice Chen", "email": "alice.chen@northwind.example"},\n      "labels": ["ux"]',
    )
    assert changed != src.read_bytes()
    r = loaded.post(
        "/api/ingestion/import",
        files=[("files", ("northwind.json", changed, "application/json"))],
        data={"source_id": loaded.import_result["source_id"]},
    )
    drain(loaded)
    stats = loaded.get(f"/api/jobs/{r.json()['job']['id']}").json()["stats"]
    assert stats["updated"] == 1 and stats["indexed_entities"] >= 3  # APP-103 + Bob + Farah (+ project)
    with user_session(loaded.user_id, app_engine) as db:
        chunk = db.scalar(select(DocumentChunk.content).where(DocumentChunk.entity_id == eid(db, "APP-103")))
        assert "Assignee: Bob Martinez" in chunk


# --------------------------------------------------------------------------- search
def test_tc04_search_by_issue_key_pins_item_first(loaded):
    data = loaded.get("/api/search", params={"q": "APP-101"}).json()
    top = data["results"][0]
    assert top["key"] == "APP-101" and "key" in top["channels"]
    assert top["is_synthetic"] is True and top["source_type"] == "local"
    assert data["trace_id"]


def test_search_api_integration(loaded):
    results = loaded.get("/api/search", params={"q": "API integration"}).json()["results"]
    titles = [r["title"] for r in results[:3]]
    assert "API Integration Plan" in titles
    hit = next(r for r in results if r["title"] == "API Integration Plan")
    assert hit["snippet"] and set(hit["channels"]) <= {"keyword", "vector", "key"}


def test_search_filters(loaded):
    only_docs = loaded.get("/api/search", params={"q": "payment", "type": "Document"}).json()["results"]
    assert only_docs and {r["entity_type"] for r in only_docs} == {"Document"}
    orion = loaded.get("/api/search", params={"q": "data", "project": "ORI"}).json()["results"]
    assert orion and all((r["key"] or "").startswith("ORI") or r["entity_type"] != "WorkItem" for r in orion)
    assert loaded.get("/api/search", params={"q": "x", "type": "Spaceship"}).status_code == 422


def test_search_trace_records_each_channel(loaded):
    trace_id = loaded.get("/api/search", params={"q": "load testing"}).json()["trace_id"]
    detail = loaded.get(f"/api/telemetry/traces/{trace_id}").json()
    names = {s["name"] for s in detail["spans"]}
    assert {"search.query", "search.keyword", "search.vector", "search.key_lookup", "search.fuse"} <= names
    fuse = next(s for s in detail["spans"] if s["name"] == "search.fuse")
    assert fuse["attributes"]["returned"] > 0 and fuse["attributes"]["top"]


def test_search_never_returns_other_users_data(loaded, client_factory):
    other = client_factory()
    signup_and_login(other, "searcher@example.com")
    assert other.get("/api/search", params={"q": "PayBridge"}).json()["results"] == []
    assert other.get("/api/search", params={"q": "APP-101"}).json()["results"] == []


def test_cjk_query_uses_fallback(loaded):
    loaded.post(
        "/api/ingestion/import",
        files=[
            (
                "files",
                ("cn.md", "---\ntitle: 数据保留政策\n---\n原始事件保留九十天。".encode(), "text/markdown"),
            )
        ],
        data={"source_name": "中文"},
    )
    drain(loaded)
    results = loaded.get("/api/search", params={"q": "保留"}).json()["results"]
    assert results and results[0]["title"] == "数据保留政策"


# --------------------------------------------------------------------------- graph & entities
def test_tc03_project_graph(loaded, app_engine):
    with user_session(loaded.user_id, app_engine) as db:
        apollo = db.scalar(select(Entity.id).where(Entity.external_id == "project:APP"))
    g = loaded.get("/api/graph", params={"entity_id": str(apollo), "depth": 1}).json()
    titles = {n["title"] for n in g["nodes"]}
    assert {"Integrate payment gateway API", "API Integration Plan", "Alice Chen"} <= titles
    assert all(e["from"] in {n["id"] for n in g["nodes"]} for e in g["edges"])
    g2 = loaded.get("/api/graph", params={"entity_id": str(apollo), "depth": 2}).json()
    assert len(g2["nodes"]) > len(g["nodes"])  # 2 hops reach assignees of tasks etc.


def test_entity_detail_and_list(loaded, app_engine):
    with user_session(loaded.user_id, app_engine) as db:
        app101 = eid(db, "APP-101")
    d = loaded.get(f"/api/entities/{app101}").json()
    assert d["title"] == "Integrate payment gateway API" and d["chunk_count"] >= 1
    rels = {(r["direction"], r["relation_type"], r["entity"]["title"]) for r in d["relationships"]}
    assert ("incoming", "BLOCKS", "Obtain vendor sandbox credentials") in rels
    assert ("outgoing", "ASSIGNED_TO", "David Kim") in rels
    listing = loaded.get("/api/entities", params={"type": "WorkItem", "q": "APP-10"}).json()
    assert listing["total"] == 5
    assert loaded.get(f"/api/entities/{uuid.uuid4()}").status_code == 404


def test_other_user_cannot_open_entity_or_graph(loaded, client_factory, app_engine):
    with user_session(loaded.user_id, app_engine) as db:
        app101 = eid(db, "APP-101")
    other = client_factory()
    signup_and_login(other, "peeker@example.com")
    assert other.get(f"/api/entities/{app101}").status_code == 404
    assert other.get("/api/graph", params={"entity_id": str(app101)}).status_code == 404


def test_overview_counts(loaded):
    o = loaded.get("/api/stats/overview").json()
    assert o["entity_counts"] == {"Person": 6, "Project": 3, "WorkItem": 10, "Document": 4, "Meeting": 1}
    assert o["relationships"] > 20 and o["chunks"] >= 24 and o["sources"][0]["is_synthetic"]


# --------------------------------------------------------------------------- quality gate
def test_recall_at_5_meets_target(loaded, app_engine):
    with user_session(loaded.user_id, app_engine) as db:
        report = evaluate(db, loaded.user_id, HashEmbedding(512))
    print("\n" + format_report(report))
    assert report["mean_recall"] >= 0.8, format_report(report)
