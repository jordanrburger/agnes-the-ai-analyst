from __future__ import annotations

from typing import Any

import sqlalchemy as sa

from src.db_pg import exceeded_statement_bound
from src.repository_errors import RequiresPostgresBackend
from src.search.ontology_map import other_names
from src.search.words import words

SWITCH = "collections_mention_count"
MAX_MENTIONS = 16
MAX_MENTION_CHARS = 128
LISTED = 50
NOTE = (
    "Counts documents with a passage that contains one of the words or phrases in `counted`, not documents "
    "that are about them. Words match whole and exactly: another form (a plural, an inflected form) is "
    "counted only if it is listed. Rarely, a longer word cut at a passage edge counts as the part that is left, "
    "so check the cited passage when the number matters."
)


def _distinct(values: list[str]) -> list[str]:
    out: dict[str, str] = {}
    for value in values:
        out.setdefault(" ".join(value.lower().split()), value)
    return list(out.values())


def clean_mentions(raw: list[str] | None) -> list[str]:
    values = [value.strip() for value in raw or [] if value.strip()]
    if any(len(value) > MAX_MENTION_CHARS or not words(value) for value in values):
        raise ValueError(f"a counted word or phrase needs a letter or digit and at most {MAX_MENTION_CHARS} characters")
    values = _distinct(values)
    if len(values) > MAX_MENTIONS:
        raise ValueError(f"at most {MAX_MENTIONS} words or phrases can be counted")
    return values


def count_mentions(
    scope: Any,
    mentions: list[str],
    *,
    path_prefix: str | None = None,
    formats: list[str] | None = None,
) -> dict[str, Any]:
    from app.switches import switch_value
    from src.audience_classes import text_withheld_collection_ids, tiered_collection_ids
    from src.ingest.retrieval import reaches_collections, source_details_for_files
    from src.repositories import corpus_files_repo, corpus_mentions_repo

    if not switch_value(SWITCH):
        return {"status": "unavailable", "reason": "switched_off"}
    counted = _distinct([*mentions, *(name for name in other_names(mentions, scope) if words(name))])
    out: dict[str, Any] = {"status": "complete", "counted": counted, "note": NOTE}
    if not reaches_collections(scope):
        return {**out, "documents": 0, "unread_files": 0, "listed": []}
    hidden = text_withheld_collection_ids(scope.principal, tiered_collection_ids())
    try:
        documents, unread, listed = corpus_mentions_repo().find(
            scope, counted, limit=LISTED, hidden=sorted(hidden), path_prefix=path_prefix, formats=formats
        )
    except RequiresPostgresBackend:
        return {"status": "unavailable", "reason": "requires_postgres"}
    except sa.exc.OperationalError as exc:
        if not exceeded_statement_bound(exc):
            raise
        return {**out, "status": "incomplete", "reason": "time_limit"}
    ids = [row["file_id"] for row in listed]
    names = corpus_files_repo().filenames_for_ids(ids) if ids else {}
    sources = source_details_for_files(scope, ids)
    if unread:
        out.update(status="incomplete", reason="unread_files")
    return {
        **out,
        "documents": documents,
        "unread_files": unread,
        "listed": [
            {
                **row,
                "filename": names.get(row["file_id"]),
                "source_url": (sources.get(row["file_id"]) or {}).get("url"),
            }
            for row in listed
        ],
    }
