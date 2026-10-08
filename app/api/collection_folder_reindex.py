from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.auth.access import PRINCIPAL_TYPES, can_access_collection, require_collection_access
from connectors.sharepoint import graph_client
from connectors.sharepoint.folder_reindex import (
    FOLDER_REINDEX_JOB_KIND,
    FolderRefusal,
    ReindexFailure,
    folder_reindex_idempotency_key,
    folder_up_to_date_as_of,
    normalize_rel_path,
    plain_feeding_scopes,
    resolve_folder,
)
from connectors.sharepoint.settings import SharePointSettingsError
from src.audit_helpers import log_safe
from src.repositories import RequiresPostgresBackend

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/collections", tags=["collections"])

FOLDER_SIZE_NOTICE_FILES = 5_000
FOLDER_SIZE_WARNING_FILES = 50_000
FOLDER_FILE_COUNT_CAP = FOLDER_SIZE_WARNING_FILES + 1

JobState = Literal["queued", "running", "done", "failed"]
SizeLevel = Literal["notice", "warning"]
NOT_REINDEXABLE = {"error": "folder_not_reindexable"}


class FolderReindexRequest(BaseModel):
    path: str = Field(min_length=1, max_length=2000)
    confirm_large: bool = False


class FolderReindexQueued(BaseModel):
    job_id: str
    state: JobState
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
    path: str
    started_at: datetime | None
    finished_at: datetime | None
    counts: FolderReindexCounts | None
    error: str | None
    up_to_date_as_of: datetime | None


@dataclass(frozen=True)
class FolderReindexPanel:
    path: str
    up_to_date_as_of: datetime | None
    files_in_folder: int
    size_level: SizeLevel | None


def folder_size_level(files: int) -> SizeLevel | None:
    if files > FOLDER_SIZE_WARNING_FILES:
        return "warning"
    if files > FOLDER_SIZE_NOTICE_FILES:
        return "notice"
    return None


def _require_postgres_app_state() -> None:
    from src.repositories import corpus_file_sources_repo

    corpus_file_sources_repo()


def reindexable_folder(collection_id: str, raw_folder: str | None) -> str | None:
    from app.api.admin_sharepoint import _extraction_readiness
    from src.repositories import corpus_files_repo

    folder = normalize_rel_path(raw_folder or "")
    if folder is None:
        return None
    _require_postgres_app_state()
    ready, _problem = _extraction_readiness()
    if not ready or not plain_feeding_scopes(collection_id):
        return None
    if corpus_files_repo().count_under_folder(collection_id, folder, cap=1) == 0:
        return None
    return folder


def folder_reindex_panel(collection_id: str, raw_folder: str | None) -> FolderReindexPanel | None:
    from src.repositories import corpus_files_repo

    try:
        folder = reindexable_folder(collection_id, raw_folder)
        if folder is None:
            return None
        files_in_folder = corpus_files_repo().count_under_folder(collection_id, folder, cap=FOLDER_FILE_COUNT_CAP)
        return FolderReindexPanel(
            path=folder,
            up_to_date_as_of=folder_up_to_date_as_of(collection_id, folder),
            files_in_folder=files_in_folder,
            size_level=folder_size_level(files_in_folder),
        )
    except RequiresPostgresBackend:
        return None


def _state_of(job: dict) -> JobState:
    status = job.get("status")
    if status in ("queued", "running", "done"):
        return status
    return "failed"


def _public_error(raw: object) -> str:
    known = {failure.value for failure in ReindexFailure}
    return str(raw) if str(raw) in known else "reindex_failed"


def _not_reindexable(collection_id: str, reason: str) -> JSONResponse:
    logger.info("folder reindex refused for collection %s: %s", collection_id, reason)
    return JSONResponse(status_code=404, content=NOT_REINDEXABLE)


@router.post(
    "/{collection_id}/folder-reindex",
    status_code=202,
    response_model=FolderReindexQueued,
    responses={
        403: {"description": "an agent or co-session principal cannot request a folder reindex yet"},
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
):
    """Queue a reindex of one SharePoint folder of a collection. It runs apart from the connection's
    background sync: new and changed files are indexed and files deleted from the folder are removed.
    Every refusal answers the same 404, so the endpoint cannot be used to probe for folders. A folder of
    more than 5,000 files answers 409 folder_is_large and queues nothing until confirm_large is true."""
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"error": "folder_reindex_requires_a_user"})
    from src.repositories import corpus_files_repo, jobs_repo

    user_id = user["id"]
    folder = reindexable_folder(collection_id, body.path)
    if folder is None:
        return _not_reindexable(collection_id, "not_shown")
    try:
        resolved = await resolve_folder(
            collection_id, folder, can_access=lambda candidate: can_access_collection(user_id, candidate)
        )
    except (graph_client.SharePointGraphError, SharePointSettingsError) as exc:
        logger.warning("folder reindex: SharePoint did not answer for collection %s: %s", collection_id, exc)
        return JSONResponse(status_code=502, content={"error": "sharepoint_unavailable"})
    if isinstance(resolved, FolderRefusal):
        return _not_reindexable(collection_id, resolved.reason.value)

    from app.worker.registry import job_max_attempts

    files_in_folder = corpus_files_repo().count_under_folder(collection_id, folder, cap=FOLDER_FILE_COUNT_CAP)
    size_level = folder_size_level(files_in_folder)
    if size_level is not None and not body.confirm_large:
        return JSONResponse(
            status_code=409,
            content={
                "error": "folder_is_large",
                "path": resolved.rel_path,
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
            "requested_by": user_id,
        },
        idempotency_key=folder_reindex_idempotency_key(resolved.connection_id, resolved.folder_item_id),
        max_attempts=job_max_attempts(FOLDER_REINDEX_JOB_KIND),
    )
    log_safe(
        user_id=user_id,
        action="collection.folder_reindex_requested",
        resource=f"collection:{collection_id}",
        params={
            "job_id": job["id"],
            "connection_id": resolved.connection_id,
            "destination_collections": list(resolved.destination_collection_ids),
            "deduped": bool(job.get("deduped")),
        },
        result="success",
    )
    return FolderReindexQueued(
        job_id=job["id"],
        state=_state_of(job),
        files_in_folder=files_in_folder,
        size_level=size_level,
    )


@router.get(
    "/{collection_id}/folder-reindex/{job_id}",
    response_model=FolderReindexStatus,
    responses={404: {"description": "no folder reindex with this id was requested through this collection"}},
)
async def get_folder_reindex(
    collection_id: str,
    job_id: str,
    user=Depends(require_collection_access("{collection_id}")),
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
    path = str(payload.get("rel_path") or "")
    return FolderReindexStatus(
        job_id=job_id,
        state=state,
        path=path,
        started_at=job.get("started_at"),
        finished_at=job.get("finished_at"),
        counts=FolderReindexCounts(**{k: int(result.get(k) or 0) for k in FolderReindexCounts.model_fields})
        if state == "done" and isinstance(result, dict)
        else None,
        error=_public_error(job.get("error")) if state == "failed" else None,
        up_to_date_as_of=folder_up_to_date_as_of(collection_id, path) if path else None,
    )
