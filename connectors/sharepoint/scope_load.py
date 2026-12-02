from __future__ import annotations

from typing import Any

from connectors.sharepoint.access import jobs
from connectors.sharepoint.access.gates import content_managed
from connectors.sharepoint.crawler import _confirmed_scopes
from connectors.sharepoint.drive_paths import scope_kind
from connectors.sharepoint.listing_reconcile import feeding_scope


class ScopeLoadRefused(Exception):
    def __init__(self, error: str, status: int) -> None:
        super().__init__(error)
        self.error = error
        self.status = status


def scope_drive(connection: dict[str, Any], scope_id: str) -> str:
    scope = next((s for s in _confirmed_scopes(connection) if str(s["source_scope_id"]) == scope_id), None)
    if scope is None:
        raise ScopeLoadRefused("scope_not_found", 404)
    if scope_kind(scope_id) == "site":
        raise ScopeLoadRefused("site_scope", 422)
    drive_id = feeding_scope(scope).drive_id
    if not drive_id:
        raise ScopeLoadRefused("no_drive", 422)
    return drive_id


def request_scope_load(connection: dict[str, Any], scope_id: str) -> dict[str, Any]:
    from app.switches import switch_value
    from src.sharepoint_access import read_model

    if not switch_value("sharepoint_scope_load"):
        raise ScopeLoadRefused("scope_load_disabled", 404)
    if read_model.current() != "document":
        raise ScopeLoadRefused("not_document_mode", 409)
    connection_id = str(connection["id"])
    drive_id = scope_drive(connection, scope_id)
    if content_managed(connection_id, drive_id):
        return {"status": "drive_already_managed", "drive_id": drive_id, "job_id": None, "deduped": False}
    job = jobs.enqueue_walk(connection_id, drive_id, trigger="scope_load", first_listing=True)
    deduped = bool(job and job["deduped"])
    if job is None or (deduped and not (job.get("payload_json") or {}).get("first_listing")):
        raise ScopeLoadRefused("walk_in_progress", 409)
    return {"status": "started", "drive_id": drive_id, "job_id": str(job["id"]), "deduped": deduped}
