"""Local file import: JSON / CSV / Markdown → NormalizedRecords.

This is the offline development & demo channel required by spec §4.2 /
§4.4. Formats are documented in ``docs/data-formats.md``. Parsing is pure
(no I/O) so it is fully unit-testable; per-item problems are collected as
:class:`ItemError` instead of failing the whole file.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable
from typing import Any

from app.ingest.text import find_issue_keys, normalize_whitespace
from app.ingest.types import FetchResult, ItemError, LinkRef, NormalizedRecord, PersonRef

SUPPORTED_EXTENSIONS = {".json", ".csv", ".md", ".markdown", ".txt"}
MEETING_HINT = re.compile(r"(meeting|minutes|stand-?up|retro|sync|会议|纪要)", re.IGNORECASE)


class FileFormatError(ValueError):
    pass


def extension(filename: str) -> str:
    match = re.search(r"(\.[A-Za-z0-9]+)$", filename or "")
    return match.group(1).lower() if match else ""


# --------------------------------------------------------------------------- helpers
def person_from(value: Any) -> PersonRef | None:
    """Accept ``"alice@x.com"``, ``"Alice Chen"`` or ``{"name": .., "email": ..}``."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        value = value.strip()
        angle = re.match(r"^(.*?)\s*<([^<>\s]+@[^<>\s]+)>$", value)
        if angle:  # "Alice Chen <alice@x.com>"
            return PersonRef(
                display_name=angle.group(1).strip(), email=angle.group(2).lower(), account_type="local"
            )
        if "@" in value and " " not in value:
            return PersonRef(display_name=value.split("@")[0], email=value.lower(), account_type="local")
        return PersonRef(display_name=value, account_type="local")
    if isinstance(value, dict):
        email = (value.get("email") or "").strip().lower() or None
        name = (value.get("name") or value.get("display_name") or "").strip()
        ref = PersonRef(
            display_name=name or (email.split("@")[0] if email else ""), email=email, account_type="local"
        )
        return None if ref.is_empty() else ref
    return None


def _list(value: Any) -> list[str]:
    if value is None or value == "":
        return []
    if isinstance(value, str):
        return [v.strip() for v in re.split(r"[;,]", value) if v.strip()]
    if isinstance(value, Iterable):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value)]


def _project_link(project: str | None) -> list[LinkRef]:
    return [LinkRef("BELONGS_TO", project.strip(), alias_type="project_key")] if project else []


# --------------------------------------------------------------------------- record builders
def project_record(item: dict, resource: str) -> NormalizedRecord:
    key = str(item.get("key") or "").strip()
    if not key:
        raise FileFormatError("project needs a 'key'")
    lead = person_from(item.get("lead"))
    return NormalizedRecord(
        external_id=f"project:{key}",
        entity_type="Project",
        title=item.get("name") or key,
        content=normalize_whitespace(item.get("description", "")),
        source_url=item.get("url", ""),
        resource_key=resource,
        attributes={"key": key, **({"status": item["status"]} if item.get("status") else {})},
        aliases=[("project_key", key)],
        people=[("OWNED_BY", lead)] if lead else [],
    )


def work_item_record(item: dict, resource: str) -> NormalizedRecord:
    key = str(item.get("key") or "").strip()
    if not key:
        raise FileFormatError("work item needs a 'key'")
    people: list[tuple[str, PersonRef]] = []
    assignee = person_from(item.get("assignee") or _named(item, "assignee"))
    reporter = person_from(item.get("reporter") or _named(item, "reporter"))
    if assignee:
        people.append(("ASSIGNED_TO", assignee))
    if reporter:
        people.append(("CREATED_BY", reporter))
    links = _project_link(item.get("project"))
    links += [LinkRef("BLOCKS", k, alias_type="issue_key") for k in _list(item.get("blocks"))]
    links += [
        LinkRef("BLOCKS", k, alias_type="issue_key", reverse=True) for k in _list(item.get("blocked_by"))
    ]
    links += [LinkRef("RELATED_TO", k, alias_type="issue_key") for k in _list(item.get("related"))]
    if item.get("parent"):
        links.append(LinkRef("BELONGS_TO", str(item["parent"]).strip(), alias_type="issue_key"))
    attrs = {
        k: item[k]
        for k in ("status", "priority", "type", "due_date", "created", "updated", "resolution")
        if item.get(k)
    }
    attrs["key"] = key
    if item.get("labels"):
        attrs["labels"] = _list(item["labels"])
    if item.get("project"):
        attrs["project_key"] = str(item["project"]).strip()
    return NormalizedRecord(
        external_id=f"issue:{key}",
        entity_type="WorkItem",
        title=item.get("title") or item.get("summary") or key,
        content=normalize_whitespace(item.get("description", "")),
        source_url=item.get("url", ""),
        resource_key=resource,
        attributes=attrs,
        aliases=[("issue_key", key)],
        people=people,
        links=links,
    )


def _named(item: dict, role: str) -> dict | None:
    """CSV style: ``assignee_name`` / ``assignee_email`` columns."""
    name, email = item.get(f"{role}_name"), item.get(f"{role}_email")
    return {"name": name or "", "email": email or ""} if (name or email) else None


def document_record(item: dict, resource: str, entity_type: str = "Document") -> NormalizedRecord:
    doc_id = str(item.get("id") or item.get("slug") or "").strip()
    title = (item.get("title") or "").strip()
    if not doc_id and not title:
        raise FileFormatError("document needs an 'id' or 'title'")
    doc_id = doc_id or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    body = normalize_whitespace(item.get("content") or item.get("notes") or "")
    prefix = "meeting" if entity_type == "Meeting" else "doc"
    people: list[tuple[str, PersonRef]] = []
    author = person_from(item.get("author") or _named(item, "author"))
    if author:
        people.append(("CREATED_BY", author))
    for attendee in item.get("attendees") or []:
        ref = person_from(attendee)
        if ref:
            people.append(("RELATED_TO", ref))
    related = set(_list(item.get("related"))) | find_issue_keys(body)
    links = _project_link(item.get("project"))
    if entity_type == "Meeting":
        # "work item X was discussed / decided in meeting M"
        links += [LinkRef("RECORDED_IN", k, alias_type="issue_key", reverse=True) for k in sorted(related)]
    else:
        links += [LinkRef("REFERENCES", k, alias_type="issue_key") for k in sorted(related)]
    attrs = {k: item[k] for k in ("date", "created", "updated", "status") if item.get(k)}
    if item.get("project"):
        attrs["project_key"] = str(item["project"]).strip()
    return NormalizedRecord(
        external_id=f"{prefix}:{doc_id}",
        entity_type=entity_type,
        title=title or doc_id,
        content=body,
        source_url=item.get("url", ""),
        resource_key=resource,
        attributes=attrs,
        aliases=[("local_doc", doc_id)],
        people=people,
        links=links,
    )


# --------------------------------------------------------------------------- parsers
def _collect(result: FetchResult, resource: str, label: str, items: Any, builder) -> None:  # noqa: ANN001
    if items is None:
        return
    if not isinstance(items, list):
        result.errors.append(ItemError(resource, label, f"'{label}' must be a list"))
        return
    for idx, item in enumerate(items):
        try:
            if not isinstance(item, dict):
                raise FileFormatError("item must be an object")
            result.records.append(builder(item, resource))
        except (FileFormatError, ValueError) as exc:
            result.errors.append(ItemError(resource, f"{label}[{idx}]", str(exc)))


def parse_json(filename: str, data: bytes) -> FetchResult:
    result = FetchResult()
    try:
        payload = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FileFormatError(f"invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise FileFormatError("top-level JSON must be an object")
    _collect(result, filename, "projects", payload.get("projects"), project_record)
    _collect(result, filename, "work_items", payload.get("work_items"), work_item_record)
    _collect(result, filename, "documents", payload.get("documents"), document_record)
    _collect(
        result, filename, "meetings", payload.get("meetings"), lambda i, r: document_record(i, r, "Meeting")
    )
    people = payload.get("people") or []
    result.stats["people"] = [p for p in (person_from(x) for x in people) if p]
    return result


def parse_csv(filename: str, data: bytes) -> FetchResult:
    result = FetchResult()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileFormatError("CSV must be UTF-8") from exc
    reader = csv.DictReader(io.StringIO(text))
    headers = {h.strip().lower() for h in (reader.fieldnames or [])}
    if not {"key", "title"} <= headers and not {"key", "summary"} <= headers:
        raise FileFormatError("CSV needs at least 'key' and 'title' columns (work items)")
    for line, row in enumerate(reader, start=2):
        clean = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        try:
            result.records.append(work_item_record(clean, filename))
        except (FileFormatError, ValueError) as exc:
            result.errors.append(ItemError(filename, f"line {line}", str(exc)))
    return result


_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n?", re.DOTALL)


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    meta: dict[str, Any] = {}
    current: str | None = None
    for raw in match.group(1).splitlines():
        if not raw.strip() or raw.strip().startswith("#"):
            continue
        item = re.match(r"^\s*-\s+(.*)$", raw)
        if item and current:
            meta.setdefault(current, [])
            if isinstance(meta[current], list):
                meta[current].append(item.group(1).strip().strip("'\""))
            continue
        kv = re.match(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$", raw)
        if not kv:
            continue
        current, value = kv.group(1).lower(), kv.group(2).strip()
        if value.startswith("[") and value.endswith("]"):
            meta[current] = [v.strip().strip("'\"") for v in value[1:-1].split(",") if v.strip()]
        elif value == "":
            meta[current] = []
        else:
            meta[current] = value.strip("'\"")
    return meta, text[match.end() :]


def parse_markdown(filename: str, data: bytes) -> FetchResult:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise FileFormatError("Markdown must be UTF-8") from exc
    meta, body = parse_frontmatter(text)
    if not meta.get("title"):
        heading = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        meta["title"] = heading.group(1).strip() if heading else re.sub(r"\.[^.]+$", "", filename)
    meta.setdefault("id", re.sub(r"\.[^.]+$", "", filename))
    meta["content"] = body
    kind = str(meta.get("type", "")).lower()
    entity_type = (
        "Meeting" if kind == "meeting" or (not kind and MEETING_HINT.search(meta["title"])) else "Document"
    )
    result = FetchResult()
    try:
        result.records.append(document_record(meta, filename, entity_type))
    except (FileFormatError, ValueError) as exc:
        result.errors.append(ItemError(filename, filename, str(exc)))
    return result


def parse_file(filename: str, data: bytes) -> FetchResult:
    ext = extension(filename)
    if ext == ".json":
        return parse_json(filename, data)
    if ext == ".csv":
        return parse_csv(filename, data)
    if ext in {".md", ".markdown", ".txt"}:
        return parse_markdown(filename, data)
    raise FileFormatError(f"unsupported file type '{ext or filename}' (use .json, .csv or .md)")
