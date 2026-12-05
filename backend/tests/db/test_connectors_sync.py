"""Jira & Drive connectors end-to-end with mocked provider APIs (spec §4.2, §10.3, §10.8)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import func, select, update

from app.db import user_session
from app.models import Entity, OAuthConnection, Relationship
from tests.db.conftest import signup_and_login
from tests.db.test_ingestion import drain
from tests.db.test_oauth_flow import OAUTH, callback, mock_google, mock_jira, start
from tests.fixtures_providers import (
    CHILD_ID,
    DOC_ID,
    FOLDER_ID,
    JIRA_API,
    MISSING_ID,
    mock_drive_api,
    mock_jira_api,
)


@pytest.fixture
def connected(client_factory):
    """A signed-in client with Jira (site cloud-1) and Google connected."""
    c = client_factory(**OAUTH)
    me = signup_and_login(c, f"{uuid.uuid4().hex[:6]}@example.com")
    c.user_id = uuid.UUID(me["id"])
    with respx.mock:
        mock_jira()
        callback(c, code="C", state=start(c, "jira"))
        mock_google()
        callback(c, "google", code="C", state=start(c, "google"))
    sources = c.get("/api/sources").json()["sources"]
    c.jira_source = next(
        s["id"] for s in sources if s["source_type"] == "jira" and s["config"]["cloud_id"] == "cloud-1"
    )
    c.drive_source = next(s["id"] for s in sources if s["source_type"] == "google_drive")
    return c


def by_key(db, key: str) -> Entity:  # noqa: ANN001
    return db.scalar(select(Entity).where(Entity.attributes["key"].astext == key))


# --------------------------------------------------------------------------- Jira
@respx.mock
def test_list_jira_projects(connected):
    mock_jira_api()
    data = connected.get(f"/api/sources/{connected.jira_source}/jira/projects").json()
    assert data["projects"] == [{"id": "10000", "key": "APP", "name": "Project Apollo", "selected": False}]


@respx.mock
def test_jira_selection_verifies_keys_and_sync_builds_graph(connected, app_engine):
    mock_jira_api()
    r = connected.put(
        f"/api/sources/{connected.jira_source}/resources",
        json={"jira_project_keys": ["APP", "SECRET", "bad key"]},
    )
    body = r.json()
    assert body["selected"] == ["APP"] and {x["id"] for x in body["rejected"]} == {"SECRET", "bad key"}
    assert body["job"]["status"] == "queued"

    drain(connected)
    job = connected.get(f"/api/jobs/{body['job']['id']}").json()
    assert job["status"] == "succeeded", job["error"]
    assert job["stats"]["entity_counts"] == {"Project": 1, "WorkItem": 3}

    with user_session(connected.user_id, app_engine) as db:
        app101, app102, app104 = by_key(db, "APP-101"), by_key(db, "APP-102"), by_key(db, "APP-104")
        edges = {
            (r.relation_type, r.from_entity_id, r.to_entity_id) for r in db.scalars(select(Relationship))
        }
        assert ("BLOCKS", app102.id, app101.id) in edges
        assert ("RELATED_TO", app101.id, app104.id) in edges
        assert ("BELONGS_TO", app104.id, app101.id) in edges  # parent
        david = db.scalar(select(Entity).where(Entity.title == "David Kim"))
        assert ("ASSIGNED_TO", app101.id, david.id) in edges
        assert app101.source_url == "https://acme.atlassian.net/browse/APP-101"

    # telemetry: per-project span with page events
    detail = connected.get(f"/api/telemetry/traces/{job['trace_id']}").json()
    proj = next(s for s in detail["spans"] if s["name"] == "jira.fetch_project")
    assert proj["attributes"]["issues"] == 3 and len(proj["events"]) == 2
    assert any(s["name"] == "oauth.token.get" for s in detail["spans"])


@respx.mock
def test_jira_deselect_removes_data_and_stops_fetching(connected, app_engine):
    routes = mock_jira_api()
    connected.put(f"/api/sources/{connected.jira_source}/resources", json={"jira_project_keys": ["APP"]})
    drain(connected)
    r = connected.put(f"/api/sources/{connected.jira_source}/resources", json={"jira_project_keys": []})
    assert r.json()["removed"] == ["APP"]
    with user_session(connected.user_id, app_engine) as db:
        assert (
            db.scalar(select(func.count()).where(Entity.source_id == uuid.UUID(connected.jira_source))) == 0
        )
    calls = routes["search"].call_count
    drain(connected)
    assert routes["search"].call_count == calls  # nothing selected → no issue reads


@respx.mock
def test_jira_project_failure_keeps_existing_data(connected, app_engine):
    mock_jira_api()
    connected.put(f"/api/sources/{connected.jira_source}/resources", json={"jira_project_keys": ["APP"]})
    drain(connected)
    respx.post(f"{JIRA_API}/search/jql").mock(return_value=httpx.Response(403))
    r = connected.post(f"/api/sources/{connected.jira_source}/sync")
    drain(connected)
    job = connected.get(f"/api/jobs/{r.json()['job']['id']}").json()
    assert job["status"] == "succeeded" and job["stats"]["partial"] is True
    with user_session(connected.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).where(Entity.entity_type == "WorkItem")) == 3


@respx.mock
def test_jira_sync_requires_reauth_when_refresh_revoked(connected, app_engine):
    mock_jira_api()
    connected.put(f"/api/sources/{connected.jira_source}/resources", json={"jira_project_keys": ["APP"]})
    with user_session(connected.user_id, app_engine) as db:
        db.execute(
            update(OAuthConnection)
            .where(OAuthConnection.provider == "jira")
            .values(access_expires_at=datetime.now(UTC) - timedelta(hours=1))
        )
    respx.post("https://auth.atlassian.com/oauth/token").mock(
        return_value=httpx.Response(403, json={"error": "invalid_grant"})
    )
    drain(connected)
    job = connected.get(f"/api/sources/{connected.jira_source}").json()["last_job"]
    assert job["status"] == "failed" and "Re-authorisation required" in job["error"]


# --------------------------------------------------------------------------- Drive
@respx.mock
def test_drive_selection_rejects_unpicked_files(connected):
    mock_drive_api()
    r = connected.put(
        f"/api/sources/{connected.drive_source}/resources",
        json={"drive_file_ids": [DOC_ID, FOLDER_ID, MISSING_ID]},
    )
    body = r.json()
    assert sorted(body["selected"]) == sorted([DOC_ID, FOLDER_ID])
    assert body["rejected"][0]["id"] == MISSING_ID
    src = connected.get(f"/api/sources/{connected.drive_source}").json()
    types = {x["external_id"]: x["resource_type"] for x in src["selected_resources"]}
    assert types == {DOC_ID: "drive_file", FOLDER_ID: "drive_folder"}


@respx.mock
def test_drive_sync_files_and_folder_children(connected, app_engine):
    routes = mock_drive_api()
    connected.put(
        f"/api/sources/{connected.drive_source}/resources", json={"drive_file_ids": [DOC_ID, FOLDER_ID]}
    )
    drain(connected)
    job = connected.get(f"/api/sources/{connected.drive_source}").json()["last_job"]
    assert job["status"] == "succeeded", job["error"]
    assert job["stats"]["entity_counts"] == {"Document": 1, "Meeting": 1}
    assert job["stats"]["downloaded"] == 2
    with user_session(connected.user_id, app_engine) as db:
        doc = db.scalar(select(Entity).where(Entity.external_id == f"drive:{DOC_ID}"))
        assert "PayBridge" in doc.content and doc.resource_key == DOC_ID
        child = db.scalar(select(Entity).where(Entity.external_id == f"drive:{CHILD_ID}"))
        assert child.entity_type == "Meeting" and child.resource_key == FOLDER_ID
        assert child.attributes["folder"] == "Apollo shared"
        alice = db.scalar(select(Entity).where(Entity.title == "Alice Chen"))
        assert db.scalar(
            select(func.count()).where(
                Relationship.from_entity_id == doc.id,
                Relationship.to_entity_id == alice.id,
                Relationship.relation_type == "OWNED_BY",
            )
        )
    assert routes["export"].call_count == 1


@respx.mock
def test_drive_unchanged_files_not_downloaded_again(connected):
    routes = mock_drive_api()
    connected.put(f"/api/sources/{connected.drive_source}/resources", json={"drive_file_ids": [DOC_ID]})
    drain(connected)
    r = connected.post(f"/api/sources/{connected.drive_source}/sync")
    drain(connected)
    stats = connected.get(f"/api/jobs/{r.json()['job']['id']}").json()["stats"]
    assert stats["reused"] == 1 and stats["downloaded"] == 0 and stats["unchanged"] == 1
    assert routes["export"].call_count == 1


@respx.mock
def test_drive_file_access_lost_reports_error_and_keeps_data(connected, app_engine):
    mock_drive_api()
    connected.put(f"/api/sources/{connected.drive_source}/resources", json={"drive_file_ids": [DOC_ID]})
    drain(connected)
    respx.get(f"https://www.googleapis.com/drive/v3/files/{DOC_ID}").mock(return_value=httpx.Response(404))
    r = connected.post(f"/api/sources/{connected.drive_source}/sync")
    drain(connected)
    job = connected.get(f"/api/jobs/{r.json()['job']['id']}").json()
    assert job["stats"]["partial"] is True and job["stats"]["item_errors"][0]["resource"] == DOC_ID
    with user_session(connected.user_id, app_engine) as db:
        assert db.scalar(select(func.count()).where(Entity.external_id == f"drive:{DOC_ID}")) == 1


@respx.mock
def test_cross_source_mention_drive_doc_to_jira_issue(connected, app_engine):
    mock_jira_api()
    mock_drive_api(doc_text="Rollout depends on APP-101 being merged.")
    connected.put(f"/api/sources/{connected.jira_source}/resources", json={"jira_project_keys": ["APP"]})
    connected.put(f"/api/sources/{connected.drive_source}/resources", json={"drive_file_ids": [DOC_ID]})
    drain(connected)
    with user_session(connected.user_id, app_engine) as db:
        doc = db.scalar(select(Entity).where(Entity.external_id == f"drive:{DOC_ID}"))
        rel = db.scalar(
            select(Relationship).where(
                Relationship.from_entity_id == doc.id, Relationship.to_entity_id == by_key(db, "APP-101").id
            )
        )
        assert rel.relation_type == "MENTIONS"


def test_selection_rules(connected, client_factory):
    # local sources have no provider resources
    r = connected.post("/api/ingestion/import", files=[("files", ("a.md", b"# A", "text/markdown"))])
    local_id = r.json()["source_id"]
    assert connected.put(f"/api/sources/{local_id}/resources", json={"drive_file_ids": []}).status_code == 409
    # wrong payload for source type
    assert connected.put(f"/api/sources/{connected.jira_source}/resources", json={}).status_code == 422
    # another user cannot select on my source
    other = client_factory(**OAUTH)
    signup_and_login(other, "other-sel@example.com")
    assert (
        other.put(
            f"/api/sources/{connected.jira_source}/resources", json={"jira_project_keys": []}
        ).status_code
        == 404
    )
