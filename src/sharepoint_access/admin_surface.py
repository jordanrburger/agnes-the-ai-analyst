from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from src.sharepoint_access.scope import ReadScope, merge_params

_RUN_DETAIL_FIELDS = ("review_items", "claims_rejected", "deferred", "source_urls_rejected")


def _engine():
    from src.db_pg import get_engine

    return get_engine()


def visible_subject_ids(scope: ReadScope, subject_ids: list[str]) -> set[str]:
    if not subject_ids:
        return set()
    claims = scope.readable_claims("c")
    query = sa.text(
        f"SELECT c.fact_id, c.edge_id FROM {claims.text} WHERE c.fact_id = ANY(:as_ids) OR c.edge_id = ANY(:as_ids)"
    )
    with _engine().connect() as conn:
        rows = conn.execute(query, {**merge_params(claims), "as_ids": list(subject_ids)}).all()
    return {str(value) for row in rows for value in row if value}


def subject_visible(scope: ReadScope, subject_id: str) -> bool:
    if scope.admin_surface_open:
        return True
    return subject_id in visible_subject_ids(scope, [subject_id])


def shown_natural_keys(scope: ReadScope, corrections: list[dict[str, Any]]) -> list[Any]:
    if scope.admin_surface_open:
        return [c.get("natural_keys") for c in corrections]
    if not scope.reads_all_collections or not corrections:
        return [None for _ in corrections]
    with _engine().connect() as conn:
        return scope.readable_natural_keys(conn, corrections)


def filter_corrections(scope: ReadScope, corrections: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if scope.admin_surface_open:
        return corrections
    visible = visible_subject_ids(scope, [c["subject_id"] for c in corrections])
    kept = [c for c in corrections if c["subject_id"] in visible]
    return [{**c, "natural_keys": keys} for c, keys in zip(kept, shown_natural_keys(scope, kept), strict=True)]


def redact_ingest_runs(scope: ReadScope, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if scope.admin_surface_open or not runs:
        return runs
    from src.repositories import corpus_files_repo

    repo = corpus_files_repo()
    total_by_corpus = repo.count_by_corpus()
    readable_by_corpus = repo.count_by_corpus(scope)
    partly_hidden = {cid for cid, total in total_by_corpus.items() if readable_by_corpus.get(cid, 0) != total}
    out: list[dict[str, Any]] = []
    for run in runs:
        corpus_ids = [str(cid) for cid in run.get("corpus_ids") or []]
        hidden = not corpus_ids or any(cid in partly_hidden or not scope.can_read_corpus(cid) for cid in corpus_ids)
        out.append({**run, **{field: [] for field in _RUN_DETAIL_FIELDS}} if hidden else run)
    return out
