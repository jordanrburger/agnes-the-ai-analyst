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
THROUGHPUT_CHUNKS = 8
THROUGHPUT_CHUNK_CHARS = 3200


def _verdict(state: str, detail: str, **extra: Any) -> dict[str, Any]:
    return {"state": state, "detail": detail, **extra}


def _hint(error: str, provider: str = "") -> str | None:
    if "not allowlisted" in error:
        return (
            "Ask whoever runs this instance to put the model server's host:port on AGNES_LLM_BASE_URL_HOST_ALLOWLIST "
            "(fleet instances: llm_base_url_host_allowlist)."
        )
    if "answered 401" in error or "answered 403" in error:
        if provider:
            return (
                f"The model server wants a valid API key (none is sent when none is stored for AI provider {provider}): "
                f"store or replace it with agnes admin ai-key set --provider {provider}."
            )
        return (
            "The model server wants a valid API key (none is sent when none is stored): store or replace it with "
            "agnes admin search-key set --value-stdin."
        )
    if "answered 404" in error:
        if provider:
            return (
                f"The route or the model was not found: check the base_url of AI provider {provider}, and that the "
                "server serves the configured model name."
            )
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


def _failure(error: str, common: dict[str, Any], provider: str = "") -> dict[str, Any]:
    hint = _hint(error, provider)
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


def _half_set_detail(part: str, effect: str) -> str:
    return (
        f"Set both search.{part}.model and an address (search.{part}.url, or search.{part}.provider naming an "
        f"openai_compat provider with a base_url in ai.providers); without them, {effect}."
    )


def check_embeddings() -> dict[str, Any]:
    if models.half_set("embeddings"):
        return _verdict("failed", _half_set_detail("embeddings", "search uses words only"))
    config = models.embeddings_config()
    if config is None:
        return _verdict(
            "off",
            "No embedding model: set search.embeddings.url (or .provider) and .model, or use an image with the built-in model.",
        )
    vector, ms = _timed(lambda: models.probe_embedding(config, QUERY, timeout_s=PROBE_TIMEOUT_S))
    common = {"source": models.BUILTIN if config.builtin else "endpoint", "model": config.model, "ms": ms}
    url = "" if config.builtin else config.url
    if isinstance(vector, models.SearchModelError):
        return _failure(str(vector), _with_breaker(common, url, "failed"), config.provider)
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
        return _verdict("failed", _half_set_detail("reranker", "results are not re-ranked"))
    config = models.reranker_config()
    if config is None:
        return _verdict("off", "No re-ranking model; results are ranked by meaning and words only.")
    patient = dataclasses.replace(config, timeout_ms=round(PROBE_TIMEOUT_S * 1000))
    if config.builtin:
        _timed(lambda: models.rerank(patient, QUERY, DOCUMENTS[:1], time.monotonic() + PROBE_TIMEOUT_S, probe=True))
    scores, ms = _timed(
        lambda: models.rerank(patient, QUERY, DOCUMENTS, time.monotonic() + PROBE_TIMEOUT_S, probe=True)
    )
    common = {"model": config.model, "ms": ms, "source": "builtin" if config.builtin else "endpoint"}
    if isinstance(scores, models.SearchModelError):
        return _failure(str(scores), _with_breaker(common, config.url, "failed"), config.provider)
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


def _throughput() -> float | None:
    from src.ingest.embeddings import embed_configured_texts

    base = "Quarterly revenue grew in all regions while support costs fell. "
    texts = [f"{i} {base * 60}"[:THROUGHPUT_CHUNK_CHARS] for i in range(THROUGHPUT_CHUNKS)]
    started = time.monotonic()
    vectors = embed_configured_texts(texts)
    elapsed = time.monotonic() - started
    if vectors is None or len(vectors) != len(texts):
        return None
    return len(texts) / elapsed if elapsed > 0 else None


def artifact_progress(pending: int) -> dict[str, Any]:
    return {"artifacts_to_index": min(pending, PENDING_CAP), "artifacts_more": pending > PENDING_CAP}


def _artifact_backlog() -> dict[str, Any]:
    from src.artifacts import links

    config = links.semantic_indexing()
    if config is None:
        return {}
    try:
        return artifact_progress(len(links.pending_index_ids(config, PENDING_CAP + 1)))
    except sa.exc.SQLAlchemyError:
        log.exception("artifacts: counting the artifacts waiting for the search index failed")
        return {}


def check_index(*, throughput: bool) -> dict[str, Any]:
    from src.repositories import ops_export_repo, use_pg

    out = _verdict("off", "The collection index needs a Postgres-backed instance.")
    if use_pg():
        stats = ops_export_repo().search_index_stats()
        total, current = stats["chunks_total_estimate"], stats["chunks_embedded_estimate"]
        out = _verdict(
            "ok",
            "Collection chunks without a vector of the active model are embedded again in the background.",
            chunks_total=total,
            chunks_current_model=current,
            chunks_to_embed=max(total - current, 0),
            **_artifact_backlog(),
        )
    if not throughput:
        return out
    rate = _throughput()
    if rate is None:
        return {**out, "state": "failed", "detail": "Embedding a sample of full-size chunks failed."}
    out["chunks_per_second"] = round(rate, 2)
    if "chunks_to_embed" in out:
        out["estimated_hours"] = round(out["chunks_to_embed"] / rate / 3600, 1)
    return out


def check(*, throughput: bool = False) -> dict[str, Any]:
    embeddings = check_embeddings()
    reranker = check_reranker()
    ready = embeddings["state"] == "ok" and reranker["state"] in ("ok", "off")
    return {
        "ready": ready,
        "embeddings": embeddings,
        "reranker": reranker,
        "index": check_index(throughput=throughput),
    }
