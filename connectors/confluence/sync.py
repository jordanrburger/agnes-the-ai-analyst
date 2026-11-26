from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from connectors.confluence.source import ConfluenceSourceError
from src.ingest.scheduled_document_sync import DELETION_REFUSED, record_run, sync_settings, sync_state
from src.ingest.source_sync import CollectionSink, SourceChange, sync_documents

logger = logging.getLogger(__name__)

SOURCE_TYPE = "confluence_service"
MASS_DELETE_MINIMUM = 10


def sync_connection(row: dict[str, Any], *, force: bool, job_id: Any) -> tuple[dict[str, int] | None, str | None]:
    from src.repositories import document_reader_access_repo, source_connections_repo

    connection_id = str(row["id"])
    with document_reader_access_repo().connection_lock(connection_id, shared=False) as acquired:
        if not acquired:
            return None, "the connection is being synced or edited"
        current = source_connections_repo().get(connection_id)
        if current is None or current.get("source_type") != SOURCE_TYPE:
            return None, "connection not found"
        config = sync_settings(current)
        started = datetime.now(UTC).isoformat()
        counts = inventory = None
        try:
            counts, error, inventory = _sync_space(connection_id, config, force=force)
        except ConfluenceSourceError as exc:
            error = str(exc)
        except Exception as exc:
            logger.warning("Confluence sync: connection %s failed (%s)", connection_id, type(exc).__name__)
            error = "Confluence sync failed. Check the connection and try again."
        record_run(
            connection_id, config, started=started, job_id=job_id, counts=counts, error=error, inventory=inventory
        )
        return counts, error


def _sync_space(
    connection_id: str, config: dict[str, Any], *, force: bool
) -> tuple[dict[str, int], str | None, dict[str, str] | None]:
    from connectors.confluence.service import open_service_source, service_stable_id_prefix
    from src.collection_sources import connections_for_collection
    from src.ingest.document_source_access import reserved_connection_id
    from src.repositories import (
        connection_secrets_repo,
        corpus_file_sources_repo,
        document_reader_access_repo,
        file_corpora_repo,
    )

    collection_id = str(config["collection_id"])
    with document_reader_access_repo().collection_lock(collection_id, shared=True) as acquired:
        collection = file_corpora_repo().get(collection_id)
        if not acquired or collection is None or collection.get("deleted_at") is not None:
            raise ConfluenceSourceError("the destination Collection is unavailable")
        owners = connections_for_collection(collection_id, include_acl_zones=True)
        other_connections = any(other.get("id") != connection_id for other in owners)
        if reserved_connection_id(collection_id) is not None or other_connections:
            raise ConfluenceSourceError("the destination Collection is bound to another source")
        token = connection_secrets_repo().get(connection_id)
        if not token:
            raise ConfluenceSourceError("the Confluence service account token has not been stored")
        prefix = service_stable_id_prefix(connection_id, config)
        source_files = corpus_file_sources_repo()
        stored = source_files.stable_ids(collection_id, prefix)
        saved = sync_state(config).get("inventory")
        previous = dict.fromkeys(stored, "")
        if isinstance(saved, dict) and saved:
            indexed = source_files.stable_ids(collection_id, prefix, indexed_only=True)
            previous.update({stable_id: saved.get(stable_id, "") for stable_id in stored & indexed})
        with open_service_source(connection_id, config, token, previous) as source:
            changes = list(source.changes(None))
            _, inventory = source.completed_checkpoint()
            sink = CollectionSink(atomic_replacement=True)
            result = sync_documents(
                source,
                collection_id,
                sink=sink,
                changes=(change for change in changes if not change.deleted and change.stable_id in stored),
            )
            result.unchanged += sum(previous.get(stable_id) == version for stable_id, version in inventory.items())
            removals = {change.stable_id for change in changes if change.deleted}
            removals.update(stored & result.unindexable)
            if not force and len(stored) >= MASS_DELETE_MINIMUM and len(removals) * 2 > len(stored):
                raise ConfluenceSourceError(
                    f"{len(removals)} of {len(stored)} indexed pages would be removed. {DELETION_REFUSED}. "
                    "Check the Space and its permissions, then confirm the removal."
                )
            added = sync_documents(
                source,
                collection_id,
                sink=sink,
                changes=(change for change in changes if not change.deleted and change.stable_id not in stored),
            )
            result.added += added.added
            result.updated += added.updated
            result.unchanged += added.unchanged
            result.failed.update(added.failed)
            for stable_id in result.unindexable | added.unindexable:
                result.failed.pop(stable_id, None)
            if removals and not result.failed:
                source.probe_service_space()
                removed = sync_documents(
                    source,
                    collection_id,
                    sink=sink,
                    changes=(SourceChange(stable_id, deleted=True) for stable_id in sorted(removals)),
                )
                result.deleted = removed.deleted
                result.failed.update(removed.failed)
        checkpoint = None
        if not result.failed:
            indexed = source_files.stable_ids(collection_id, prefix, indexed_only=True)
            checkpoint = {
                stable_id: fingerprint for stable_id, fingerprint in inventory.items() if stable_id in indexed
            }
    error = None
    if result.failed:
        failed_count = len(result.failed)
        error = f"Confluence could not synchronize {failed_count} {'page' if failed_count == 1 else 'pages'}."
        kept = len(removals) - result.deleted
        if kept:
            error += (
                f" The index is retaining {kept} previously indexed {'page' if kept == 1 else 'pages'} "
                "pending a successful sync."
            )
    return (
        {
            "added": result.added,
            "updated": result.updated,
            "unchanged": result.unchanged,
            "deleted": result.deleted,
            "failed_count": len(result.failed),
        },
        error,
        checkpoint,
    )
