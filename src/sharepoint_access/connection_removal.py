from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


def remove_connection_state(connection: dict[str, Any]) -> dict[str, list[str]]:
    from src.repositories import RequiresPostgresBackend

    connection_id = str(connection["id"])
    outcome = _release_collections(connection_id, connection.get("config") or {})
    try:
        purge_connection_state(connection_id)
    except RequiresPostgresBackend:
        pass
    return outcome


def directory_subscription_cleanup(connection: dict[str, Any]) -> Callable[[], None] | None:
    from connectors.sharepoint.access.walk import access_http
    from connectors.sharepoint.directory_subscriptions import remove_directory_subscription
    from connectors.sharepoint.settings import resolve_sharepoint_settings
    from src.repositories import RequiresPostgresBackend, sharepoint_directory_sync_repo

    connection_id = str(connection["id"])
    try:
        rows = sharepoint_directory_sync_repo().rows(connection_id)
        subscription_ids = [
            str(subscription_id) for _, row in sorted(rows.items()) if (subscription_id := row.get("subscription_id"))
        ]
        if not subscription_ids:
            return None
        settings = resolve_sharepoint_settings(connection)
    except RequiresPostgresBackend:
        return None
    except Exception:
        logger.exception("sharepoint directory subscriptions of connection %s were not read", connection_id)
        return None

    async def remove() -> None:
        async with access_http(settings) as http:
            for subscription_id in subscription_ids:
                await remove_directory_subscription(http, subscription_id)

    def cleanup() -> None:
        try:
            asyncio.run(remove())
        except Exception:
            logger.exception("sharepoint directory subscriptions of connection %s were not removed", connection_id)

    return cleanup


def purge_connection_state(connection_id: str) -> None:
    from src.repositories import (
        sharepoint_acl_repo,
        sharepoint_crawl_items_repo,
        sharepoint_directory_sync_repo,
        sharepoint_state_repo,
    )
    from src.sharepoint_access.readability_cache import publish_invalidation

    sharepoint_acl_repo().purge_connection(connection_id)
    sharepoint_directory_sync_repo().delete_connection(connection_id)
    sharepoint_crawl_items_repo().delete_connection(connection_id)
    sharepoint_state_repo().delete_connection(connection_id)
    publish_invalidation()


def prune_removed_connections() -> list[str]:
    from src.facts.collection_scope import collection_id_of
    from src.repositories import (
        sharepoint_acl_repo,
        sharepoint_directory_sync_repo,
        sharepoint_state_repo,
        source_connections_repo,
    )

    known = (
        sharepoint_acl_repo().connection_ids()
        | set(sharepoint_state_repo().connection_ids())
        | sharepoint_directory_sync_repo().connection_ids()
    )
    live = {str(c["id"]) for c in source_connections_repo().list()}
    removed = sorted(connection_id for connection_id in known - live if collection_id_of(connection_id) is None)
    for connection_id in removed:
        logger.warning("sharepoint connection %s is gone; dropping its access and crawl state", connection_id)
        purge_connection_state(connection_id)
    return removed


def routed_collection_ids(*, excluding_connection_id: str | None = None) -> set[str]:
    from connectors.sharepoint.drive_paths import connection_collection_ids
    from src.repositories import source_connections_repo

    return {
        collection_id
        for other in source_connections_repo().list(source_type="sharepoint")
        if other.get("id") != excluding_connection_id
        for collection_id in connection_collection_ids(other.get("config") or {})
    }


def collection_routed(collection_id: str, *, excluding_connection_id: str | None = None) -> bool:
    return collection_id in routed_collection_ids(excluding_connection_id=excluding_connection_id)


def holds_foreign_files(collection: dict[str, Any]) -> bool:
    from src.repositories import corpus_files_repo

    return collection.get("deleted_at") is None and bool(
        corpus_files_repo().list_ids_outside_sharepoint(collection["id"])
    )


def restore_scope(connection_id: str, scope: dict[str, Any], collection_id: str) -> None:
    from src.repositories import file_corpora_repo, source_connections_repo

    scope_id = scope.get("source_scope_id")

    def _with_scope(rows: Any) -> list[Any] | None:
        current = rows if isinstance(rows, list) else []
        if any(isinstance(r, dict) and r.get("source_scope_id") == scope_id for r in current):
            return None
        return [*current, scope]

    def _without_tombstone(retired: Any) -> dict[str, Any] | None:
        if not isinstance(retired, dict) or scope_id not in retired:
            return None
        return {k: v for k, v in retired.items() if k != scope_id}

    connections = source_connections_repo()
    connections.config_transform_key(connection_id, "scopes", _with_scope)
    connections.config_transform_key(connection_id, "retired_scope_collections", _without_tombstone)
    file_corpora_repo().restore(collection_id)


def release_removed_scope(connection_id: str, scope: dict[str, Any], collection: dict[str, Any], kept: bool) -> None:
    from connectors.sharepoint.site_registration import scope_state_keys

    try:
        release_collection(
            collection,
            kept=kept,
            release={"connection_id": connection_id, "state_keys": scope_state_keys(scope)},
        )
    except Exception:
        restore_scope(connection_id, scope, collection["id"])
        raise


def release_collection(collection: dict[str, Any], *, kept: bool, release: dict[str, Any]) -> None:
    from app.api.collections import _schedule_content_purge, _schedule_derived_purge
    from src.repositories import file_corpora_repo

    collection_id = collection["id"]
    if kept:
        _schedule_content_purge(collection_id, "sharepoint", release)
        return
    _schedule_derived_purge(collection_id)
    file_corpora_repo().soft_delete(collection_id)
    _schedule_content_purge(collection_id, "all", release)


def _release_collections(connection_id: str, config: dict[str, Any]) -> dict[str, list[str]]:
    from app.resource_types import ResourceType
    from connectors.sharepoint.acl_sync import ACL_SYNC_SENTINEL
    from connectors.sharepoint.drive_paths import connection_collection_ids
    from src.repositories import file_corpora_repo, resource_grants_repo

    grants = resource_grants_repo()
    outcome: dict[str, list[str]] = {"retired_collections": [], "kept_collections": []}
    for collection_id in connection_collection_ids(config):
        if collection_routed(collection_id, excluding_connection_id=connection_id):
            continue
        collection = file_corpora_repo().get(collection_id, include_deleted=True)
        if collection is None:
            continue
        kept = holds_foreign_files(collection)
        release_collection(collection, kept=kept, release={"exclude_connection_id": connection_id})
        outcome["kept_collections" if kept else "retired_collections"].append(collection_id)
        for grant in grants.list_all(resource_type=ResourceType.COLLECTION.value):
            if grant.get("resource_id") == collection_id and (grant.get("assigned_by") or "") == ACL_SYNC_SENTINEL:
                grants.delete(grant["id"])
    return outcome
