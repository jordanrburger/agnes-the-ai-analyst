from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Collection, Iterator
from concurrent.futures import Future
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import dataclass, field
from time import perf_counter, thread_time
from typing import Any

import sqlalchemy as sa

from app.api.v2_cache import TTLCache
from src.artifacts import search_mirror
from src.artifacts.search_models import (
    EmbeddingsConfig,
    RerankerConfig,
    SearchModelError,
    SearchModelSkipped,
    deadline_ms,
    embeddings_config,
    rerank,
    reranker_config,
    start_query_embedding,
)
from src.artifacts.search_sections import HEADING_SEPARATOR, section_body
from src.artifacts.snippet_text import plain_markdown
from src.db_pg import bounded_statements, exceeded_statement_bound

log = logging.getLogger(__name__)

RRF_K = 60
VECTOR_WEIGHT = 1.0
LEXICAL_WEIGHT = 0.3
BRAIN_ARTIFACT_BONUS = 0.005
CANDIDATES = 100
ANN_SECTIONS = 400
ANN_ENOUGH = 30
MAX_RESULTS = 200
SNIPPET_CHARS = 240
HYDRATION_RESERVE_MS = 150
SNIPPET_FLOOR_MS = 50
FALLBACK_FLOOR_MS = 500
RESCUE_RESERVE_MS = 200
MIN_REPORTED_VECTORS = 100
SECTION_WINDOWS = 8
SECTION_RERANK_RESULTS = 5
CACHED_SCORES = 4000
CACHED_SCORE_SECONDS = 600
CACHED_RANKINGS = 8
CACHED_RANKING_SECONDS = 120
INDEX_CHECK_INTERVAL_SECONDS = 60.0

SEMANTIC = "semantic"
DEGRADED = "degraded"


def applies(q: str | None, sort: str | None) -> bool:
    from app.switches import switch_value

    return bool(q and q.strip()) and sort == "relevance" and bool(switch_value("better_search"))


def fuse(vector_ids: list[str], lexical_ids: list[str], boosted: Collection[str] = ()) -> list[str]:
    scores: dict[str, float] = {}
    for rank, artifact_id in enumerate(vector_ids, start=1):
        scores[artifact_id] = scores.get(artifact_id, 0.0) + VECTOR_WEIGHT / (RRF_K + rank)
    for rank, artifact_id in enumerate(lexical_ids, start=1):
        scores[artifact_id] = scores.get(artifact_id, 0.0) + LEXICAL_WEIGHT / (RRF_K + rank)
    for artifact_id in boosted:
        if artifact_id in scores:
            scores[artifact_id] += BRAIN_ARTIFACT_BONUS
    return sorted(scores, key=lambda artifact_id: (-scores[artifact_id], artifact_id))[:MAX_RESULTS]


@dataclass
class SearchOutcome:
    rows: list[dict[str, Any]]
    total: int
    mode: str
    reranked: bool = False
    partial: bool = False
    refresh_index: bool = False
    stages: dict[str, float] = field(default_factory=dict)
    stats: dict[str, float] = field(default_factory=dict)
    word_search: Future[list[dict[str, Any]]] | None = None


@dataclass
class _Ranking:
    fused: list[str]
    by_id: dict[str, Any]
    reranked: bool


_WORD_THREADS = threading.BoundedSemaphore(2)
_SCORES = TTLCache(maxsize=CACHED_SCORES, ttl_seconds=CACHED_SCORE_SECONDS)
_RANKINGS = TTLCache(maxsize=CACHED_RANKINGS, ttl_seconds=CACHED_RANKING_SECONDS)


def _start_word_search(search: Callable[[], list[dict[str, Any]]]) -> Future[list[dict[str, Any]]]:
    future: Future[list[dict[str, Any]]] = Future()
    own_thread = _WORD_THREADS.acquire(blocking=False)

    def run() -> None:
        try:
            future.set_result(search())
        except Exception as exc:
            future.set_exception(exc)
        finally:
            if own_thread:
                _WORD_THREADS.release()

    if own_thread:
        try:
            threading.Thread(target=copy_context().run, args=(run,), name="artifact-words", daemon=True).start()
        except RuntimeError:
            log.warning("artifacts: no thread for the word search, running it in line", exc_info=True)
            run()
    else:
        run()
    return future


def _found_words(search: Future[list[dict[str, Any]]] | None, budget_ms: int) -> list[str] | None:
    if search is None:
        return None
    try:
        return [row["id"] for row in search.result(timeout=budget_ms / 1000)]
    except Exception:
        return None


@contextmanager
def _timed(outcome: SearchOutcome, name: str) -> Iterator[None]:
    wall = perf_counter()
    cpu = thread_time()
    try:
        yield
    finally:
        outcome.stages[name] = (perf_counter() - wall) * 1000
        outcome.stages[f"{name}_cpu"] = (thread_time() - cpu) * 1000


def rounded_count(count: int) -> int:
    step = 10 ** max(0, len(str(count)) - 2)
    return count // step * step


def server_timing(stages: dict[str, float]) -> str:
    return ", ".join(f"{name};dur={value:.1f}" for name, value in stages.items())


def _pages_enabled() -> bool:
    from app.artifacts.knowledge import enabled

    return enabled()


_INDEX_CHECK = threading.Lock()
_next_index_check = 0.0


def _index_check_due() -> bool:
    global _next_index_check
    now = time.monotonic()
    with _INDEX_CHECK:
        if now < _next_index_check:
            return False
        _next_index_check = now + INDEX_CHECK_INTERVAL_SECONDS
        return True


def _retry_index_check() -> None:
    global _next_index_check
    with _INDEX_CHECK:
        _next_index_check = 0.0


MIRROR_CHECK_INTERVAL_SECONDS = 600.0
_next_mirror_check = 0.0


def _mirror_check_due() -> bool:
    global _next_mirror_check
    now = time.monotonic()
    with _INDEX_CHECK:
        if now < _next_mirror_check:
            return False
        _next_mirror_check = now + MIRROR_CHECK_INTERVAL_SECONDS
        return True


def refresh_stale_index(repo: Any) -> None:
    from src.artifacts.links import enqueue_index
    from src.repositories import artifact_search_sections_repo

    try:
        config = embeddings_config()
        stale = repo.has_stale_index()
        if not stale and config is not None:
            sections = artifact_search_sections_repo()
            stale = bool(sections.stale_ids(config.fingerprint, 1, pages=_pages_enabled())) or sections.vector_pending()
        mirror_after = None
        if not stale and _mirror_check_due():
            mirror_after = artifact_search_sections_repo().search_index_drift_window()
            stale = mirror_after is not None
        if stale:
            enqueue_index(strict=True, mirror_after=mirror_after)
    except Exception:
        log.exception("artifacts: the stale index check failed")
        _retry_index_check()


class _Cut(Exception):
    pass


def _remaining_ms(deadline: float) -> int:
    return int((deadline - time.monotonic()) * 1000)


def _budget_ms(deadline: float) -> int:
    remaining = _remaining_ms(deadline)
    if remaining <= 0:
        raise _Cut("search deadline exhausted")
    return remaining


def clear_caches() -> None:
    _SCORES.clear()
    _RANKINGS.clear()


def _cache_key(*parts: Any) -> str:
    return hashlib.sha256(repr(parts).encode("utf-8", "backslashreplace")).hexdigest()


def _cached_scores(reranker: RerankerConfig, query: str, documents: list[str], deadline: float) -> list[float]:
    keys = [_cache_key(reranker, query, document) for document in documents]
    scores = [_SCORES.get(key) for key in keys]
    missing = [i for i, score in enumerate(scores) if score is None]
    found = rerank(reranker, query, [documents[i] for i in missing], deadline)
    for i, score in zip(missing, found, strict=True):
        scores[i] = score
        _SCORES.set(keys[i], score)
    return scores


def _current_sections(by_id: dict[str, Any], rows: dict[str, Any], fingerprint: str) -> dict[str, Any]:
    from src.repositories import artifact_pages_repo, artifact_search_sections_repo

    found = {artifact_id: by_id.get(artifact_id) or {} for artifact_id in rows}
    cached = [(artifact_id, s) for artifact_id, c in found.items() for s in c.get("sections") or []]
    pages = artifact_pages_repo().get_many([s["page_id"] for _, s in cached if s.get("page_id")])
    indexed = artifact_search_sections_repo().texts(
        [(artifact_id, s["page_id"], s["ordinal"]) for artifact_id, s in cached], fingerprint
    )

    def current(artifact_id: str, section: dict[str, Any]) -> bool:
        if (artifact_id, section["page_id"], section["ordinal"], section["text"]) not in indexed:
            return False
        if not section.get("page_id"):
            return found[artifact_id].get("version_number") == rows[artifact_id].get("head_version")
        page = pages.get(section["page_id"]) or {}
        return (
            page.get("artifact_id") == artifact_id
            and page.get("trashed_at") is None
            and page.get("head_version") == section.get("page_version")
        )

    return {
        artifact_id: {**c, "sections": [s for s in c.get("sections") or [] if current(artifact_id, s)]}
        for artifact_id, c in found.items()
    }


def _rerank_document(title: str, sections: list[dict[str, Any]], fallback: str, cap: int) -> str:
    passages = [s["text"][:cap] for s in sections[:2] if s.get("text")] or [fallback[:cap]]
    if len(passages) > 1 and len(passages[0]) + len(passages[1]) > cap:
        passages = passages[:1]
    return "\n".join([title, *passages])


def _reranked(
    query: str,
    fused: list[str],
    by_id: dict[str, Any],
    lexical: dict[str, Any],
    deadline: float,
    outcome: SearchOutcome,
) -> list[str] | None:
    reranker = reranker_config()
    if reranker is None or not fused:
        return None
    if _remaining_ms(deadline) <= HYDRATION_RESERVE_MS:
        log.info("artifacts: re-ranking skipped: the search deadline left no time for it")
        outcome.partial = True
        return None
    head = fused[: reranker.top_n]
    documents = []
    for artifact_id in head:
        found = by_id.get(artifact_id) or {}
        row = lexical.get(artifact_id) or {}
        title = found.get("title") or row.get("title") or ""
        documents.append(
            _rerank_document(title, found.get("sections") or [], row.get("head_summary") or "", reranker.passage_chars)
        )
    try:
        scores = _cached_scores(reranker, query, documents, deadline - HYDRATION_RESERVE_MS / 1000)
    except SearchModelSkipped as exc:
        log.info("artifacts: re-ranking skipped: %s", exc)
        outcome.partial = True
        return None
    except SearchModelError as exc:
        log.info("artifacts: re-ranking skipped: %s", exc)
        return None
    outcome.stats["reread"] = len(head)
    order = sorted(range(len(head)), key=lambda i: -scores[i])
    return [head[i] for i in order] + fused[len(head) :]


def _snippets(repo: Any, ids: list[str], query: str, deadline: float, outcome: SearchOutcome) -> dict[str, str]:
    if not ids:
        return {}
    remaining = _remaining_ms(deadline)
    if remaining < SNIPPET_FLOOR_MS:
        log.info("artifacts: search snippets skipped: %d ms of the search deadline left", max(remaining, 0))
        outcome.partial = True
        return {}
    try:
        with bounded_statements(remaining):
            return repo.search_snippets(ids, query)
    except sa.exc.DBAPIError as exc:
        if exceeded_statement_bound(exc):
            log.info("artifacts: search snippets cut: the search deadline cancelled the query")
        else:
            log.exception("artifacts: search snippets failed")
    except sa.exc.TimeoutError:
        log.info("artifacts: search snippets cut: no pooled connection within the search deadline")
    except Exception:
        log.exception("artifacts: search snippets failed")
    outcome.partial = True
    return {}


def _section_reranked(
    query: str, head: list[str], by_id: dict[str, Any], deadline: float, outcome: SearchOutcome
) -> dict[str, dict[str, Any]]:
    reranker = reranker_config()
    if reranker is None:
        return {}
    owners: list[str] = []
    windows: list[dict[str, Any]] = []
    for artifact_id in head:
        found = [s for s in (by_id.get(artifact_id) or {}).get("sections") or [] if s.get("text")]
        for window in found[:SECTION_WINDOWS][: max(0, reranker.top_n - len(windows))]:
            owners.append(artifact_id)
            windows.append(window)
    if len(windows) <= len(set(owners)):
        return {}
    if _remaining_ms(deadline) <= HYDRATION_RESERVE_MS:
        log.info("artifacts: section re-ranking skipped: the search deadline left no time for it")
        outcome.partial = True
        return {}
    documents = [window["text"][: reranker.passage_chars] for window in windows]
    try:
        scores = _cached_scores(reranker, query, documents, deadline - HYDRATION_RESERVE_MS / 1000)
    except SearchModelSkipped as exc:
        log.info("artifacts: section re-ranking skipped: %s", exc)
        outcome.partial = True
        return {}
    except SearchModelError as exc:
        log.info("artifacts: section re-ranking skipped: %s", exc)
        return {}
    best: dict[str, tuple[float, dict[str, Any]]] = {}
    for artifact_id, window, score in zip(owners, windows, scores, strict=True):
        if artifact_id not in best or score > best[artifact_id][0]:
            best[artifact_id] = (score, window)
    return {artifact_id: window for artifact_id, (_, window) in best.items()}


def _best_section(
    candidate: dict[str, Any], row: dict[str, Any], chosen: dict[str, Any] | None = None
) -> dict[str, Any] | None:
    sections_found = candidate.get("sections") or []
    if not sections_found:
        return None
    best = chosen or sections_found[0]
    page_id = best.get("page_id") or None
    page_title = (best.get("page_title") or "").strip() if page_id else ""
    title = HEADING_SEPARATOR.join(part for part in ((row.get("title") or "").strip(), page_title) if part)
    body = section_body(best["text"], best["heading"], title)
    return {
        "heading": best["heading"],
        "snippet": plain_markdown(body)[:SNIPPET_CHARS],
        "page_id": page_id,
        "page_title": page_title or None,
    }


def _addressed(artifacts: Any, actor: Any, hits: list[Any], deadline: float, outcome: SearchOutcome) -> set[str]:
    from src.artifacts.result_address import Projection, attach, unverified

    if not hits:
        return set()
    remaining = _remaining_ms(deadline)
    if remaining < SNIPPET_FLOOR_MS:
        log.info("artifacts: section addresses skipped: %d ms of the search deadline left", max(remaining, 0))
        outcome.partial = True
        return unverified(hits)
    projection = Projection()
    try:
        with bounded_statements(remaining):
            attach(artifacts, actor, hits, projection)
        if projection.partial:
            outcome.partial = True
        return projection.dropped
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            log.exception("artifacts: section addresses failed")
        else:
            log.info("artifacts: section addresses cut: the search deadline cancelled the query")
            outcome.partial = True
    except sa.exc.TimeoutError:
        log.info("artifacts: section addresses cut: no pooled connection within the search deadline")
        outcome.partial = True
    except Exception:
        log.exception("artifacts: section addresses failed")
    return projection.dropped | unverified(hits)


def _rank(
    repo: Any,
    uid: str,
    *,
    query: str,
    config: EmbeddingsConfig,
    list_kwargs: dict[str, Any],
    deadline: float,
    outcome: SearchOutcome,
) -> _Ranking:
    from src.repositories import artifact_search_sections_repo
    from src.repositories.artifact_search_sections_pg import vector_literal

    sections = artifact_search_sections_repo()
    filters = {k: v for k, v in list_kwargs.items() if k != "opens_for_all"}
    filters["include_trashed"] = False

    with bounded_statements(_budget_ms(deadline)):
        with _timed(outcome, "setup"):
            in_database = sections.vector_enabled()
            if in_database:
                from src.artifacts import section_vectors

                section_vectors.reset()
            pending = start_query_embedding(config, query, deadline)

        def words() -> list[dict[str, Any]]:
            with _timed(outcome, "lexical"):
                return repo.lexical_candidates(uid, q=query, limit=CANDIDATES, **filters)

        try:
            outcome.word_search = _start_word_search(words)
            with _timed(outcome, "embed_wait"):
                vector = pending.result()
            outcome.stages["embed_call"] = pending.elapsed_ms or 0.0
        finally:
            pending.cancel()
        _budget_ms(deadline)
        memory: Callable[[int, bool], dict[str, Any]] | None = None
        if not in_database:
            from src.artifacts import section_vectors

            try:
                with _timed(outcome, "snapshot"):
                    snapshot = section_vectors.current(sections, config.fingerprint, config.dimensions)
            except section_vectors.Timeout as exc:
                raise _Cut(str(exc)) from exc
            except section_vectors.Unavailable as exc:
                raise SearchModelError(str(exc)) from exc
            _budget_ms(deadline)
            lexical = {row["id"]: row for row in outcome.word_search.result()}
            with _timed(outcome, "score"):
                scorer = snapshot.scorer(vector)
                sections_for = scorer.sections_for(
                    list(lexical), home_only=not _pages_enabled(), per_artifact=SECTION_WINDOWS
                )
            if scorer.usable and len(snapshot.ids) >= MIN_REPORTED_VECTORS:
                outcome.stats["vectors_compared"] = rounded_count(len(snapshot.ids))
                outcome.stats["compare_ms"] = round(outcome.stages["score"], 1)

            def counted_sections(pool: int, full: bool) -> dict[str, Any]:
                if full:
                    outcome.stages["full_sections"] = 1.0
                return sections_for(pool, full)

            memory = counted_sections
            _budget_ms(deadline)

        with _timed(outcome, "candidates"):
            candidates = repo.semantic_candidates(
                uid,
                query_vector=vector_literal(vector),
                fingerprint=config.fingerprint,
                limit=CANDIDATES,
                include_ids=[] if memory is None else list(lexical),
                dimensions=config.dimensions,
                ann_sections=ANN_SECTIONS,
                ann_enough=ANN_ENOUGH,
                include_pages=_pages_enabled(),
                memory=memory,
                memory_deadline=deadline,
                windows=SECTION_WINDOWS,
                index_model=(
                    search_mirror.serving_model(config.fingerprint, config.dimensions) if in_database else None
                ),
                **filters,
            )
        lexical = {row["id"]: row for row in outcome.word_search.result()}
        by_id = {c["id"]: c for c in candidates}
        vector_ids = [c["id"] for c in candidates[:CANDIDATES]]
        fused = fuse(vector_ids, list(lexical), repo.brain_added_ids({*vector_ids, *lexical}))
        with _timed(outcome, "rerank"):
            reordered = _reranked(query, fused, by_id, lexical, deadline, outcome)
        if reordered is not None:
            fused = reordered
        outcome.stats["dimensions"] = config.dimensions
        outcome.stats["candidates"] = len(fused)
    return _Ranking(
        fused=fused,
        by_id={artifact_id: by_id[artifact_id] for artifact_id in fused if artifact_id in by_id},
        reranked=reordered is not None,
    )


def _semantic(
    artifacts: Any,
    actor: Any,
    *,
    q: str,
    limit: int,
    offset: int,
    list_kwargs: dict[str, Any],
    deadline: float,
    outcome: SearchOutcome,
) -> None:
    from app.artifacts.access import human_id
    from src.artifacts.result_address import Hit

    repo = artifacts.repo
    uid = human_id(actor)
    config = embeddings_config()
    if config is None:
        raise SearchModelError("embeddings are not configured")
    if list_kwargs.get("status") == "trashed":
        raise SearchModelError("semantic search covers live artifacts only")
    query = q.strip()
    key = _cache_key(
        uid,
        query,
        config,
        reranker_config(),
        _pages_enabled(),
        sorted((k, sorted(v) if isinstance(v, (set, frozenset, list, tuple)) else v) for k, v in list_kwargs.items()),
    )
    ranking = _RANKINGS.get(key) if offset else None
    cached = ranking is not None
    keep = False
    if ranking is None:
        _RANKINGS.invalidate(key)
        ranking = _rank(
            repo, uid, query=query, config=config, list_kwargs=list_kwargs, deadline=deadline, outcome=outcome
        )
        keep = not outcome.partial and len(ranking.fused) > limit and (ranking.reranked or reranker_config() is None)
    else:
        outcome.stats.update(dimensions=config.dimensions, candidates=len(ranking.fused))
    by_id = ranking.by_id
    page_ids = ranking.fused[offset : offset + limit]
    outcome.mode = SEMANTIC
    outcome.reranked = ranking.reranked
    outcome.total = len(ranking.fused)
    if not page_ids:
        return
    with bounded_statements(_budget_ms(deadline)):
        with _timed(outcome, "hydrate"):
            rows, _ = repo.list_view(
                uid,
                sort="updated",
                limit=len(page_ids),
                offset=0,
                artifact_ids=page_ids,
                **{**list_kwargs, "include_trashed": False},
            )
        found_rows = {row["id"]: row for row in rows}
        readable = [artifact_id for artifact_id in page_ids if artifact_id in found_rows]
        if keep:
            _RANKINGS.set(key, ranking)
        if cached:
            by_id = _current_sections(by_id, found_rows, config.fingerprint)
        with _timed(outcome, "section_rerank"):
            chosen = _section_reranked(query, readable[:SECTION_RERANK_RESULTS], by_id, deadline, outcome)
    best_sections: dict[str, dict[str, Any]] = {}
    hits: list[Hit] = []
    for artifact_id, row in found_rows.items():
        candidate = by_id.get(artifact_id) or {}
        window = chosen.get(artifact_id) or (candidate.get("sections") or [None])[0]
        best = _best_section(candidate, row, window)
        if best is not None and window is not None:
            revision = window.get("page_version") or (0 if window.get("page_id") else candidate.get("version_number"))
            best_sections[artifact_id] = best
            hits.append(Hit(artifact_id, window, best, int(revision or 0), row.get("head_version")))
    with _timed(outcome, "address"):
        for artifact_id in _addressed(artifacts, actor, hits, deadline, outcome):
            best_sections.pop(artifact_id, None)
    without_section = [artifact_id for artifact_id in found_rows if artifact_id not in best_sections]
    with _timed(outcome, "snippets"):
        snippets = _snippets(repo, without_section, query, deadline, outcome)
    for artifact_id in readable:
        row = found_rows[artifact_id]
        best = best_sections.get(artifact_id)
        if best is not None:
            row["best_section"] = best
            row["search_snippet"] = best["snippet"] or None
        else:
            row["search_snippet"] = snippets.get(artifact_id)
        outcome.rows.append(row)


def _rescue_may_help(search: Future[list[dict[str, Any]]] | None, offset: int) -> bool:
    if search is None:
        return False
    return not search.done() or offset < len(_found_words(search, 0) or [])


def _word_matches(
    repo: Any,
    uid: str,
    *,
    q: str,
    limit: int,
    offset: int,
    list_kwargs: dict[str, Any],
    until: float,
    outcome: SearchOutcome,
) -> tuple[list[dict[str, Any]], int]:
    words = _found_words(outcome.word_search, max(_remaining_ms(until), 0)) or []
    page_ids = words[offset : offset + limit]
    if not page_ids:
        return [], len(words)
    try:
        with bounded_statements(max(_remaining_ms(until), 1)):
            rows, _ = repo.list_view(
                uid,
                sort="updated",
                limit=len(page_ids),
                offset=0,
                artifact_ids=page_ids,
                **{**list_kwargs, "include_trashed": False},
            )
    except sa.exc.TimeoutError:
        log.info("artifacts: word matches cut: no pooled connection within the search deadline")
        return [], 0
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            raise
        log.info("artifacts: word matches cut: the search deadline cancelled the query")
        return [], 0
    found = {row["id"]: row for row in rows}
    snippets = _snippets(repo, page_ids, q.strip(), until, outcome)
    ordered = [found[artifact_id] for artifact_id in page_ids if artifact_id in found]
    for row in ordered:
        row["search_snippet"] = snippets.get(row["id"])
    return ordered, len(words)


def search(
    artifacts: Any, actor: Any, *, q: str, limit: int, offset: int, list_kwargs: dict[str, Any]
) -> SearchOutcome:
    from app.artifacts.access import human_id

    repo = artifacts.repo
    uid = human_id(actor)
    deadline = time.monotonic() + deadline_ms() / 1000
    outcome = SearchOutcome(rows=[], total=0, mode=DEGRADED, refresh_index=_index_check_due())
    try:
        with _timed(outcome, "search"):
            _semantic(
                artifacts,
                actor,
                q=q,
                limit=limit,
                offset=offset,
                list_kwargs=list_kwargs,
                deadline=deadline,
                outcome=outcome,
            )
        return outcome
    except (SearchModelSkipped, _Cut, sa.exc.TimeoutError) as exc:
        log.info("artifacts: semantic search degraded: %s", exc)
        outcome.partial = True
    except SearchModelError as exc:
        log.info("artifacts: semantic search degraded: %s", exc)
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            log.exception("artifacts: semantic search failed")
        else:
            log.info("artifacts: semantic search degraded: the search deadline cancelled a query")
            outcome.partial = True
    except Exception:
        log.exception("artifacts: semantic search failed")
    try:
        grace = max(_remaining_ms(deadline), FALLBACK_FLOOR_MS)
        until = time.monotonic() + grace / 1000
        reserve = RESCUE_RESERVE_MS if _rescue_may_help(outcome.word_search, offset) else 0
        with _timed(outcome, "fallback"), bounded_statements(grace - reserve):
            rows, total = repo.list_view(uid, q=q, sort="relevance", limit=limit, offset=offset, **list_kwargs)
    except sa.exc.TimeoutError:
        log.info("artifacts: search fallback cut: no pooled connection within the search deadline")
        rows, total = _word_matches(
            repo,
            uid,
            q=q,
            limit=limit,
            offset=offset,
            list_kwargs=list_kwargs,
            until=until,
            outcome=outcome,
        )
        outcome.partial = True
    except sa.exc.DBAPIError as exc:
        if not exceeded_statement_bound(exc):
            raise
        log.info("artifacts: search fallback cut: the search deadline cancelled the query")
        rows, total = _word_matches(
            repo,
            uid,
            q=q,
            limit=limit,
            offset=offset,
            list_kwargs=list_kwargs,
            until=until,
            outcome=outcome,
        )
        outcome.partial = True
    return SearchOutcome(
        rows=rows,
        total=total,
        mode=DEGRADED,
        partial=outcome.partial,
        refresh_index=outcome.refresh_index,
        stages=outcome.stages,
    )
