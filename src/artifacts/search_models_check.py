from __future__ import annotations

import dataclasses
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from src.artifacts import search_models as models

PROBE_TIMEOUT_S = 15.0
QUERY = "How do I reset my password?"
DOCUMENTS = ["Steps to reset a forgotten password from the sign-in page.", "Quarterly revenue by region."]


def _verdict(state: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"state": state, "detail": detail, **extra}


def _timed(call: Any) -> tuple[Any, int]:
    started = time.monotonic()
    try:
        return call(), round((time.monotonic() - started) * 1000)
    except models.SearchModelError as exc:
        return exc, round((time.monotonic() - started) * 1000)


def check_embeddings() -> dict[str, Any]:
    if models.half_set("embeddings"):
        return _verdict(
            "failed",
            "Set both search.embeddings.url and search.embeddings.model; with only one, search uses words only.",
        )
    config = models.embeddings_config()
    if config is None:
        return _verdict(
            "off", "No embedding model: set search.embeddings.url and .model, or use an image with the built-in model."
        )
    vector, ms = _timed(lambda: models.probe_embedding(config, QUERY, timeout_s=PROBE_TIMEOUT_S))
    common = {"source": models.BUILTIN if config.builtin else "endpoint", "model": config.model, "ms": ms}
    if isinstance(vector, models.SearchModelError):
        return _verdict("failed", str(vector), **common)
    common["returned_dimensions"] = len(vector)
    if len(vector) != config.dimensions:
        return _verdict(
            "failed",
            f"The model returns {len(vector)} numbers per text; set search.embeddings.dimensions to {len(vector)}.",
            **common,
        )
    if ms > config.timeout_ms and not config.builtin:
        return _verdict(
            "slow",
            f"Answered in {ms} ms; a search waits {config.timeout_ms} ms (search.embeddings.timeout_ms) and then uses words only.",
            **common,
        )
    return _verdict("ok", "The embedding model answers.", **common)


def check_reranker() -> dict[str, Any]:
    if models.half_set("reranker"):
        return _verdict(
            "failed",
            "Set both search.reranker.url and search.reranker.model; with only one, results are not re-ranked.",
        )
    config = models.reranker_config()
    if config is None:
        return _verdict("off", "No re-ranking model; results are ranked by meaning and words only.")
    patient = dataclasses.replace(config, timeout_ms=round(PROBE_TIMEOUT_S * 1000))
    scores, ms = _timed(lambda: models.rerank(patient, QUERY, DOCUMENTS, time.monotonic() + PROBE_TIMEOUT_S))
    common = {"model": config.model, "ms": ms}
    if isinstance(scores, models.SearchModelError):
        return _verdict("failed", str(scores), **common)
    if scores[0] <= scores[1]:
        return _verdict(
            "failed",
            "The re-ranker scored an unrelated text above a matching one; check search.reranker.model and prompt_template.",
            **common,
        )
    if ms > config.timeout_ms:
        return _verdict(
            "slow",
            f"Answered in {ms} ms; a search waits {config.timeout_ms} ms (search.reranker.timeout_ms) and then skips re-ranking.",
            **common,
        )
    return _verdict("ok", "The re-ranking model answers and orders a matching text first.", **common)


def check() -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=2) as pool:
        waiting = pool.submit(check_embeddings), pool.submit(check_reranker)
        embeddings, reranker = (probe.result() for probe in waiting)
    ready = embeddings["state"] == "ok" and reranker["state"] in ("ok", "off")
    return {"ready": ready, "embeddings": embeddings, "reranker": reranker}
