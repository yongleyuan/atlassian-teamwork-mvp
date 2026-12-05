"""Jira Cloud connector (read-only, OAuth 2.0 3LO).

API base for 3LO apps: ``https://api.atlassian.com/ex/jira/{cloudId}/rest/api/3``.
Endpoints used (all GET/POST *read* calls):

* ``GET  /project/search``        — projects the user can browse (for selection UI)
* ``GET  /project/{key}``          — project details incl. lead
* ``POST /search/jql``             — issues of a selected project, token-paginated

Mapping (spec §5.3): Project → ``Project``, issue → ``WorkItem``; assignee →
``ASSIGNED_TO``, reporter → ``CREATED_BY``, project lead → ``OWNED_BY``,
parent → ``BELONGS_TO``, "Blocks" links → ``BLOCKS``, other links → ``RELATED_TO``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import httpx

from app.connectors.http import ItemNotAccessible, ItemNotFound, request_with_retry
from app.ingest.text import adf_to_text, normalize_whitespace
from app.ingest.types import FetchResult, ItemError, LinkRef, NormalizedRecord, PersonRef
from app.integrations.providers import ProviderError
from app.telemetry.tracing import span

API_ROOT = "https://api.atlassian.com/ex/jira/{cloud_id}/rest/api/3"
ISSUE_FIELDS = [
    "summary",
    "description",
    "status",
    "priority",
    "issuetype",
    "labels",
    "assignee",
    "reporter",
    "created",
    "updated",
    "duedate",
    "resolution",
    "parent",
    "issuelinks",
    "project",
    "comment",
]
PAGE_SIZE = 100
MAX_COMMENTS = 20
MAX_ISSUES_PER_PROJECT = 5000


class JiraClient:
    def __init__(
        self, http: httpx.Client, token: str, cloud_id: str, sleep: Callable[[float], None] | None = None
    ) -> None:
        self.http, self.token = http, token
        self.base = API_ROOT.format(cloud_id=cloud_id)
        self._sleep_kw = {"sleep": sleep} if sleep else {}

    def _get(self, path: str, params: dict | None = None, name: str = "jira.http") -> Any:
        return request_with_retry(
            self.http,
            "GET",
            self.base + path,
            token=self.token,
            params=params,
            span_name=name,
            **self._sleep_kw,
        ).json()

    def list_projects(self) -> list[dict]:
        projects, start = [], 0
        while True:
            page = self._get(
                "/project/search",
                {"startAt": start, "maxResults": 50, "orderBy": "key"},
                "jira.list_projects",
            )
            projects.extend(page.get("values", []))
            if page.get("isLast", True) or not page.get("values"):
                return projects
            start += len(page["values"])

    def get_project(self, key: str) -> dict:
        return self._get(f"/project/{key}", {"expand": "description,lead"}, "jira.get_project")

    def search_issues(self, jql: str) -> Iterator[list[dict]]:
        token: str | None = None
        while True:
            body: dict[str, Any] = {"jql": jql, "fields": ISSUE_FIELDS, "maxResults": PAGE_SIZE}
            if token:
                body["nextPageToken"] = token
            page = request_with_retry(
                self.http,
                "POST",
                self.base + "/search/jql",
                token=self.token,
                json=body,
                span_name="jira.search_page",
                **self._sleep_kw,
            ).json()
            yield page.get("issues", [])
            token = page.get("nextPageToken")
            if page.get("isLast", True) or not token:
                return


# --------------------------------------------------------------------------- mapping
def jira_person(user: dict | None) -> PersonRef | None:
    if not user or not user.get("accountId"):
        return None
    return PersonRef(
        display_name=user.get("displayName", ""),
        email=(user.get("emailAddress") or "").lower() or None,  # often hidden by privacy settings
        account_type="jira_account",
        account_id=user["accountId"],
    )


def project_record(project: dict, site_url: str) -> NormalizedRecord:
    key = project["key"]
    lead = jira_person(project.get("lead"))
    return NormalizedRecord(
        external_id=f"project:{project['id']}",
        entity_type="Project",
        title=project.get("name") or key,
        content=normalize_whitespace(adf_to_text(project.get("description")) or ""),
        source_url=f"{site_url.rstrip('/')}/browse/{key}" if site_url else "",
        resource_key=key,
        attributes={"key": key, "project_type": project.get("projectTypeKey", "")},
        aliases=[("project_key", key), ("jira_project", str(project["id"]))],
        people=[("OWNED_BY", lead)] if lead else [],
    )


def issue_record(issue: dict, site_url: str, resource_key: str) -> NormalizedRecord:
    f = issue.get("fields", {})
    key = issue["key"]
    description = adf_to_text(f.get("description"))
    comments = (f.get("comment") or {}).get("comments", [])[-MAX_COMMENTS:]
    comment_text = "\n".join(
        f"Comment by {(c.get('author') or {}).get('displayName', 'unknown')}: {adf_to_text(c.get('body')).strip()}"
        for c in comments
    )
    content = normalize_whitespace(description + ("\n\n" + comment_text if comment_text else ""))

    status = f.get("status") or {}
    attrs: dict[str, Any] = {
        "key": key,
        "status": status.get("name", ""),
        "status_category": (status.get("statusCategory") or {}).get("key", ""),
        "priority": (f.get("priority") or {}).get("name", ""),
        "type": (f.get("issuetype") or {}).get("name", ""),
        "labels": f.get("labels") or [],
        "created": f.get("created"),
        "updated": f.get("updated"),
        "due_date": f.get("duedate"),
        "resolution": (f.get("resolution") or {}).get("name"),
        "project_key": (f.get("project") or {}).get("key", resource_key),
        "comment_count": len((f.get("comment") or {}).get("comments", [])),
    }
    attrs = {k: v for k, v in attrs.items() if v not in (None, "", [])}

    people = []
    for rel, field in (("ASSIGNED_TO", "assignee"), ("CREATED_BY", "reporter")):
        ref = jira_person(f.get(field))
        if ref:
            people.append((rel, ref))

    links = [LinkRef("BELONGS_TO", attrs["project_key"], alias_type="project_key")]
    if f.get("parent", {}).get("key"):
        links.append(
            LinkRef("BELONGS_TO", f["parent"]["key"], alias_type="issue_key", provenance={"field": "parent"})
        )
    for link in f.get("issuelinks") or []:
        link_type = (link.get("type") or {}).get("name", "")
        is_blocks = link_type.lower() == "blocks"
        if link.get("outwardIssue"):
            other = link["outwardIssue"]["key"]
            rel = "BLOCKS" if is_blocks else "RELATED_TO"
            links.append(LinkRef(rel, other, alias_type="issue_key", provenance={"link_type": link_type}))
        elif link.get("inwardIssue"):
            other = link["inwardIssue"]["key"]
            if is_blocks:  # other blocks this
                links.append(
                    LinkRef(
                        "BLOCKS",
                        other,
                        alias_type="issue_key",
                        reverse=True,
                        provenance={"link_type": link_type},
                    )
                )
            else:
                links.append(
                    LinkRef("RELATED_TO", other, alias_type="issue_key", provenance={"link_type": link_type})
                )

    return NormalizedRecord(
        external_id=f"issue:{issue['id']}",
        entity_type="WorkItem",
        title=f.get("summary") or key,
        content=content,
        source_url=f"{site_url.rstrip('/')}/browse/{key}" if site_url else "",
        resource_key=resource_key,
        attributes=attrs,
        aliases=[("issue_key", key)],
        people=people,
        links=links,
    )


def fetch_project(
    client: JiraClient, key: str, site_url: str, on_page: Callable[[int], None]
) -> list[NormalizedRecord]:
    records = [project_record(client.get_project(key), site_url)]
    count = 0
    for issues in client.search_issues(f'project = "{key}" ORDER BY key ASC'):
        for issue in issues:
            records.append(issue_record(issue, site_url, key))
        count += len(issues)
        on_page(count)
        if count >= MAX_ISSUES_PER_PROJECT:
            raise ProviderError(f"project {key} exceeds {MAX_ISSUES_PER_PROJECT} issues (MVP limit)")
    return records


# --------------------------------------------------------------------------- runner integration
def fetch_jira(ctx, source, resources):  # noqa: ANN001, ANN201
    """Fetcher for ``jira`` sources: every selected project, fully paginated."""
    from app.services.oauth import get_access_token

    token = get_access_token(
        ctx.engine, ctx.settings, ctx.http, ctx.cipher, ctx.user_id, source.connection_id
    )
    cloud_id = source.config.get("cloud_id", "")
    site_url = source.config.get("site_url", "")
    client = JiraClient(ctx.http, token, cloud_id)
    result = FetchResult()
    selected = {r.external_id for r in resources if r.resource_type == "jira_project"}
    for key in sorted(selected):
        with span("jira.fetch_project", project=key) as sp:

            def on_page(n: int, _sp=sp, _key=key) -> None:  # noqa: ANN001
                _sp.event("page", issues=n)
                ctx.heartbeat(stage="fetch", project=_key, issues=n)

            try:
                records = fetch_project(client, key, site_url, on_page)
            except (ItemNotFound, ItemNotAccessible) as exc:
                result.errors.append(ItemError(key, key, f"project unavailable: {exc}"))
                sp.fail(str(exc))
                continue
            except ProviderError as exc:
                if "401" in str(exc):
                    raise
                result.errors.append(ItemError(key, key, str(exc)))
                sp.fail(str(exc))
                continue
            result.records.extend(records)
            result.complete_resources.add(key)
            sp.set(issues=len(records) - 1)
    result.stats["projects"] = len(result.complete_resources)
    return result, selected
