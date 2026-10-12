from __future__ import annotations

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
