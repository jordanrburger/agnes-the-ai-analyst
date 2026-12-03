"""Queue a fact-extraction pass for every plain Collection whose indexed files changed.

Reads what the import pipeline wrote, so every ingest path is covered. A change is
remembered only once a new job took it, so a file added while a pass runs is queued
again. A Collection with pending documents is retried after :data:`RETRY`.

The memory of seen changes lives in the worker process: after a restart each
Collection is counted once more, and the job idempotency key drops duplicates.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

RETRY = timedelta(hours=24)
_SEEN: dict[str, tuple[str, datetime]] = {}


def _plain_collections() -> list[str]:
    from connectors.sharepoint.drive_paths import connection_collection_ids
    from src.ingest.document_source_access import reserved_collection_ids
    from src.repositories import file_corpora_repo, source_connections_repo

    skipped = set(reserved_collection_ids())
    for connection in source_connections_repo().list(source_type="sharepoint"):
        skipped.update(connection_collection_ids(connection.get("config") or {}))
    return [corpus["id"] for corpus in file_corpora_repo().list_all() if corpus["id"] not in skipped]


def run(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    from connectors.sharepoint.facts_counts import count_pending_documents
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes
    from connectors.sharepoint.facts_gate import chained_pass_skip
    from connectors.sharepoint.facts_pass_limits import facts_jobs_in_flight
    from src.facts.collection_scope import ledger_key
    from src.repositories import corpus_file_sources_repo, use_pg

    if not use_pg() or chained_pass_skip() is not None:
        return {"skipped": "extraction_off", "queued": []}

    changes = corpus_file_sources_repo().latest_indexed_changes()
    now = datetime.now(UTC)
    queued: list[str] = []
    for collection_id in _plain_collections():
        change = changes.get(collection_id)
        if change is None:
            continue
        last = _SEEN.get(collection_id)
        if last and last[0] == change and now - last[1] < RETRY:
            continue
        key = ledger_key(collection_id)
        if facts_jobs_in_flight(key):
            continue
        pending = count_pending_documents(key)
        if pending:
            if all(job["deduped"] for job in enqueue_facts_extraction_passes(key, pending=pending)):
                continue
            queued.append(key)
        _SEEN[collection_id] = (change, now)
    return {"queued": queued}
