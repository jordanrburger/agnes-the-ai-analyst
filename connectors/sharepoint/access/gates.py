from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.repositories import RequiresPostgresBackend, sharepoint_drive_sync_repo
from src.sharepoint_access import read_model


def content_managed_drives(connection_id: str) -> set[str]:
    if read_model.current() != "document":
        return set()
    try:
        return {d["drive_id"] for d in sharepoint_drive_sync_repo().managed_drives(connection_id)}
    except RequiresPostgresBackend:
        return set()


def content_managed(connection_id: str, drive_id: str) -> bool:
    return drive_id in content_managed_drives(connection_id)


CONTENT_MANAGED_SKIP = "content_managed"


def all_drives_content_managed(connection: Mapping[str, Any]) -> bool:
    from connectors.sharepoint.listing_reconcile import feeding_scope

    scopes = (connection.get("config") or {}).get("scopes") or []
    drive_ids = {feeding_scope(scope).drive_id for scope in scopes}
    if not drive_ids or None in drive_ids:
        return False
    return drive_ids <= content_managed_drives(connection["id"])
