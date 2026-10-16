from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


def remove_connection_state(connection: dict[str, Any]) -> list[str]:
    from src.repositories import RequiresPostgresBackend

    connection_id = str(connection["id"])
    retired = _retire_collections(connection_id, connection.get("config") or {})
    try:
        purge_connection_state(connection_id)
    except RequiresPostgresBackend:
        pass
    return retired


def purge_connection_state(connection_id: str) -> None:
    from src.repositories import sharepoint_acl_repo, sharepoint_crawl_items_repo, sharepoint_state_repo
    from src.sharepoint_access.readability_cache import publish_invalidation

    sharepoint_acl_repo().purge_connection(connection_id)
    sharepoint_crawl_items_repo().delete_connection(connection_id)
    sharepoint_state_repo().delete_connection(connection_id)
    publish_invalidation()


def prune_removed_connections() -> list[str]:
    from src.repositories import sharepoint_acl_repo, sharepoint_state_repo, source_connections_repo

    known = sharepoint_acl_repo().connection_ids() | set(sharepoint_state_repo().connection_ids())
    live = {str(c["id"]) for c in source_connections_repo().list()}
    removed = sorted(known - live)
    for connection_id in removed:
        logger.warning("sharepoint connection %s is gone; dropping its access and crawl state", connection_id)
        purge_connection_state(connection_id)
    return removed


def _retire_collections(connection_id: str, config: dict[str, Any]) -> list[str]:
    from app.api.collections import _schedule_derived_purge
    from app.resource_types import ResourceType
    from connectors.sharepoint.acl_sync import ACL_SYNC_SENTINEL
    from connectors.sharepoint.drive_paths import connection_collection_ids
    from src.repositories import file_corpora_repo, resource_grants_repo, source_connections_repo

    routed_elsewhere = {
        collection_id
        for other in source_connections_repo().list(source_type="sharepoint")
        if other.get("id") != connection_id
        for collection_id in connection_collection_ids(other.get("config") or {})
    }
    grants = resource_grants_repo()
    retired: list[str] = []
    for collection_id in connection_collection_ids(config):
        if collection_id in routed_elsewhere or file_corpora_repo().get(collection_id, include_deleted=True) is None:
            continue
        _schedule_derived_purge(collection_id)
        file_corpora_repo().soft_delete(collection_id)
        for grant in grants.list_all(resource_type=ResourceType.COLLECTION.value):
            if grant.get("resource_id") == collection_id and (grant.get("assigned_by") or "") == ACL_SYNC_SENTINEL:
                grants.delete(grant["id"])
        retired.append(collection_id)
    return retired
