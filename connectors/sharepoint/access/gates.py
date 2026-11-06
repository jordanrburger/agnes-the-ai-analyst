from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Any

from src.repositories import RequiresPostgresBackend, sharepoint_drive_sync_repo
from src.sharepoint_access import read_model


class ExtractionOutcome(StrEnum):
    DISPATCHED = "dispatched"
    CONTENT_MANAGED = "content_managed"


def content_managed_drives(connection_id: str) -> set[str]:
    if read_model.current() != "document":
        return set()
    try:
        return {d["drive_id"] for d in sharepoint_drive_sync_repo().managed_drives(connection_id)}
    except RequiresPostgresBackend:
        return set()


def content_managed(connection_id: str, drive_id: str) -> bool:
    return drive_id in content_managed_drives(connection_id)


def _scope_drive_ids(connection: Mapping[str, Any]) -> set[str]:
    from connectors.sharepoint.crawler import _confirmed_scopes
    from connectors.sharepoint.listing_reconcile import feeding_scope

    return {feeding_scope(scope).drive_id for scope in _confirmed_scopes(connection)}


def all_drives_content_managed(connection: Mapping[str, Any]) -> bool:
    drive_ids = _scope_drive_ids(connection)
    return bool(drive_ids) and drive_ids <= content_managed_drives(connection["id"])


def content_sync(connection: Mapping[str, Any]) -> dict[str, Any] | None:
    drive_ids = _scope_drive_ids(connection)
    if not drive_ids or read_model.current() != "document":
        return None
    try:
        managed = {d["drive_id"]: d for d in sharepoint_drive_sync_repo().managed_drives(connection["id"])}
    except RequiresPostgresBackend:
        return None
    if not drive_ids <= managed.keys():
        return None
    synced = [managed[drive_id].get("content_synced_at") for drive_id in drive_ids]
    oldest = None if any(at is None for at in synced) else min(synced)
    return {"synced_at": oldest.isoformat() if oldest else None, "drives": len(drive_ids)}
