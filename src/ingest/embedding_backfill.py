from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from src.ingest.embeddings import embed_texts, embedding_extra_installed
from src.repositories import corpus_chunks_repo


class EmbeddingBackfillFailed(RuntimeError):
    pass


BATCH_SIZE = 64
TIME_BUDGET_SECONDS = 60.0


def backfill_missing_embeddings(
    *,
    batch_size: int = BATCH_SIZE,
    time_budget_seconds: float = TIME_BUDGET_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if not embedding_extra_installed():
        return {"status": "skipped", "reason": "the agnes[embeddings] extra is not installed", "embedded": 0}
    repo = corpus_chunks_repo()
    deadline = clock() + time_budget_seconds
    after_id: str | None = None
    embedded = 0
    while clock() < deadline:
        rows = repo.list_missing_embeddings(after_id=after_id, limit=batch_size)
        if not rows:
            return {"status": "ok", "reason": None, "embedded": embedded, "remaining": False}
        vectors = embed_texts([row["text"] for row in rows])
        if vectors is None or len(vectors) != len(rows):
            raise EmbeddingBackfillFailed(
                f"embedder_degraded: the embedding model would not load or encode after {embedded} chunk(s); "
                "restart the worker to recover"
            )
        embedded += repo.set_missing_embeddings({row["id"]: vector for row, vector in zip(rows, vectors)})
        after_id = rows[-1]["id"]
    return {"status": "ok", "reason": None, "embedded": embedded, "remaining": True}
