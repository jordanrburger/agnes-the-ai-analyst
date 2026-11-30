from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator

from app.auth.access import PRINCIPAL_TYPES, can_access_session, can_user_access_collection, require_collection_access
from app.auth.read_scope import get_read_scope
from app.auth.session_principal import AgentPrincipal
from app.resource_types import ResourceType
from connectors.sharepoint import crawler, graph_client
from connectors.sharepoint.folder_reindex import (
    FOLDER_REINDEX_JOB_KIND,
    FolderRefusal,
    ReindexFailure,
    can_open_folder_path,
    folder_reindex_idempotency_key,
    folder_up_to_date_as_of,
    normalize_rel_path,
    plain_feeding_scopes,
    resolve_folder,
    resolve_link,
    sharepoint_link_host,
)
from connectors.sharepoint.settings import SharePointSettingsError
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend
from src.sharepoint_access.scope import ReadScope, read_scope_for_request

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/collections", tags=["collections"])

FOLDER_SIZE_NOTICE_FILES = 5_000
FOLDER_SIZE_WARNING_FILES = 50_000
FOLDER_FILE_COUNT_CAP = FOLDER_SIZE_WARNING_FILES + 1

JobState = Literal["queued", "running", "done", "failed"]
SizeLevel = Literal["notice", "warning"]
NOT_REINDEXABLE = {"error": "folder_not_reindexable"}
SHAREPOINT_DID_NOT_ANSWER = (
    graph_client.SharePointGraphError,
    SharePointSettingsError,
    crawler.CrawlError,
    crawler.GraphGone,
)


class FolderReindexRequest(BaseModel):
    path: str | None = Field(default=None, min_length=1, max_length=2000)
    link: str | None = Field(default=None, min_length=1, max_length=4000)
    confirm_large: bool = False

    @model_validator(mode="after")
    def _exactly_one_target(self) -> FolderReindexRequest:
        if (self.path is None) == (self.link is None):
            raise ValueError("give exactly one of path or link")
        return self


class FolderReindexQueued(BaseModel):
    job_id: str
    state: JobState
    path: str | None = None
    files_in_folder: int
    size_level: SizeLevel | None


class FolderReindexCounts(BaseModel):
    files_seen: int
    files_indexed: int
    files_unchanged: int
    files_failed: int
    files_removed: int


class FolderReindexStatus(BaseModel):
    job_id: str
    state: JobState
    path: str | None = None
    started_at: datetime | None
    finished_at: datetime | None
    counts: FolderReindexCounts | None
    error: str | None
    up_to_date_as_of: datetime | None
    permission_check: Literal["waiting"] | None = None


@dataclass(frozen=True)
class FolderReindexPanel:
    path: str
    up_to_date_as_of: datetime | None
    files_in_folder: int
    size_level: SizeLevel | None
    link: str | None
    active_job_id: str | None


@dataclass(frozen=True)
class FolderLinkTarget:
    link: str
    path: str | None


def folder_size_level(files: int) -> SizeLevel | None:
    if files > FOLDER_SIZE_WARNING_FILES:
        return "warning"
    if files > FOLDER_SIZE_NOTICE_FILES:
        return "notice"
    return None


def _require_postgres_app_state() -> None:
    from src.repositories import corpus_file_sources_repo

    corpus_file_sources_repo()


def folder_reindex_available(collection_id: str) -> bool:
    from app.api.admin_sharepoint import _extraction_readiness

    _require_postgres_app_state()
    ready, _problem = _extraction_readiness()
    return ready and bool(plain_feeding_scopes(collection_id))


def reindexable_folder(collection_id: str, raw_folder: str | None, scope: ReadScope) -> str | None:
    from src.repositories import corpus_files_repo

    folder = normalize_rel_path(raw_folder or "")
    if folder is None or not folder_reindex_available(collection_id):
        return None
    if corpus_files_repo().count_under_folder(collection_id, folder, cap=1, scope=scope) == 0:
        return None
    return folder


def folder_link_target(collection_id: str, raw_query: str | None, user: dict) -> FolderLinkTarget | None:
    query = (raw_query or "").strip()
    if not query.lower().startswith(("https://", "http://")):
        return None
    if sharepoint_link_host(query) is None:
        return FolderLinkTarget(link=query, path=None)
    try:
        if not folder_reindex_available(collection_id):
            return FolderLinkTarget(link=query, path=None)
        resolved = asyncio.run(
            resolve_link(
                collection_id, query, can_access=_requester(user).can_access, read_scope=read_scope_for_request(user)
            )
        )
    except (RequiresPostgresBackend, *SHAREPOINT_DID_NOT_ANSWER) as exc:
        logger.info("folder reindex: a pasted link could not be resolved for collection %s: %s", collection_id, exc)
        return FolderLinkTarget(link=query, path=None)
    if isinstance(resolved, FolderRefusal):
        logger.info("folder reindex link refused for collection %s: %s", collection_id, resolved.reason.value)
        return FolderLinkTarget(link=query, path=None)
    return FolderLinkTarget(link=query, path=resolved.rel_path)


def folder_reindex_panel(
    collection_id: str, raw_folder: str | None, link_target: FolderLinkTarget | None, scope: ReadScope
) -> FolderReindexPanel | None:
    from src.repositories import corpus_files_repo, jobs_repo

    try:
        if link_target is not None:
            if link_target.path is None:
                return None
            folder = link_target.path
            if (
                scope.sp_active
                and corpus_files_repo().count_under_folder(collection_id, folder, cap=1, scope=scope) == 0
            ):
                return None
        else:
            shown = reindexable_folder(collection_id, raw_folder, scope)
            if shown is None or not asyncio.run(can_open_folder_path(collection_id, shown, scope)):
                return None
            folder = shown
        files_in_folder = corpus_files_repo().count_under_folder(
            collection_id, folder, cap=FOLDER_FILE_COUNT_CAP, scope=scope
        )
        return FolderReindexPanel(
            path=folder,
            up_to_date_as_of=folder_up_to_date_as_of(collection_id, folder),
            files_in_folder=files_in_folder,
            size_level=folder_size_level(files_in_folder),
            link=link_target.link if link_target is not None else None,
            active_job_id=jobs_repo().active_folder_job_id(FOLDER_REINDEX_JOB_KIND, collection_id, folder),
        )
    except (RequiresPostgresBackend, *SHAREPOINT_DID_NOT_ANSWER):
        return None


def _state_of(job: dict) -> JobState:
    status = job.get("status")
    if status in ("queued", "running", "done"):
        return status
    return "failed"


def _public_error(raw: object) -> str:
    known = {failure.value for failure in ReindexFailure}
    return str(raw) if str(raw) in known else "reindex_failed"


@dataclass(frozen=True)
class Requester:
    user_id: str
    agent_id: str | None
    caller_user_id: str | None
    notify_user_id: str
    can_access: Callable[[str], bool]


def _requester(user: Any) -> Requester:
    if isinstance(user, AgentPrincipal):
        return Requester(
            user_id=user.owner_user_id,
            agent_id=user.agent_id,
            caller_user_id=user.caller_user_id,
            notify_user_id=user.caller_user_id or user.owner_user_id,
            can_access=lambda collection_id: can_access_session(user, ResourceType.COLLECTION.value, collection_id),
        )
    return Requester(
        user_id=user["id"],
        agent_id=None,
        caller_user_id=None,
        notify_user_id=user["id"],
        can_access=lambda collection_id: can_user_access_collection(user, collection_id),
    )


def _not_reindexable(collection_id: str, reason: str) -> JSONResponse:
    logger.info("folder reindex refused for collection %s: %s", collection_id, reason)
    return JSONResponse(status_code=404, content=NOT_REINDEXABLE)


@router.post(
    "/{collection_id}/folder-reindex",
    status_code=202,
    response_model=FolderReindexQueued,
    response_model_exclude_unset=True,
    responses={
        403: {
            "description": "a principal other than a user or an agent, such as a data-app viewer, cannot request a folder reindex"
        },
        404: {"description": "the path is not a folder of this collection that can be reindexed"},
        409: {
            "description": "the folder holds more than 5,000 files; nothing was queued. The body names the "
            "folder, files_in_folder and size_level; repeat the request with confirm_large=true once the "
            "person agrees to wait"
        },
        501: {"description": "the instance runs the DuckDB app-state backend"},
        502: {"description": "SharePoint did not answer"},
    },
)
async def request_folder_reindex(
    collection_id: str,
    body: FolderReindexRequest,
    user=Depends(require_collection_access("{collection_id}")),
    scope: ReadScope = Depends(get_read_scope),
):
    """Queue a reindex of one SharePoint folder of a collection. It runs apart from the connection's
    background sync: new and changed files are indexed and files deleted from the folder are removed.
    Every refusal answers the same 404, so the endpoint cannot be used to probe for folders. A folder of
    more than 5,000 files answers 409 folder_is_large and queues nothing until confirm_large is true.
    Under the Document read model the caller must also be able to open the folder in SharePoint, the
    answers carry no path, and reindexed files stay hidden until a permission check."""
    if isinstance(user, PRINCIPAL_TYPES) and not isinstance(user, AgentPrincipal):
        raise HTTPException(status_code=403, detail={"error": "folder_reindex_requires_a_user_or_agent"})
    from src.repositories import corpus_files_repo, jobs_repo

    requester = _requester(user)
    try:
        if body.link is not None:
            if not folder_reindex_available(collection_id):
                return _not_reindexable(collection_id, "unavailable")
            resolved = await resolve_link(collection_id, body.link, can_access=requester.can_access, read_scope=scope)
        else:
            folder = reindexable_folder(collection_id, body.path, scope)
            if folder is None:
                return _not_reindexable(collection_id, "not_shown")
            resolved = await resolve_folder(collection_id, folder, can_access=requester.can_access, read_scope=scope)
    except SHAREPOINT_DID_NOT_ANSWER as exc:
        logger.warning("folder reindex: SharePoint did not answer for collection %s: %s", collection_id, exc)
        return JSONResponse(status_code=502, content={"error": "sharepoint_unavailable"})
    if isinstance(resolved, FolderRefusal):
        return _not_reindexable(collection_id, resolved.reason.value)

    from app.worker.registry import job_max_attempts

    files_in_folder = corpus_files_repo().count_under_folder(
        collection_id, resolved.rel_path, cap=FOLDER_FILE_COUNT_CAP, scope=scope
    )
    size_level = folder_size_level(files_in_folder)
    if size_level is not None and not body.confirm_large:
        return JSONResponse(
            status_code=409,
            content={
                "error": "folder_is_large",
                **scope.folder_path(resolved.rel_path),
                "files_in_folder": files_in_folder,
                "size_level": size_level,
            },
        )
    job = jobs_repo().enqueue(
        FOLDER_REINDEX_JOB_KIND,
        {
            "connection_id": resolved.connection_id,
            "scope_id": resolved.scope_id,
            "drive_id": resolved.drive_id,
            "folder_item_id": resolved.folder_item_id,
            "collection_id": collection_id,
            "rel_path": resolved.rel_path,
            "destination_collection_ids": list(resolved.destination_collection_ids),
            "requested_by": requester.user_id,
            "requested_by_agent": requester.agent_id,
            "requested_by_caller": requester.caller_user_id,
            "requested_in_channel": bool(getattr(user, "channel_answer", False)),
            "notify_user_id": requester.notify_user_id,
            "credential_surface": user.get("credential_surface") if isinstance(user, dict) else None,
        },
        idempotency_key=folder_reindex_idempotency_key(resolved.connection_id, resolved.folder_item_id),
        max_attempts=job_max_attempts(FOLDER_REINDEX_JOB_KIND),
    )
    log_safe(
        user_id=requester.user_id,
        action="collection.folder_reindex_requested",
        resource=f"collection:{collection_id}",
        params={
            "job_id": job["id"],
            "agent_id": requester.agent_id,
            "by_link": body.link is not None,
            "connection_id": resolved.connection_id,
            "destination_collections": list(resolved.destination_collection_ids),
            "deduped": bool(job.get("deduped")),
        },
        result="success",
    )
    return FolderReindexQueued(
        job_id=job["id"],
        state=_state_of(job),
        **scope.folder_path(resolved.rel_path),
        files_in_folder=files_in_folder,
        size_level=size_level,
    )


@router.get(
    "/{collection_id}/folder-reindex/{job_id}",
    response_model=FolderReindexStatus,
    response_model_exclude_unset=True,
    responses={404: {"description": "no folder reindex with this id was requested through this collection"}},
)
async def get_folder_reindex(
    collection_id: str,
    job_id: str,
    user=Depends(require_collection_access("{collection_id}")),
    scope: ReadScope = Depends(get_read_scope),
):
    """Progress of a folder reindex requested through this collection, and how current the folder is."""
    from src.repositories import jobs_repo

    job = jobs_repo().get(job_id)
    payload = (job or {}).get("payload_json") or {}
    if (
        not job
        or job.get("kind") != FOLDER_REINDEX_JOB_KIND
        or not isinstance(payload, dict)
        or payload.get("collection_id") != collection_id
    ):
        raise HTTPException(status_code=404, detail={"error": "folder_reindex_not_found"})
    state = _state_of(job)
    result = payload.get("result")
    finished = result if state == "done" and isinstance(result, dict) else None
    projection = scope.folder_result_projection(payload, finished)
    counts = projection.pop("counts")
    path = str(payload.get("rel_path") or "")
    return FolderReindexStatus(
        job_id=job_id,
        state=state,
        **projection,
        started_at=job.get("started_at"),
        finished_at=job.get("finished_at"),
        counts=FolderReindexCounts(**counts) if counts is not None else None,
        error=_public_error(job.get("error")) if state == "failed" else None,
        up_to_date_as_of=folder_up_to_date_as_of(collection_id, path) if path else None,
    )
