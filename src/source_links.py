from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from src import url_safety

if TYPE_CHECKING:
    from src.search.scope import RetrievalScope

MAX_SOURCE_URL_LEN = 2048
MAX_SOURCE_PERSON_LEN = 200


def safe_source_url(value: object) -> str | None:
    checked = url_safety.classify(
        value if isinstance(value, str) else None, url_safety.SOURCE_CITATION, max_length=MAX_SOURCE_URL_LEN
    )
    return checked.value if checked.ok else None


def safe_source_person(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    name = " ".join(value.split())
    if not name:
        return None
    return name[:MAX_SOURCE_PERSON_LEN]


def source_details_for_files(scope: RetrievalScope, file_ids: Iterable[str | None]) -> dict[str, dict[str, Any]]:
    """Per file: the source link, when the source last changed it, and who.

    Every value is ``None`` when unknown. A file without a source row (an
    upload) is simply absent, and so is every file on a backend without the
    PG-only source table, the same way :func:`source_urls_for_files` degrades.
    """
    ids = [file_id for file_id in dict.fromkeys(file_ids) if file_id]
    if not ids:
        return {}
    from src.repositories import RequiresPostgresBackend, corpus_file_sources_repo

    try:
        repo = corpus_file_sources_repo()
    except RequiresPostgresBackend:
        return {}
    details: dict[str, dict[str, Any]] = {}
    for file_id, row in repo.source_details_for_ids(scope, ids).items():
        modified_at = row.get("source_modified_at")
        if isinstance(modified_at, datetime) and modified_at.tzinfo is None:
            modified_at = modified_at.replace(tzinfo=UTC)
        details[file_id] = {
            "url": safe_source_url(row.get("source_url")),
            "modified_at": modified_at.isoformat() if isinstance(modified_at, datetime) else None,
            "modified_by": safe_source_person(row.get("source_modified_by")),
        }
    return details


def source_urls_for_files(scope: RetrievalScope, file_ids: Iterable[str | None]) -> dict[str, str]:
    ids = [file_id for file_id in dict.fromkeys(file_ids) if file_id]
    if not ids:
        return {}
    from src.repositories import RequiresPostgresBackend, corpus_file_sources_repo

    try:
        repo = corpus_file_sources_repo()
    except RequiresPostgresBackend:
        return {}
    urls: dict[str, str] = {}
    for file_id, raw in repo.source_urls_for_ids(scope, ids).items():
        url = safe_source_url(raw)
        if url:
            urls[file_id] = url
    return urls


def is_older_revision(incoming: datetime | None, stored: datetime | None) -> bool:
    if incoming is None or stored is None:
        return False
    if incoming.tzinfo is None:
        incoming = incoming.replace(tzinfo=UTC)
    if stored.tzinfo is None:
        stored = stored.replace(tzinfo=UTC)
    return incoming < stored


def sync_source_url(
    sources_repo: Any,
    *,
    corpus_file_id: str,
    source_url: str | None,
    modified_at: datetime | None = None,
    modified_by: str | None = None,
) -> bool:
    row = sources_repo.get(corpus_file_id)
    if row is None:
        return False
    changed = False
    if (row.get("source_url") or None) != source_url:
        sources_repo.set_source_url(corpus_file_id, source_url)
        changed = True
    stored_modified_at = row.get("source_modified_at")
    if (
        modified_at is not None
        and stored_modified_at != modified_at
        and not is_older_revision(modified_at, stored_modified_at)
    ):
        sources_repo.set_source_modified_at(corpus_file_id, modified_at)
        changed = True
    # Who changed it belongs to the same revision as when: written whenever
    # this revision is the stored one or newer, so a file synced before the
    # author was fetched gets it on its next sync, a newer revision never
    # keeps the previous editor's name, and a scope that turned anonymized
    # loses the name it held. An older revision changes nothing.
    if (
        modified_at is not None
        and not is_older_revision(modified_at, stored_modified_at)
        and (row.get("source_modified_by") or None) != modified_by
    ):
        sources_repo.set_source_modified_by(corpus_file_id, modified_by)
        changed = True
    return changed
