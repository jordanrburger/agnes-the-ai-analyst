from __future__ import annotations

import time
from typing import Any

from src.artifacts import search_models as models

PROBE_TIMEOUT_S = 15.0
QUERY = "How do I reset my password?"
DOCUMENTS = ["Steps to reset a forgotten password from the sign-in page.", "Quarterly revenue by region."]


def _result(state: str, detail: str, started: float | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"state": state, "detail": detail, **extra}
    if started is not None:
        out["ms"] = round((time.monotonic() - started) * 1000)
    return out


def check_embeddings() -> dict[str, Any]:
    config = models.embeddings_config()
    if config is None:
        return _result(
            "off", "No embedding model: set search.embeddings.url and .model, or use an image with the built-in model."
        )
    source = "built-in" if config.builtin else "endpoint"
    started = time.monotonic()
    try:
        returned = len(models.probe_embedding(config, QUERY, timeout_s=PROBE_TIMEOUT_S))
    except models.SearchModelError as exc:
        return _result("failed", str(exc), started, source=source, model=config.model)
    ms = round((time.monotonic() - started) * 1000)
    common = {"source": source, "model": config.model, "returned_dimensions": returned}
    if returned != config.dimensions:
        return _result(
            "failed",
            f"The model returns {returned} numbers per text; set search.embeddings.dimensions to {returned}.",
            started,
            **common,
        )
    if ms > config.timeout_ms and not config.builtin:
        return _result(
            "slow",
            f"Answered in {ms} ms; a search waits {config.timeout_ms} ms (search.embeddings.timeout_ms) and then uses words only.",
            started,
            **common,
        )
    return _result("ok", "The embedding model answers.", started, **common)


def check_reranker() -> dict[str, Any]:
    config = models.reranker_config()
    if config is None:
        return _result("off", "No re-ranking model; results are ranked by meaning and words only.")
    started = time.monotonic()
    try:
        scores = models.rerank(config, QUERY, DOCUMENTS, time.monotonic() + PROBE_TIMEOUT_S)
    except models.SearchModelError as exc:
        return _result("failed", str(exc), started, model=config.model)
    if scores[0] <= scores[1]:
        return _result(
            "failed",
            "The re-ranker scored an unrelated text above a matching one; check search.reranker.model and prompt_template.",
            started,
            model=config.model,
        )
    ms = round((time.monotonic() - started) * 1000)
    if ms > config.timeout_ms:
        return _result(
            "slow",
            f"Answered in {ms} ms; a search waits {config.timeout_ms} ms (search.reranker.timeout_ms) and then skips re-ranking.",
            started,
            model=config.model,
        )
    return _result("ok", "The re-ranking model answers and orders a matching text first.", started, model=config.model)


def check() -> dict[str, Any]:
    embeddings, reranker = check_embeddings(), check_reranker()
    ready = embeddings["state"] in ("ok", "slow") and reranker["state"] in ("ok", "slow", "off")
    return {"ready": ready, "embeddings": embeddings, "reranker": reranker}
