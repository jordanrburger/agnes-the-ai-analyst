from __future__ import annotations

import logging
import time
from typing import Any

from src.ingest.embedding_backfill import KIND as EMBED_KIND
from src.repositories import corpus_files_repo, jobs_repo

logger = logging.getLogger(__name__)

CACHE_SECONDS = 30.0
CACHE_MAX_SCOPES = 64
FILES_IN_PROGRESS = frozenset({"pending", "processing"})
NOTE = (
    "Indexing of these collections is not finished: files are still being read or passages are still being "
    "embedded. A passage that is not embedded can only be found by words it shares with the query, so a "
    "query in another language than the documents can miss it. "
    "An empty or weak result is not proof that the documents lack the answer: retry in a few minutes, "
    "or search with words that appear in the documents."
)

_cache: dict[tuple[str, ...], tuple[float, dict[str, Any] | None]] = {}


def index_progress(corpus_ids: list[str]) -> dict[str, Any] | None:
    key = tuple(sorted(corpus_ids))
    now = time.monotonic()
    cached = _cache.get(key)
    if cached is not None and now - cached[0] < CACHE_SECONDS:
        return cached[1]
    try:
        counts = corpus_files_repo().status_counts_for_corpora(list(key))
        files = any(
            status in FILES_IN_PROGRESS for by_status in counts.values() for status, n in by_status.items() if n
        )
        jobs = jobs_repo().counts_by_kind([EMBED_KIND])[EMBED_KIND]
        embedding = bool(jobs["queued"] or jobs["running"])
    except Exception:
        logger.warning("index progress unreadable for %d collection(s)", len(key), exc_info=True)
        return None
    progress = (
        {"files_in_progress": files, "embedding_running": embedding, "note": NOTE} if files or embedding else None
    )
    if len(_cache) >= CACHE_MAX_SCOPES:
        _cache.clear()
    _cache[key] = (now, progress)
    return progress
