"""Unit tests: provider HTTP helper, Jira and Drive clients and mappings (mocked HTTP)."""

from __future__ import annotations

import io

import httpx
import pytest
import respx

from app.connectors import drive as dr
from app.connectors import jira as jr
from app.connectors.http import ItemNotAccessible, ItemNotFound, request_with_retry
from app.integrations.providers import ProviderError
from tests.fixtures_providers import (
    CHILD_ID,
    CLOUD,
    DOC_ID,
    DRIVE_API,
    ISSUES_PAGE_1,
    ISSUES_PAGE_2,
    JIRA_API,
    PROJECT_APP,
    drive_file,
    mock_drive_api,
    mock_jira_api,
)

NO_SLEEP = lambda s: None  # noqa: E731
URL = "https://api.example.test/thing"


# --------------------------------------------------------------------------- HTTP helper
@respx.mock
def test_retry_after_429_then_success():
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "2"}), httpx.Response(200, json={"ok": 1})]
    )
    delays = []
    with httpx.Client() as c:
        r = request_with_retry(c, "GET", URL, token="t", sleep=delays.append)
    assert r.json() == {"ok": 1} and route.call_count == 2 and delays == [2.0]
    assert route.calls[0].request.headers["Authorization"] == "Bearer t"


@respx.mock
def test_5xx_retries_exhausted():
    respx.get(URL).mock(return_value=httpx.Response(503))
    with httpx.Client() as c, pytest.raises(ProviderError, match="503 after 4 attempts"):
        request_with_retry(c, "GET", URL, token="t", sleep=NO_SLEEP)


@respx.mock
@pytest.mark.parametrize("code, exc", [(404, ItemNotFound), (403, ItemNotAccessible), (401, ProviderError)])
def test_error_mapping(code, exc):
    respx.get(URL).mock(return_value=httpx.Response(code, text="secret body"))
    with httpx.Client() as c, pytest.raises(exc) as info:
        request_with_retry(c, "GET", URL, token="t", sleep=NO_SLEEP)
    assert "secret body" not in str(info.value)


@respx.mock
def test_network_error_retried():
    respx.get(URL).mock(side_effect=[httpx.ConnectError("x"), httpx.Response(200, json={})])
    with httpx.Client() as c:
        assert request_with_retry(c, "GET", URL, token="t", sleep=NO_SLEEP).status_code == 200


@respx.mock
def test_max_bytes_enforced():
    respx.get(URL).mock(return_value=httpx.Response(200, content=b"x" * 100))
    with httpx.Client() as c, pytest.raises(ItemNotAccessible):
        request_with_retry(c, "GET", URL, token="t", max_bytes=10, sleep=NO_SLEEP)


# --------------------------------------------------------------------------- Jira
def test_issue_mapping():
    rec = jr.issue_record(ISSUES_PAGE_1[0], "https://acme.atlassian.net", "APP")
    assert rec.external_id == "issue:20001" and rec.entity_type == "WorkItem"
    assert rec.source_url == "https://acme.atlassian.net/browse/APP-101"
    assert rec.attributes["status"] == "In Progress" and rec.attributes["status_category"] == "indeterminate"
    assert rec.attributes["project_key"] == "APP" and rec.attributes["comment_count"] == 1
    assert (
        "Description of APP-101" in rec.content
        and "Comment by Emma Novak: Legal review pending." in rec.content
    )
    links = {(lk.relation_type, lk.target, lk.reverse) for lk in rec.links}
    assert ("BLOCKS", "APP-102", True) in links  # inward "is blocked by" → APP-102 BLOCKS APP-101
    assert ("RELATED_TO", "APP-104", False) in links
    assert ("BELONGS_TO", "APP", False) in links
    roles = {r: p for r, p in rec.people}
    assert roles["ASSIGNED_TO"].account_id == "acc-david" and roles["ASSIGNED_TO"].email is None
    assert roles["CREATED_BY"].email == "alice.chen@northwind.example"


def test_issue_parent_becomes_belongs_to():
    rec = jr.issue_record(ISSUES_PAGE_2[0], "", "APP")
    assert ("BELONGS_TO", "APP-101") in {(lk.relation_type, lk.target) for lk in rec.links}
    assert rec.source_url == ""


def test_project_mapping():
    rec = jr.project_record(PROJECT_APP, "https://acme.atlassian.net/")
    assert rec.external_id == "project:10000" and ("project_key", "APP") in rec.aliases
    assert rec.people[0][0] == "OWNED_BY" and rec.people[0][1].account_type == "jira_account"


def test_jira_person_requires_account():
    assert jr.jira_person({"displayName": "x"}) is None and jr.jira_person(None) is None


@respx.mock
def test_jira_client_paginates_search_and_projects():
    routes = mock_jira_api()
    client = jr.JiraClient(httpx.Client(), "tok", CLOUD, sleep=NO_SLEEP)
    pages = list(client.search_issues('project = "APP"'))
    assert [len(p) for p in pages] == [2, 1]
    second_body = routes["search"].calls[1].request.content
    assert b"tok-2" in second_body  # nextPageToken forwarded
    assert [p["key"] for p in client.list_projects()] == ["APP"]


@respx.mock
def test_project_search_multiple_pages():
    respx.get(f"{JIRA_API}/project/search").mock(
        side_effect=[
            httpx.Response(200, json={"values": [{"key": "A"}], "isLast": False}),
            httpx.Response(200, json={"values": [{"key": "B"}], "isLast": True}),
        ]
    )
    client = jr.JiraClient(httpx.Client(), "tok", CLOUD, sleep=NO_SLEEP)
    assert [p["key"] for p in client.list_projects()] == ["A", "B"]


# --------------------------------------------------------------------------- Drive
def test_file_record_mapping_and_meeting_detection():
    rec = dr.file_record(
        drive_file("1abcdefghijkl", "Q4 planning meeting notes"), "text", "1abcdefghijkl", "Shared"
    )
    assert rec.entity_type == "Meeting" and rec.external_id == "drive:1abcdefghijkl"
    assert ("drive_file", "1abcdefghijkl") in rec.aliases
    assert rec.attributes["folder"] == "Shared" and rec.attributes["mime_type"].endswith("document")
    owner = rec.people[0][1]
    assert owner.email == "alice.chen@northwind.example" and owner.account_type == "google_user"
    assert dr.file_record(drive_file("1abcdefghijkl", "Budget"), "", "x").entity_type == "Document"


@respx.mock
def test_extract_google_doc_via_export():
    mock_drive_api(doc_text="hello export")
    client = dr.DriveClient(httpx.Client(), "tok", 10_000, sleep=NO_SLEEP)
    assert client.extract_text(drive_file(DOC_ID, "x")) == "hello export"


@respx.mock
def test_extract_plain_text_download():
    mock_drive_api()
    client = dr.DriveClient(httpx.Client(), "tok", 10_000, sleep=NO_SLEEP)
    assert "APP-102" in client.extract_text(drive_file(CHILD_ID, "n", mime="text/plain"))


def test_binary_files_are_metadata_only():
    client = dr.DriveClient(httpx.Client(), "tok", 10_000, sleep=NO_SLEEP)
    assert client.extract_text(drive_file("1abcdefghijkl", "pic.png", mime="image/png")) == ""


def test_docx_extraction():
    from docx import Document

    buf = io.BytesIO()
    d = Document()
    d.add_paragraph("Decision: choose PayBridge.")
    d.save(buf)
    assert "PayBridge" in dr.docx_text(buf.getvalue())


def test_pdf_extraction_handles_textless_pdf():
    from pypdf import PdfWriter

    buf = io.BytesIO()
    w = PdfWriter()
    w.add_blank_page(width=200, height=200)
    w.write(buf)
    assert dr.pdf_text(buf.getvalue()).strip() == ""


def test_invalid_drive_id_rejected_without_http():
    client = dr.DriveClient(httpx.Client(), "tok", 10_000)
    with pytest.raises(ItemNotFound):
        client.get_file("../../etc")


@respx.mock
def test_list_children_paginates():
    respx.get(f"{DRIVE_API}/files").mock(
        side_effect=[
            httpx.Response(200, json={"files": [{"id": "a"}], "nextPageToken": "p2"}),
            httpx.Response(200, json={"files": [{"id": "b"}]}),
        ]
    )
    client = dr.DriveClient(httpx.Client(), "tok", 10_000, sleep=NO_SLEEP)
    assert [f["id"] for f in client.list_children("1FolderBBBBBBBBBBBBBBBBB")] == ["a", "b"]
