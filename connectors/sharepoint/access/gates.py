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



def all_drives_content_managed(connection: Mapping[str, Any]) -> bool:
    from connectors.sharepoint.crawler import _confirmed_scopes
    from connectors.sharepoint.listing_reconcile import feeding_scope

    drive_ids = {feeding_scope(scope).drive_id for scope in _confirmed_scopes(connection)}
    return bool(drive_ids) and drive_ids <= content_managed_drives(connection["id"])
