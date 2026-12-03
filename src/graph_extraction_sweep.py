"""Queue fact-extraction passes for shared Collections whose indexed files changed.

Reads what the import pipeline wrote, so every ingest path is covered. Only a
Collection granted to a group is read: a private upload is not sent to a model by
itself. A change is remembered only once a new job took it, so a file added while a
pass runs is queued again. A Collection with pending documents is retried after
:data:`RETRY`. At most :data:`MAX_IN_FLIGHT` Collection passes wait or run at once,
because they share the extraction lane with crawls.

The memory of seen changes lives in the worker process: after a restart each
Collection is counted once more, and the job idempotency key drops duplicates.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

RETRY = timedelta(hours=24)
MAX_IN_FLIGHT = 2
_SEEN: dict[str, tuple[str, datetime]] = {}


def _shared_plain_collections() -> list[str]:
    """Longest-unqueued first, so a Collection that keeps changing starves no other."""
    from connectors.sharepoint.drive_paths import connection_collection_ids
    from src.ingest.document_source_access import reserved_collection_ids
    from src.repositories import file_corpora_repo, resource_grants_repo, source_connections_repo

    skipped = set(reserved_collection_ids())
    for connection in source_connections_repo().list(source_type="sharepoint"):
        skipped.update(connection_collection_ids(connection.get("config") or {}))
    shared = {grant["resource_id"] for grant in resource_grants_repo().list_all(resource_type="collection")}
    found = [c["id"] for c in file_corpora_repo().list_all() if c["id"] in shared - skipped]
    return sorted(found, key=lambda cid: _SEEN[cid][1] if cid in _SEEN else datetime.min.replace(tzinfo=UTC))


def _keys_in_flight() -> set[str]:
    from src.repositories import jobs_repo

    return {
        str((job.get("payload_json") or {}).get("connection_id"))
        for status in ("queued", "running")
        for job in jobs_repo().list(kind="sharepoint-facts-extraction", status=status, limit=200)
    }


def run(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    from connectors.sharepoint.facts_counts import count_pending_documents
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes
    from connectors.sharepoint.facts_gate import chained_pass_skip
    from connectors.sharepoint.facts_pass_limits import facts_extraction_readiness
    from src.facts.collection_scope import collection_id_of, ledger_key
    from src.repositories import corpus_file_sources_repo, use_pg

    if not use_pg() or chained_pass_skip() is not None or not facts_extraction_readiness()[0]:
        return {"skipped": "extraction_off", "queued": []}

    changes = corpus_file_sources_repo().latest_indexed_changes()
    now = datetime.now(UTC)
    busy = _keys_in_flight()
    slots = MAX_IN_FLIGHT - sum(1 for key in busy if collection_id_of(key))
    queued: list[str] = []
    for collection_id in _shared_plain_collections():
        if slots <= 0:
            break
        change = changes.get(collection_id)
        if change is None:
            continue
        last = _SEEN.get(collection_id)
        if last and last[0] == change and now - last[1] < RETRY:
            continue
        key = ledger_key(collection_id)
        if key in busy:
            continue
        pending = count_pending_documents(key)
        if pending:
            if all(job["deduped"] for job in enqueue_facts_extraction_passes(key, pending=pending)):
                continue
            queued.append(key)
            slots -= 1
        _SEEN[collection_id] = (change, now)
    return {"queued": queued}
