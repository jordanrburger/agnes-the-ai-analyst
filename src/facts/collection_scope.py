from __future__ import annotations

from collections.abc import Sequence
from typing import Tuple

KEY_PREFIX = "collection-"


def ledger_key(collection_id: str) -> str:
    return f"{KEY_PREFIX}{collection_id}"


def collection_document_counts(collection_id: str, *, doc_ids: Sequence[str] | None = None) -> Tuple[int, int]:
    from connectors.sharepoint.facts_counts import count_candidates
    from src.repositories import corpus_file_sources_repo

    wanted = {str(d) for d in doc_ids} if doc_ids else None
    return count_candidates(
        ledger_key(collection_id),
        lambda: corpus_file_sources_repo().pending_extraction_candidates([collection_id], source_anchored=False),
        wanted=wanted,
    )
