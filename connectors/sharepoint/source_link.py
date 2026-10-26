from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from src.source_links import safe_source_url


def item_source_url(item: Mapping[str, Any], *, anonymize: bool) -> str | None:
    if anonymize:
        return None
    return safe_source_url(item.get("webUrl"))


def sync_source_url(sources_repo: Any, *, corpus_file_id: str, source_url: str | None) -> bool:
    row = sources_repo.get(corpus_file_id)
    if row is None or (row.get("source_url") or None) == source_url:
        return False
    sources_repo.set_source_url(corpus_file_id, source_url)
    return True
