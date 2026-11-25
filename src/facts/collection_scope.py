from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Dict, Optional, Tuple

KEY_PREFIX = "collection-"


def ledger_key(collection_id: str) -> str:
    return f"{KEY_PREFIX}{collection_id}"


def collection_id_of(key: str) -> Optional[str]:
    return key[len(KEY_PREFIX) :] if key.startswith(KEY_PREFIX) and len(key) > len(KEY_PREFIX) else None


def resolve_scope(connection_id: str) -> Optional[Dict[str, Any]]:
    from src.repositories import file_corpora_repo, source_connections_repo

    collection_id = collection_id_of(connection_id)
    if collection_id is None:
        connection = source_connections_repo().get(connection_id)
        return connection if connection is not None and connection.get("source_type") == "sharepoint" else None
    if file_corpora_repo().get(collection_id) is None:
        return None
    return {
        "id": connection_id,
        "source_type": "collection",
        "config": {"scopes": [{"source_scope_id": collection_id, "collection_id": collection_id}]},
    }


def collection_document_counts(collection_id: str, *, doc_ids: Sequence[str] | None = None) -> Tuple[int, int]:
    from connectors.sharepoint.facts_counts import count_candidates
    from src.repositories import corpus_file_sources_repo

    wanted = {str(d) for d in doc_ids} if doc_ids else None
    return count_candidates(
        ledger_key(collection_id),
        lambda: corpus_file_sources_repo().pending_extraction_candidates([collection_id], source_anchored=False),
        wanted=wanted,
    )


def run_collection_facts_extraction(collection_id: str, **kwargs: Any) -> Dict[str, Any]:
    from connectors.sharepoint.facts_extraction import run_facts_extraction
    from src.repositories import corpus_file_sources_repo

    corpus_file_sources_repo().anchor_documents(collection_id)
    return run_facts_extraction(ledger_key(collection_id), **kwargs)
