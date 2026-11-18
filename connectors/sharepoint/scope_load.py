from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from connectors.sharepoint.access import jobs
from connectors.sharepoint.crawler import _confirmed_scopes
from connectors.sharepoint.drive_paths import scope_kind


class ScopeLoadRefusal(StrEnum):
    NOT_DOCUMENT_MODE = "not_document_mode"
    SCOPE_NOT_FOUND = "scope_not_found"
    SITE_SCOPE = "site_scope"
    NO_DRIVE = "no_drive"
    WALK_IN_PROGRESS = "walk_in_progress"


REFUSAL_STATUS = {
    ScopeLoadRefusal.SCOPE_NOT_FOUND: 404,
    ScopeLoadRefusal.NOT_DOCUMENT_MODE: 409,
    ScopeLoadRefusal.SITE_SCOPE: 422,
    ScopeLoadRefusal.NO_DRIVE: 422,
    ScopeLoadRefusal.WALK_IN_PROGRESS: 409,
}


class ScopeLoadRefused(Exception):
    def __init__(self, refusal: ScopeLoadRefusal) -> None:
        super().__init__(refusal.value)
        self.refusal = refusal


@dataclass(frozen=True)
class ScopeLoadOutcome:
    status: str
    drive_id: str
    job_id: str | None
    deduped: bool


def scope_drive(connection: dict[str, Any], scope_id: str) -> str:
    scope = next((s for s in _confirmed_scopes(connection) if str(s["source_scope_id"]) == scope_id), None)
    if scope is None:
        raise ScopeLoadRefused(ScopeLoadRefusal.SCOPE_NOT_FOUND)
    kind = scope_kind(scope_id)
    if kind == "site":
        raise ScopeLoadRefused(ScopeLoadRefusal.SITE_SCOPE)
    drive_id = scope_id if kind == "drive" else str(scope.get("drive_id") or "")
    if not drive_id:
        raise ScopeLoadRefused(ScopeLoadRefusal.NO_DRIVE)
    return drive_id


def _live_walk(connection_id: str, drive_id: str) -> dict[str, Any] | None:
    from app.worker.kinds_sharepoint_access import walk_idempotency_key
    from src.repositories import jobs_repo

    key = walk_idempotency_key(connection_id, drive_id)
    live = jobs_repo().list_by_idempotency_prefix(key, statuses=["queued", "running"])
    return next((job for job in live if job["idempotency_key"] == key), None)


def request_scope_load(connection: dict[str, Any], scope_id: str) -> ScopeLoadOutcome:
    from src.repositories import sharepoint_drive_sync_repo
    from src.sharepoint_access import read_model

    if read_model.current() != "document":
        raise ScopeLoadRefused(ScopeLoadRefusal.NOT_DOCUMENT_MODE)
    connection_id = str(connection["id"])
    drive_id = scope_drive(connection, scope_id)
    sync = sharepoint_drive_sync_repo().drive_sync(connection_id, drive_id)
    if sync is not None and sync["delta_synced_at"] is not None:
        return ScopeLoadOutcome("drive_already_managed", drive_id, None, False)
    live = _live_walk(connection_id, drive_id)
    if live is not None:
        if not (live.get("payload_json") or {}).get("first_listing"):
            raise ScopeLoadRefused(ScopeLoadRefusal.WALK_IN_PROGRESS)
        return ScopeLoadOutcome("started", drive_id, str(live["id"]), True)
    job = jobs.enqueue_walk(connection_id, drive_id, trigger="scope_load", first_listing=True)
    return ScopeLoadOutcome("started", drive_id, str(job["id"]) if job else None, bool(job and job.get("deduped")))
