from __future__ import annotations

import dataclasses
import logging
import time
from typing import Any

import sqlalchemy as sa

from src.artifacts import search_models as models

log = logging.getLogger(__name__)

PROBE_TIMEOUT_S = 15.0
PENDING_CAP = 1000
QUERY = "How do I reset my password?"
DOCUMENTS = ["Steps to reset a forgotten password from the sign-in page.", "Quarterly revenue by region."]


def _verdict(state: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"state": state, "detail": detail, **extra}


def _hint(error: str) -> str | None:
    if "not allowlisted" in error:
        return (
            "Ask whoever runs this instance to put the model server's host:port on AGNES_LLM_BASE_URL_HOST_ALLOWLIST "
            "(fleet instances: llm_base_url_host_allowlist)."
        )
    if "answered 401" in error or "answered 403" in error:
        return (
            "The model server wants a valid API key (none is sent when none is stored): store or replace it with "
            "agnes admin search-key set --value-stdin."
        )
    if "answered 404" in error:
        return (
            "The route or the model was not found: check the path of the address in search.embeddings.url or "
            "search.reranker.url, and that the server serves the configured model name."
        )
    if "answered 5" in error:
        return "The model server failed on the call: read its log."
    if "call failed" in error or "deadline exhausted" in error:
        return "The model server did not answer in time or could not be reached: check the address, the network and that the server runs."
    if "embeddings answer" in error:
        return "The answer is not in the OpenAI embeddings shape: {data: [{index, embedding}]}."
    if "rerank answer" in error:
        return "The answer is not in the vLLM or Jina rerank shape: {results: [{index, relevance_score}]}."
    if "invalid JSON" in error:
        return "The address answers with something that is not JSON: check that it points at the model API route."
    return None


def _failure(error: str, common: dict[str, Any]) -> dict[str, Any]:
    hint = _hint(error)
    return _verdict("failed", error, **common, **({"hint": hint} if hint else {}))


def _with_breaker(common: dict[str, Any], url: str, state: str) -> dict[str, Any]:
    if not url:
        return common
    if state == "ok":
        models.breaker_close(url)
    return {**common, "breaker": models.breaker_state(url)}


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
    url = "" if config.builtin else config.url
    if isinstance(vector, models.SearchModelError):
        return _failure(str(vector), _with_breaker(common, url, "failed"))
    common["returned_dimensions"] = len(vector)
    if len(vector) != config.dimensions:
        return _verdict(
            "failed",
            f"The model returns {len(vector)} numbers per text; set search.embeddings.dimensions to {len(vector)}.",
            **_with_breaker(common, url, "failed"),
        )
    if ms > config.timeout_ms and not config.builtin:
        return _verdict(
            "slow",
            f"Answered in {ms} ms; a search waits {config.timeout_ms} ms (search.embeddings.timeout_ms) and then uses words only.",
            **_with_breaker(common, url, "slow"),
        )
    return _verdict("ok", "The embedding model answers.", **_with_breaker(common, url, "ok"))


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
    scores, ms = _timed(
        lambda: models.rerank(patient, QUERY, DOCUMENTS, time.monotonic() + PROBE_TIMEOUT_S, probe=True)
    )
    common = {"model": config.model, "ms": ms}
    if isinstance(scores, models.SearchModelError):
        return _failure(str(scores), _with_breaker(common, config.url, "failed"))
    if scores[0] <= scores[1]:
        return _verdict(
            "failed",
            "The re-ranker scored an unrelated text above a matching one; check search.reranker.model and prompt_template.",
            **_with_breaker(common, config.url, "failed"),
        )
    if ms > config.timeout_ms:
        return _verdict(
            "slow",
            f"Answered in {ms} ms; a search waits {config.timeout_ms} ms (search.reranker.timeout_ms) and then skips re-ranking.",
            **_with_breaker(common, config.url, "slow"),
        )
    return _verdict(
        "ok",
        "The re-ranking model answers and orders a matching text first.",
        **_with_breaker(common, config.url, "ok"),
    )


def index_progress(pending: int) -> dict[str, Any]:
    return {"pending_artifacts": min(pending, PENDING_CAP), "more": pending > PENDING_CAP}


def check_index() -> dict[str, Any] | None:
    from src.artifacts import links
    from src.repositories import use_pg

    if not use_pg():
        return None
    config = links.semantic_indexing()
    if config is None:
        return None
    try:
        pending = links.pending_index_ids(config, PENDING_CAP + 1)
    except sa.exc.SQLAlchemyError:
        log.exception("artifacts: counting the artifacts waiting for the search index failed")
        return None
    return index_progress(len(pending))


def check() -> dict[str, Any]:
    embeddings = check_embeddings()
    reranker = check_reranker()
    ready = embeddings["state"] == "ok" and reranker["state"] in ("ok", "off")
    index = check_index()
    return {"ready": ready, "embeddings": embeddings, "reranker": reranker, **({"index": index} if index else {})}
