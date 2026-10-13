from __future__ import annotations

from collections.abc import Iterable

from src.sharepoint_access import read_model


def document_permissions_connections(connection_ids: Iterable[str]) -> set[str]:
    ids = {str(c) for c in connection_ids}
    if not ids:
        return set()
    if read_model.current() == "document":
        return ids
    from src.repositories import RequiresPostgresBackend, sharepoint_acl_repo

    try:
        return sharepoint_acl_repo().connections_with_walk(ids)
    except RequiresPostgresBackend:
        return set()
