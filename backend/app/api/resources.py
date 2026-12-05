"""Resource selection for provider sources (spec §10.3: verify every resource belongs to
the user's connection; external ids are not proof of authorisation).

* ``GET /api/sources/{id}/jira/projects`` — live list of browsable projects.
* ``PUT /api/sources/{id}/resources`` — replace the selection. Jira keys must appear in the
  user's live project list; Drive ids must be readable with the user's *server-side* token
  (i.e. picked in the Picker under ``drive.file``). Removed resources lose their data at once.
  A sync is queued afterwards.
"""

from __future__ import annotations

import re
import uuid

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.api.deps import CurrentUser, SettingsDep, UserDB
from app.api.sources import enqueue_sync, get_source, job_view
from app.connectors.drive import FOLDER_MIME, DriveClient
from app.connectors.http import ItemNotAccessible, ItemNotFound
from app.connectors.jira import JiraClient
from app.integrations.providers import ProviderError, ReauthorizationRequired
from app.models import DataSource, Entity, SelectedResource
from app.services.oauth import get_access_token
from app.telemetry.tracing import span, start_trace

router = APIRouter(prefix="/api/sources", tags=["sources"])

JIRA_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{0,19}$")


class SelectionIn(BaseModel):
    jira_project_keys: list[str] | None = Field(default=None, max_length=200)
    drive_file_ids: list[str] | None = Field(default=None, max_length=500)


def _token(request: Request, user_id: uuid.UUID, source: DataSource) -> str:
    st = request.app.state
    try:
        return get_access_token(
            st.engine, st.settings, st.http_client, st.token_cipher, user_id, source.connection_id
        )
    except ReauthorizationRequired as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Connection needs re-authorisation") from exc
    except ProviderError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="Provider unavailable, try again") from exc


def _jira_client(request: Request, user: CurrentUser, src: DataSource) -> JiraClient:
    if src.source_type != "jira":
        raise HTTPException(status.HTTP_409_CONFLICT, detail="Not a Jira source")
    return JiraClient(
        request.app.state.http_client, _token(request, user.user_id, src), src.config.get("cloud_id", "")
    )


@router.get("/{source_id}/jira/projects")
def jira_projects(source_id: uuid.UUID, request: Request, db: UserDB, user: CurrentUser) -> dict:
    src = get_source(db, source_id)
    client = _jira_client(request, user, src)
    try:
        projects = client.list_projects()
    except ProviderError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, detail="Could not list Jira projects") from exc
    selected = set(
        db.scalars(select(SelectedResource.external_id).where(SelectedResource.data_source_id == source_id))
    )
    return {
        "projects": [
            {"id": p.get("id"), "key": p["key"], "name": p.get("name", ""), "selected": p["key"] in selected}
            for p in projects
        ]
    }


def _apply(db, user_id: uuid.UUID, src: DataSource, wanted: dict[str, tuple[str, str]]) -> dict:  # noqa: ANN001
    """wanted: external_id → (resource_type, display_name). Replace selection."""
    current = {
        r.external_id: r
        for r in db.scalars(select(SelectedResource).where(SelectedResource.data_source_id == src.id))
    }
    removed = [ext for ext in current if ext not in wanted]
    for ext in removed:
        db.execute(delete(Entity).where(Entity.source_id == src.id, Entity.resource_key == ext))
        db.delete(current[ext])
    added = []
    for ext, (rtype, name) in wanted.items():
        if ext in current:
            current[ext].display_name = name
        else:
            db.add(
                SelectedResource(
                    user_id=user_id,
                    data_source_id=src.id,
                    resource_type=rtype,
                    external_id=ext,
                    display_name=name[:500],
                )
            )
            added.append(ext)
    db.flush()
    return {"added": added, "removed": removed}


@router.put("/{source_id}/resources")
def set_resources(
    source_id: uuid.UUID,
    body: SelectionIn,
    request: Request,
    db: UserDB,
    user: CurrentUser,
    settings: SettingsDep,
) -> dict:
    src = get_source(db, source_id)
    rejected: list[dict] = []
    wanted: dict[str, tuple[str, str]] = {}

    with start_trace(
        "selection", name="sources.set_resources", user_id=user.user_id, source_type=src.source_type
    ) as tr:
        if src.source_type == "jira":
            if body.jira_project_keys is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="jira_project_keys required")
            client = _jira_client(request, user, src)
            with span("selection.verify_jira", requested=len(body.jira_project_keys)) as sp:
                try:
                    available = {p["key"]: p.get("name", p["key"]) for p in client.list_projects()}
                except ProviderError as exc:
                    raise HTTPException(
                        status.HTTP_502_BAD_GATEWAY, detail="Could not verify Jira projects"
                    ) from exc
                for key in dict.fromkeys(body.jira_project_keys):
                    if JIRA_KEY_RE.match(key) and key in available:
                        wanted[key] = ("jira_project", available[key])
                    else:
                        rejected.append({"id": key, "reason": "not a project you can access"})
                sp.set(accepted=len(wanted), rejected=len(rejected))
        elif src.source_type == "google_drive":
            if body.drive_file_ids is None:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="drive_file_ids required")
            client = DriveClient(
                request.app.state.http_client, _token(request, user.user_id, src), settings.max_upload_bytes
            )
            with span("selection.verify_drive", requested=len(body.drive_file_ids)) as sp:
                for fid in dict.fromkeys(body.drive_file_ids):
                    try:
                        meta = client.get_file(fid)
                    except (ItemNotFound, ItemNotAccessible):
                        rejected.append(
                            {"id": fid, "reason": "not accessible — pick it in the Google Picker"}
                        )
                        continue
                    except ProviderError as exc:
                        raise HTTPException(
                            status.HTTP_502_BAD_GATEWAY, detail="Could not verify Drive files"
                        ) from exc
                    rtype = "drive_folder" if meta.get("mimeType") == FOLDER_MIME else "drive_file"
                    wanted[fid] = (rtype, meta.get("name", fid))
                sp.set(accepted=len(wanted), rejected=len(rejected))
        else:
            raise HTTPException(status.HTTP_409_CONFLICT, detail="This source has no selectable resources")

        changes = _apply(db, user.user_id, src, wanted)
        job, _ = enqueue_sync(db, user.user_id, src, trigger="selection")
        tr.set(added=len(changes["added"]), removed=len(changes["removed"]), rejected=len(rejected))
    return {**changes, "rejected": rejected, "selected": sorted(wanted), "job": job_view(job)}
