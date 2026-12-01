from __future__ import annotations

import logging
import time
from collections.abc import Callable
from functools import partial
from datetime import UTC, datetime, timedelta
from typing import Any

from src.ingest.embeddings import (
    background_rest_seconds,
    embed_configured_texts,
    embed_texts,
    embeds_on_cpu,
    embedding_source_available,
    endpoint_fill_key,
    forget_retired,
    promote_if_complete,
    retire_old_vectors,
    search_vector_key,
    serving_model_key,
    SERVING_TTL_S,
    switch_search_to,
    target_model_key,
    transition_enabled,
)
from src.repositories import corpus_chunks_repo, embedding_serving_repo, jobs_repo


logger = logging.getLogger(__name__)


class EmbeddingBackfillFailed(RuntimeError):
    pass


KIND = "corpus-chunks-embed"
BATCH_SIZE = 64
CPU_BATCH_SIZE = 8
TIME_BUDGET_SECONDS = 60.0
CONTINUATION_PRIORITY = -1
FILL_WINDOW = 2000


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
    on_cpu = embeds_on_cpu()
    if batch_size is None:
        batch_size = CPU_BATCH_SIZE if on_cpu else BATCH_SIZE
    started = clock()
    deadline = started + time_budget_seconds
    endpoint_key = endpoint_fill_key()
    if endpoint_key is not None:
        state = embedding_serving_repo()
        state.drop_fills(keep=endpoint_key)
        if not _filled(state, endpoint_key, repo):
            return _walk(repo, state, endpoint_key, embed_configured_texts, batch_size, deadline, clock, on_cpu)
        target: str | None = endpoint_key
        embed = embed_configured_texts
    else:
        target = target_model_key() if transition_enabled() else None
        if target is not None:
            serving = serving_model_key()
            state = embedding_serving_repo()
            state.drop_fills(keep=serving)
            pending = state.find_fill(serving)
            if pending is not None and not pending["done"]:
                rebuild = partial(embed_texts, model_key=serving)
                return _walk(repo, state, serving, rebuild, batch_size, deadline, clock, on_cpu)
            if serving != target:
                forget_retired()
        embed = embed_texts if target is None else partial(embed_texts, model_key=target)
    for_model = {} if target is None else {"model": target}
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
        embedded += _store(repo, rows, embed, for_model, embedded)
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


def _store(repo, rows: list[dict[str, Any]], embed, for_model: dict[str, str], embedded: int) -> int:
    vectors = embed([row["text"] for row in rows])
    if vectors is None or len(vectors) != len(rows):
        raise EmbeddingBackfillFailed(
            f"embedder_degraded: the embedding model would not load, answer or encode after {embedded} chunk(s); "
            "check the embedding endpoint or restart the worker"
        )
    return repo.set_missing_embeddings({row["id"]: vector for row, vector in zip(rows, vectors)}, **for_model)


def _filled(state, model: str, repo) -> bool:
    fill = state.find_fill(model)
    if search_vector_key() != model or fill is None or not fill["done"]:
        return False
    if repo.has_missing_embedding_index():
        return True
    state.restart_fill(model)
    return False


def _walk(repo, state, model: str, embed, batch_size: int, deadline: float, clock, on_cpu: bool) -> dict[str, Any]:
    started = clock()
    embedded = 0
    while clock() < deadline:
        position = state.fill(model)["after_id"]
        if position is None:
            state.restart_fill(model)
        rows, end = repo.scan_missing_embeddings(after_id=position, window=FILL_WINDOW, model=model)
        done = 0
        while done < len(rows) and clock() < deadline:
            batch = rows[done : done + batch_size]
            embedded += _store(repo, batch, embed, {"model": model}, embedded)
            state.advance_fill(model, batch[-1]["id"], len(batch))
            done += len(batch)
        if done < len(rows):
            break
        if end is None:
            return _end_pass(state, model, embedded)
        state.advance_fill(model, end, 0)
    return _walked(embedded, True, background_rest_seconds(clock() - started) if on_cpu else 0.0)


def _end_pass(state, model: str, embedded: int) -> dict[str, Any]:
    fill = state.fill(model)
    if "#" in model and search_vector_key() != model:
        if fill["found"] > FILL_WINDOW:
            state.restart_fill(model)
            return _walked(embedded, True, 0.0)
        switch_search_to(model)
        return _walked(embedded, True, 2 * SERVING_TTL_S)
    if fill["found"]:
        state.restart_fill(model)
        return _walked(embedded, True, 0.0)
    switched = state.switched_at()
    if switched is not None and (fill["pass_started_at"] - switched).total_seconds() < 2 * SERVING_TTL_S:
        state.restart_fill(model)
        return _walked(embedded, True, 2 * SERVING_TTL_S)
    state.finish_fill(model)
    return _walked(embedded, False, 0.0)


def _walked(embedded: int, remaining: bool, rest_seconds: float) -> dict[str, Any]:
    return {
        "status": "ok",
        "reason": None,
        "embedded": embedded,
        "remaining": remaining,
        "after_id": None,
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
