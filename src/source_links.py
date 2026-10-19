from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

from src import url_safety

if TYPE_CHECKING:
    from src.sharepoint_access.scope import ReadScope

MAX_SOURCE_URL_LEN = 2048


def safe_source_url(value: object) -> str | None:
    checked = url_safety.classify(
        value if isinstance(value, str) else None, url_safety.SOURCE_CITATION, max_length=MAX_SOURCE_URL_LEN
    )
    return checked.value if checked.ok else None


def source_urls_for_files(scope: ReadScope, file_ids: Iterable[str | None]) -> dict[str, str]:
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
