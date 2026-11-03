from __future__ import annotations

import logging
import time
from typing import Any

import sqlalchemy as sa

from src.artifacts.links import enqueue_index
from src.artifacts.search_models import (
    SearchModelError,
    deadline_ms,
    embed_with_deadline,
    embeddings_config,
    rerank,
    reranker_config,
)
from src.artifacts.search_sections import section_body
from src.db_pg import bounded_statements, exceeded_statement_bound

log = logging.getLogger(__name__)

RRF_K = 60
VECTOR_WEIGHT = 1.0
LEXICAL_WEIGHT = 0.3
CANDIDATES = 100
MAX_RESULTS = 200
RERANK_SECTION_CHARS = 2500
SNIPPET_CHARS = 240
HYDRATION_RESERVE_MS = 150

SEMANTIC = "semantic"
DEGRADED = "degraded"


def applies(q: str | None, sort: str | None) -> bool:
    from app.switches import switch_value

    return bool(q and q.strip()) and sort == "relevance" and bool(switch_value("better_search"))


def fuse(vector_ids: list[str], lexical_ids: list[str]) -> list[str]:
    scores: dict[str, float] = {}
    for rank, artifact_id in enumerate(vector_ids, start=1):
        scores[artifact_id] = scores.get(artifact_id, 0.0) + VECTOR_WEIGHT / (RRF_K + rank)
    for rank, artifact_id in enumerate(lexical_ids, start=1):
        scores[artifact_id] = scores.get(artifact_id, 0.0) + LEXICAL_WEIGHT / (RRF_K + rank)
    return sorted(scores, key=lambda artifact_id: (-scores[artifact_id], artifact_id))[:MAX_RESULTS]


def _remaining_ms(deadline: float) -> int:
    return int((deadline - time.monotonic()) * 1000)


def _budget_ms(deadline: float) -> int:
    remaining = _remaining_ms(deadline)
    if remaining <= 0:
        raise SearchModelError("search deadline exhausted")
    return remaining


def _rerank_document(title: str, sections: list[dict[str, Any]], fallback: str) -> str:
    passages = [s["text"][:RERANK_SECTION_CHARS] for s in sections[:2]] or [fallback[:RERANK_SECTION_CHARS]]
    return "\n".join([title, *passages])


def _reranked(
    query: str, fused: list[str], by_id: dict[str, Any], lexical: dict[str, Any], deadline: float
) -> list[str] | None:
    reranker = reranker_config()
    if reranker is None or not fused:
        return None
    head = fused[: reranker.top_n]
    documents = []
    for artifact_id in head:
        found = by_id.get(artifact_id) or {}
        row = lexical.get(artifact_id) or {}
        title = found.get("title") or row.get("title") or ""
        documents.append(_rerank_document(title, found.get("sections") or [], row.get("head_summary") or ""))
    try:
        scores = rerank(reranker, query, documents, deadline - HYDRATION_RESERVE_MS / 1000)
    except SearchModelError as exc:
        log.info("artifacts: re-ranking skipped: %s", exc)
        return None
    order = sorted(range(len(head)), key=lambda i: -scores[i])
    return [head[i] for i in order] + fused[len(head) :]


def _semantic(
    repo: Any, uid: str, *, q: str, limit: int, offset: int, list_kwargs: dict[str, Any]
) -> tuple[list[dict[str, Any]], int, bool]:
    from src.repositories import artifact_search_sections_repo
    from src.repositories.artifact_search_sections_pg import vector_literal

    deadline = time.monotonic() + deadline_ms() / 1000
    config = embeddings_config()
    if config is None:
        raise SearchModelError("embeddings are not configured")
    sections = artifact_search_sections_repo()
    with bounded_statements(_budget_ms(deadline)):
        if not sections.vector_enabled():
            raise SearchModelError("the section index has no vector support")
        stale = bool(sections.stale_ids(config.fingerprint, 1))
    if stale:
        enqueue_index()
    query = q.strip()
    [vector] = embed_with_deadline(config, [query], deadline)
    with bounded_statements(_budget_ms(deadline)):
        lexical_rows, _ = repo.list_view(uid, q=query, sort="relevance", limit=CANDIDATES, offset=0, **list_kwargs)
    lexical = {row["id"]: row for row in lexical_rows}
    filters = {k: v for k, v in list_kwargs.items() if k != "opens_for_all"}
    with bounded_statements(_budget_ms(deadline)):
        candidates = repo.semantic_candidates(
            uid,
            query_vector=vector_literal(vector),
            fingerprint=config.fingerprint,
            limit=CANDIDATES,
            include_ids=list(lexical),
            **filters,
        )
    _budget_ms(deadline)
    by_id = {c["id"]: c for c in candidates}
    fused = fuse([c["id"] for c in candidates[:CANDIDATES]], list(lexical))
    reordered = _reranked(query, fused, by_id, lexical, deadline)
    if reordered is not None:
        fused = reordered
    page_ids = fused[offset : offset + limit]
    if not page_ids:
        return [], len(fused), reordered is not None
    with bounded_statements(_budget_ms(deadline)):
        rows, _ = repo.list_view(
            uid, sort="updated", limit=len(page_ids), offset=0, artifact_ids=page_ids, **list_kwargs
        )
    _budget_ms(deadline)
    found_rows = {row["id"]: row for row in rows}
    snippets: dict[str, str] = {}
    remaining = _remaining_ms(deadline)
    if remaining > 0:
        try:
            with bounded_statements(remaining):
                snippets = repo.search_snippets(list(found_rows), query)
        except sa.exc.DBAPIError as exc:
            if not exceeded_statement_bound(exc):
                raise
    out: list[dict[str, Any]] = []
    for artifact_id in page_ids:
        row = found_rows.get(artifact_id)
        if row is None:
            continue
        row["search_snippet"] = snippets.get(artifact_id)
        candidate = by_id.get(artifact_id) or {}
        sections_found = candidate.get("sections") or []
        if sections_found and candidate.get("version_number") == row.get("head_version"):
            best = sections_found[0]
            body = section_body(best["text"], best["heading"], row.get("title") or "")
            row["best_section"] = {"heading": best["heading"], "snippet": " ".join(body.split())[:SNIPPET_CHARS]}
        out.append(row)
    return out, len(fused), reordered is not None


def search(
    repo: Any, uid: str, *, q: str, limit: int, offset: int, list_kwargs: dict[str, Any]
) -> tuple[list[dict[str, Any]], int, str, bool]:
    try:
        rows, total, reranked = _semantic(repo, uid, q=q, limit=limit, offset=offset, list_kwargs=list_kwargs)
        return rows, total, SEMANTIC, reranked
    except SearchModelError as exc:
        log.info("artifacts: semantic search degraded: %s", exc)
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            log.exception("artifacts: semantic search failed")
        else:
            log.info("artifacts: semantic search degraded: the search deadline cancelled a query")
    except Exception:
        log.exception("artifacts: semantic search failed")
    rows, total = repo.list_view(uid, q=q, sort="relevance", limit=limit, offset=offset, **list_kwargs)
    return rows, total, DEGRADED, False
