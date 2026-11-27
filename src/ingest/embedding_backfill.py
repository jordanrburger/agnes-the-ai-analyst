from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import partial
from datetime import UTC, datetime, timedelta
from typing import Any

from src.ingest.embeddings import (
    background_rest_seconds,
    embed_texts,
    embeds_on_cpu,
    embedding_source_available,
    forget_retired,
    promote_if_complete,
    retire_old_vectors,
    serving_model_key,
    SERVING_TTL_S,
    target_model_key,
    transition_enabled,
)
from src.repositories import corpus_chunks_repo, jobs_repo


logger = logging.getLogger(__name__)


class EmbeddingBackfillFailed(RuntimeError):
    pass


KIND = "corpus-chunks-embed"
BATCH_SIZE = 64
CPU_BATCH_SIZE = 8
TIME_BUDGET_SECONDS = 60.0
CONTINUATION_PRIORITY = -1


def backfill_missing_embeddings(
    *,
    after_id: str | None = None,
    batch_size: int | None = None,
    time_budget_seconds: float = TIME_BUDGET_SECONDS,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if not embedding_source_available():
        return {
            "status": "skipped",
            "reason": "no embedding source: the agnes[embeddings] extra is not installed and no embedding endpoint is set",
            "embedded": 0,
        }
    repo = corpus_chunks_repo()
    target = target_model_key() if transition_enabled() else None
    if target is not None and serving_model_key() != target:
        forget_retired()
    for_model = {} if target is None else {"model": target}
    embed = embed_texts if target is None else partial(embed_texts, model_key=target)
    on_cpu = embeds_on_cpu()
    if batch_size is None:
        batch_size = CPU_BATCH_SIZE if on_cpu else BATCH_SIZE
    started = clock()
    deadline = started + time_budget_seconds
    started_mid_table = after_id is not None
    embedded = 0
    while clock() < deadline:
        rows = repo.list_missing_embeddings(after_id=after_id, limit=batch_size, **for_model)
        if not rows:
            promote_if_complete()
            retiring = _retire_old_vectors()
            return {
                "status": "ok",
                "reason": None,
                "embedded": embedded,
                "remaining": started_mid_table or retiring,
                "after_id": None,
                "rest_seconds": max(SERVING_TTL_S, background_rest_seconds(clock() - started)) if retiring else 0.0,
            }
        vectors = embed([row["text"] for row in rows])
        if vectors is None or len(vectors) != len(rows):
            raise EmbeddingBackfillFailed(
                f"embedder_degraded: the embedding model would not load or encode after {embedded} chunk(s); "
                "restart the worker to recover"
            )
        embedded += repo.set_missing_embeddings({row["id"]: vector for row, vector in zip(rows, vectors)}, **for_model)
        after_id = rows[-1]["id"]
    rest_seconds = background_rest_seconds(clock() - started) if on_cpu else 0.0
    return {
        "status": "ok",
        "reason": None,
        "embedded": embedded,
        "remaining": True,
        "after_id": after_id,
        "rest_seconds": rest_seconds,
    }


def _retire_old_vectors() -> bool:
    try:
        return retire_old_vectors()
    except Exception:
        logger.exception("embeddings: removing the vectors of the previous model failed")
        return False


def continue_backfill(result: dict[str, Any] | None) -> bool:
    if not result or result.get("status") != "ok" or not result.get("remaining"):
        return False
    after_id = result.get("after_id")
    if after_id is not None and not result.get("embedded"):
        return False
    rest = result.get("rest_seconds") or 0
    row = jobs_repo().enqueue(
        KIND,
        {} if after_id is None else {"after_id": after_id},
        priority=CONTINUATION_PRIORITY,
        idempotency_key=KIND,
        run_after=datetime.now(UTC) + timedelta(seconds=rest) if rest else None,
    )
    return bool(row) and not row.get("deduped")
