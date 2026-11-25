from __future__ import annotations

from typing import Any, Dict, Optional

KEY_PREFIX = "collection-"


def ledger_key(collection_id: str) -> str:
    return f"{KEY_PREFIX}{collection_id}"


def collection_id_of(key: str) -> Optional[str]:
    return key[len(KEY_PREFIX) :] if key.startswith(KEY_PREFIX) and len(key) > len(KEY_PREFIX) else None


def requires_reader_scope(collection_id: str) -> bool:
    from src.repositories import use_pg
    from src.sharepoint_access.graph_ingest import has_managed_document_collections

    return use_pg() and has_managed_document_collections({collection_id})


def resolve_scope(connection_id: str) -> Optional[Dict[str, Any]]:
    from src.repositories import corpus_file_sources_repo, file_corpora_repo, source_connections_repo
    from src.sharepoint_access.connection_removal import collection_routed

    collection_id = collection_id_of(connection_id)
    if collection_id is None:
        connection = source_connections_repo().get(connection_id)
        return connection if connection is not None and connection.get("source_type") == "sharepoint" else None
    if requires_reader_scope(collection_id):
        from connectors.sharepoint.facts_extraction import FactsExtractionUnavailable

        raise FactsExtractionUnavailable("facts extraction: managed Collections require a reader-scoped producer")
    if file_corpora_repo().get(collection_id) is None or collection_routed(collection_id):
        return None
    corpus_file_sources_repo().anchor_documents(collection_id)
    return {
        "id": connection_id,
        "source_type": "collection",
        "config": {"scopes": [{"source_scope_id": collection_id, "collection_id": collection_id}]},
    }


def drop_ledger(collection_id: str) -> None:
    from src.repositories import sharepoint_state_repo, use_pg

    if use_pg():
        sharepoint_state_repo().delete(ledger_key(collection_id), "facts")
