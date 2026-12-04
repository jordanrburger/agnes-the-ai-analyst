from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

RETRY = timedelta(hours=24)
MAX_IN_FLIGHT = 2
PRIORITY = -2
_SEEN: dict[str, tuple[str, int, datetime | None]] = {}
_SUBMITTED: set[str] = set()


def _eligible_collections() -> list[str]:
    from src.ingest.document_source_access import reserved_collection_ids
    from src.repositories import file_corpora_repo, resource_grants_repo
    from src.sharepoint_access.connection_removal import routed_collection_ids

    shared = {grant["resource_id"] for grant in resource_grants_repo().list_all(resource_type="collection")}
    eligible = shared - set(reserved_collection_ids()) - routed_collection_ids()
    position = {collection_id: index for index, collection_id in enumerate(_SEEN)}
    found = [c["id"] for c in file_corpora_repo().list_all() if c["id"] in eligible]
    return sorted(found, key=lambda collection_id: position.get(collection_id, -1))


def _enqueue(key: str, pending: int, **extra: Any) -> list[dict[str, Any]]:
    from connectors.sharepoint.facts_extraction import enqueue_facts_extraction_passes

    return enqueue_facts_extraction_passes(
        key, extra_payload={"sweep": True, **extra}, pending=pending, priority=PRIORITY
    )


def may_run(key: str) -> bool:
    from src.facts.collection_scope import collection_id_of

    return collection_id_of(key) in _eligible_collections()


def _remember(collection_id: str, change: str, pending: int, wait_until: datetime | None = None) -> None:
    _SEEN.pop(collection_id, None)
    _SEEN[collection_id] = (change, pending, wait_until)


def run() -> dict[str, Any]:
    from connectors.sharepoint.facts_counts import count_pending_documents
    from connectors.sharepoint.facts_gate import streamed_pass_ready
    from connectors.sharepoint.facts_pass_limits import batch_results_in_flight
    from connectors.sharepoint.facts_transport import pass_resolves_to_batch
    from src.facts.collection_scope import KEY_PREFIX, ledger_key
    from src.repositories import corpus_file_sources_repo, jobs_repo, use_pg

    if not use_pg() or not streamed_pass_ready():
        _SEEN.update({collection_id: ("", 0, None) for collection_id in _SEEN})
        return {"skipped": "extraction_off", "queued": []}

    live = jobs_repo().list_by_idempotency_prefix(
        f"sharepoint-facts-extraction:{KEY_PREFIX}", statuses=("queued", "running")
    )
    busy = {str((job.get("payload_json") or {}).get("connection_id")) for job in live}
    slots = MAX_IN_FLIGHT - len(live)
    queued: list[str] = []
    eligible = _eligible_collections()
    for key in sorted(_SUBMITTED - busy):
        if not (may_run(key) and batch_results_in_flight(key)):
            _SUBMITTED.discard(key)
        elif pass_resolves_to_batch(key):
            _enqueue(key, 0, max_documents=0)
            queued.append(key)
            busy.add(key)
            slots -= 1
    if slots <= 0:
        return {"queued": queued}

    changes = corpus_file_sources_repo().latest_indexed_changes(eligible)
    now = datetime.now(UTC)
    for collection_id in eligible:
        if slots <= 0:
            break
        change = changes.get(collection_id)
        key = ledger_key(collection_id)
        if change is None or key in busy:
            continue
        last = _SEEN.get(collection_id)
        same = last if last and last[0] == change else None
        if same and (same[1] == 0 or (same[2] and now < same[2])):
            continue
        pending = count_pending_documents(key)
        stuck = same and not same[2] and pending and pending >= same[1]
        if stuck and not batch_results_in_flight(key):
            _remember(collection_id, change, pending, now + RETRY)
            continue
        if pending:
            jobs = _enqueue(key, pending)
            if all(job["deduped"] for job in jobs):
                continue
            queued.append(key)
            _SUBMITTED.add(key)
            slots -= len(jobs)
        _remember(collection_id, change, pending)
    return {"queued": queued}
