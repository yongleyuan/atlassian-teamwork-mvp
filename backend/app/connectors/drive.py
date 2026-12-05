"""Google Drive connector (read-only, ``drive.file`` scope, user-picked items only).

Only items in ``selected_resources`` are ever read (spec §10.8: "Google Drive
sync strictly limited to the user's Picker selection"). A picked folder is
expanded to its direct children (and one level of sub-folders) that the app
can access; with ``drive.file`` some children may be inaccessible — those are
reported as item errors, not failures.

Content extraction: Google Docs/Slides → text export, Sheets → CSV export,
text/markdown/csv/json → raw, PDF → pypdf, DOCX → python-docx. Unchanged files
(same ``modifiedTime`` as last sync) reuse the stored text instead of downloading.
"""

from __future__ import annotations

import io
import re
from collections.abc import Callable
from typing import Any

import httpx

from app.connectors.http import ItemNotAccessible, ItemNotFound, request_with_retry
from app.ingest.local_files import MEETING_HINT
from app.ingest.text import normalize_whitespace
from app.ingest.types import FetchResult, ItemError, NormalizedRecord, PersonRef
from app.integrations.providers import ProviderError
from app.telemetry.tracing import span

API = "https://www.googleapis.com/drive/v3"
FILE_FIELDS = (
    "id,name,mimeType,modifiedTime,createdTime,webViewLink,size,trashed,parents,"
    "owners(displayName,emailAddress,permissionId),lastModifyingUser(displayName,emailAddress)"
)
FOLDER_MIME = "application/vnd.google-apps.folder"
EXPORTS = {
    "application/vnd.google-apps.document": "text/plain",
    "application/vnd.google-apps.presentation": "text/plain",
    "application/vnd.google-apps.spreadsheet": "text/csv",
}
TEXT_MIMES = {"application/json", "application/xml", "application/x-yaml"}
PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
MAX_CHARS = 200_000
MAX_PDF_PAGES = 50
MAX_FOLDER_DEPTH = 2
MAX_FILES_PER_FOLDER = 500


class DriveClient:
    def __init__(
        self, http: httpx.Client, token: str, max_bytes: int, sleep: Callable[[float], None] | None = None
    ):
        self.http, self.token, self.max_bytes = http, token, max_bytes
        self._kw = {"sleep": sleep} if sleep else {}

    def _req(
        self, url: str, params: dict | None = None, name: str = "drive.http", max_bytes: int | None = None
    ):  # noqa: ANN202
        return request_with_retry(
            self.http,
            "GET",
            url,
            token=self.token,
            params=params,
            span_name=name,
            max_bytes=max_bytes,
            **self._kw,
        )

    def get_file(self, file_id: str) -> dict:
        if not DRIVE_ID_RE.match(file_id):
            raise ItemNotFound("invalid file id")
        return self._req(
            f"{API}/files/{file_id}", {"fields": FILE_FIELDS, "supportsAllDrives": "true"}, "drive.get_file"
        ).json()

    def list_children(self, folder_id: str) -> list[dict]:
        files: list[dict] = []
        token = None
        while len(files) < MAX_FILES_PER_FOLDER:
            params = {
                "q": f"'{folder_id}' in parents and trashed = false",
                "fields": f"nextPageToken,files({FILE_FIELDS})",
                "pageSize": 100,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if token:
                params["pageToken"] = token
            page = self._req(f"{API}/files", params, "drive.list_children").json()
            files.extend(page.get("files", []))
            token = page.get("nextPageToken")
            if not token:
                break
        return files[:MAX_FILES_PER_FOLDER]

    def extract_text(self, meta: dict) -> str:
        mime, fid = meta.get("mimeType", ""), meta["id"]
        if mime in EXPORTS:
            resp = self._req(
                f"{API}/files/{fid}/export",
                {"mimeType": EXPORTS[mime]},
                "drive.export",
                max_bytes=self.max_bytes,
            )
            return resp.content.decode("utf-8", errors="replace")
        if mime.startswith("text/") or mime in TEXT_MIMES or mime in (PDF_MIME, DOCX_MIME):
            resp = self._req(
                f"{API}/files/{fid}",
                {"alt": "media", "supportsAllDrives": "true"},
                "drive.download",
                self.max_bytes,
            )
            if mime == PDF_MIME:
                return pdf_text(resp.content)
            if mime == DOCX_MIME:
                return docx_text(resp.content)
            return resp.content.decode("utf-8", errors="replace")
        return ""  # images, videos, binaries: metadata only


def pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    return "\n".join((page.extract_text() or "") for page in reader.pages[:MAX_PDF_PAGES])


def docx_text(data: bytes) -> str:
    from docx import Document as DocxDocument

    return "\n".join(p.text for p in DocxDocument(io.BytesIO(data)).paragraphs)


# --------------------------------------------------------------------------- mapping
def google_person(user: dict | None) -> PersonRef | None:
    if not user:
        return None
    ref = PersonRef(
        display_name=user.get("displayName", ""),
        email=(user.get("emailAddress") or "").lower() or None,
        account_type="google_user" if user.get("permissionId") else None,
        account_id=user.get("permissionId"),
    )
    return None if ref.is_empty() else ref


def file_record(meta: dict, text: str, resource_key: str, folder_name: str = "") -> NormalizedRecord:
    name = meta.get("name") or meta["id"]
    owner = google_person((meta.get("owners") or [None])[0])
    attrs: dict[str, Any] = {
        "mime_type": meta.get("mimeType", ""),
        "modified_time": meta.get("modifiedTime"),
        "created_time": meta.get("createdTime"),
        "last_modified_by": (meta.get("lastModifyingUser") or {}).get("displayName"),
        "folder": folder_name or None,
        "drive_file_id": meta["id"],
    }
    attrs = {k: v for k, v in attrs.items() if v}
    return NormalizedRecord(
        external_id=f"drive:{meta['id']}",
        entity_type="Meeting" if MEETING_HINT.search(name) else "Document",
        title=name,
        content=normalize_whitespace(text)[:MAX_CHARS],
        source_url=meta.get("webViewLink", ""),
        resource_key=resource_key,
        attributes=attrs,
        aliases=[("drive_file", meta["id"])],
        people=[("OWNED_BY", owner)] if owner else [],
    )


# --------------------------------------------------------------------------- runner integration
def _known_files(ctx, source_id) -> dict[str, tuple[str, str]]:  # noqa: ANN001
    """external_id → (modified_time, stored content) for change detection."""
    from sqlalchemy import select

    from app.db import user_session
    from app.models import Entity

    with user_session(ctx.user_id, ctx.engine) as db:
        rows = db.execute(
            select(Entity.external_id, Entity.attributes["modified_time"].astext, Entity.content).where(
                Entity.source_id == source_id
            )
        ).all()
    return {ext: (mt or "", content) for ext, mt, content in rows}


def fetch_drive(ctx, source, resources):  # noqa: ANN001, ANN201
    from app.services.oauth import get_access_token

    token = get_access_token(
        ctx.engine, ctx.settings, ctx.http, ctx.cipher, ctx.user_id, source.connection_id
    )
    client = DriveClient(ctx.http, token, ctx.settings.max_upload_bytes)
    known = _known_files(ctx, source.id)
    result = FetchResult()
    counters = {"downloaded": 0, "reused": 0, "metadata_only": 0}
    selected = {r.external_id for r in resources if r.resource_type in ("drive_file", "drive_folder")}

    def ingest(meta: dict, resource_key: str, folder_name: str = "") -> None:
        if meta.get("trashed"):
            return
        ext_id = f"drive:{meta['id']}"
        prev = known.get(ext_id)
        if prev and prev[0] and prev[0] == meta.get("modifiedTime"):
            text = prev[1]
            counters["reused"] += 1
        else:
            text = client.extract_text(meta)
            counters["downloaded" if text else "metadata_only"] += 1
        result.records.append(file_record(meta, text, resource_key, folder_name))

    def walk(folder: dict, resource_key: str, depth: int) -> bool:
        complete = True
        for child in client.list_children(folder["id"]):
            try:
                if child.get("mimeType") == FOLDER_MIME:
                    if depth < MAX_FOLDER_DEPTH:
                        complete &= walk(child, resource_key, depth + 1)
                else:
                    ingest(child, resource_key, folder.get("name", ""))
            except (ItemNotFound, ItemNotAccessible) as exc:
                result.errors.append(ItemError(resource_key, child.get("name", child["id"]), str(exc)))
                complete = False
        return complete

    for res in resources:
        if res.resource_type not in ("drive_file", "drive_folder"):
            continue
        with span("drive.fetch_resource", resource_type=res.resource_type) as sp:
            try:
                meta = client.get_file(res.external_id)
                if meta.get("mimeType") == FOLDER_MIME:
                    complete = walk(meta, res.external_id, 1)
                else:
                    ingest(meta, res.external_id)
                    complete = True
                if complete:
                    result.complete_resources.add(res.external_id)
                ctx.heartbeat(stage="fetch", files=len(result.records))
                sp.set(records_so_far=len(result.records), complete=complete)
            except (ItemNotFound, ItemNotAccessible) as exc:
                # The file was deleted or access was revoked: keep it out of complete_resources so
                # existing data is not destroyed by a transient permission glitch; report it instead.
                result.errors.append(
                    ItemError(res.external_id, res.display_name or res.external_id, str(exc))
                )
                sp.fail(str(exc))
            except ProviderError as exc:
                if "401" in str(exc):
                    raise
                result.errors.append(
                    ItemError(res.external_id, res.display_name or res.external_id, str(exc))
                )
                sp.fail(str(exc))
    result.stats.update(counters)
    return result, selected
