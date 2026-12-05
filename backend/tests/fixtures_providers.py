"""Realistic (trimmed) provider payloads shared by connector unit and integration tests."""

from __future__ import annotations

import httpx
import respx

CLOUD = "cloud-1"
JIRA_API = f"https://api.atlassian.com/ex/jira/{CLOUD}/rest/api/3"
DRIVE_API = "https://www.googleapis.com/drive/v3"


def adf(text: str) -> dict:
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


def jira_user(account: str, name: str, email: str | None = None) -> dict:
    u = {"accountId": account, "displayName": name}
    if email:
        u["emailAddress"] = email
    return u


PROJECT_APP = {
    "id": "10000",
    "key": "APP",
    "name": "Project Apollo",
    "projectTypeKey": "software",
    "description": "Customer portal relaunch",
    "lead": jira_user("acc-alice", "Alice Chen", "alice.chen@northwind.example"),
}


def issue(
    iid: str, key: str, summary: str, status: str = "In Progress", links: list | None = None, **fields
) -> dict:  # noqa: ANN003
    base = {
        "summary": summary,
        "description": adf(fields.pop("description", f"Description of {key}")),
        "status": {"name": status, "statusCategory": {"key": "indeterminate"}},
        "priority": {"name": "High"},
        "issuetype": {"name": "Story"},
        "labels": ["payments"],
        "assignee": jira_user("acc-david", "David Kim"),  # e-mail hidden (common in Jira Cloud)
        "reporter": jira_user("acc-alice", "Alice Chen", "alice.chen@northwind.example"),
        "created": "2026-11-01T10:00:00.000+0000",
        "updated": "2026-11-20T10:00:00.000+0000",
        "project": {"id": "10000", "key": "APP"},
        "issuelinks": links or [],
        "comment": {
            "comments": [{"author": {"displayName": "Emma Novak"}, "body": adf("Legal review pending.")}]
        },
    }
    base.update(fields)
    return {"id": iid, "key": key, "fields": base}


ISSUES_PAGE_1 = [
    issue(
        "20001",
        "APP-101",
        "Integrate payment gateway API",
        links=[
            {"type": {"name": "Blocks"}, "inwardIssue": {"key": "APP-102"}},
            {"type": {"name": "Relates"}, "outwardIssue": {"key": "APP-104"}},
        ],
    ),
    issue("20002", "APP-102", "Obtain vendor sandbox credentials", status="Blocked"),
]
ISSUES_PAGE_2 = [
    issue("20004", "APP-104", "Load test the portal", status="To Do", parent={"key": "APP-101"}),
]


def mock_jira_api(
    projects: list[dict] | None = None, page2: list[dict] | None = None
) -> dict[str, respx.Route]:
    projects = projects if projects is not None else [PROJECT_APP]
    routes = {
        "list": respx.get(f"{JIRA_API}/project/search").mock(
            return_value=httpx.Response(200, json={"values": projects, "isLast": True})
        ),
        "project": respx.get(f"{JIRA_API}/project/APP").mock(
            return_value=httpx.Response(200, json=PROJECT_APP)
        ),
    }
    pages = [
        httpx.Response(200, json={"issues": ISSUES_PAGE_1, "nextPageToken": "tok-2", "isLast": False}),
        httpx.Response(200, json={"issues": page2 if page2 is not None else ISSUES_PAGE_2, "isLast": True}),
    ]
    state = {"i": 0}

    def search(request):  # noqa: ANN001, ANN202
        resp = pages[min(state["i"], 1)]
        state["i"] = 0 if state["i"] >= 1 else state["i"] + 1
        return resp

    routes["search"] = respx.post(f"{JIRA_API}/search/jql").mock(side_effect=search)
    return routes


# ----------------------------------------------------------------------------- Drive
def drive_file(
    fid: str,
    name: str,
    mime: str = "application/vnd.google-apps.document",
    modified: str = "2026-11-20T10:00:00Z",
) -> dict:
    return {
        "id": fid,
        "name": name,
        "mimeType": mime,
        "modifiedTime": modified,
        "createdTime": "2026-11-01T10:00:00Z",
        "webViewLink": f"https://docs.google.com/document/d/{fid}/edit",
        "owners": [
            {
                "displayName": "Alice Chen",
                "emailAddress": "alice.chen@northwind.example",
                "permissionId": "p-alice",
            }
        ],
        "lastModifyingUser": {"displayName": "Alice Chen", "emailAddress": "alice.chen@northwind.example"},
        "trashed": False,
    }


DOC_ID = "1DocAAAAAAAAAAAAAAAAAAAA"
FOLDER_ID = "1FolderBBBBBBBBBBBBBBBBB"
CHILD_ID = "1ChildCCCCCCCCCCCCCCCCCC"
MISSING_ID = "1MissingDDDDDDDDDDDDDDDD"


def mock_drive_api(
    doc_text: str = "Plan mentions APP-101 and the PayBridge decision.",
    modified: str = "2026-11-20T10:00:00Z",
) -> dict[str, respx.Route]:
    doc = drive_file(DOC_ID, "Payment rollout plan", modified=modified)
    folder = drive_file(FOLDER_ID, "Apollo shared", mime="application/vnd.google-apps.folder")
    child = drive_file(CHILD_ID, "Apollo weekly meeting notes", mime="text/plain")
    return {
        "doc": respx.get(f"{DRIVE_API}/files/{DOC_ID}").mock(return_value=httpx.Response(200, json=doc)),
        "folder": respx.get(f"{DRIVE_API}/files/{FOLDER_ID}").mock(
            return_value=httpx.Response(200, json=folder)
        ),
        "missing": respx.get(f"{DRIVE_API}/files/{MISSING_ID}").mock(
            return_value=httpx.Response(404, json={})
        ),
        "children": respx.get(f"{DRIVE_API}/files").mock(
            return_value=httpx.Response(200, json={"files": [child]})
        ),
        "export": respx.get(f"{DRIVE_API}/files/{DOC_ID}/export").mock(
            return_value=httpx.Response(200, content=doc_text.encode())
        ),
        "child_media": respx.get(f"{DRIVE_API}/files/{CHILD_ID}").mock(
            return_value=httpx.Response(200, content=b"Discussed APP-102 blockers.")
        ),
    }
