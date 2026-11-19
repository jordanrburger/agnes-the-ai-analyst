from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from src.source_links import safe_source_url


def item_source_url(item: Mapping[str, Any], *, anonymize: bool) -> str | None:
    if anonymize:
        return None
    return safe_source_url(item.get("webUrl"))


def item_modified_at(item: Mapping[str, Any]) -> datetime | None:
    raw = item.get("lastModifiedDateTime") or (item.get("fileSystemInfo") or {}).get("lastModifiedDateTime")
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def is_older_revision(incoming: datetime | None, stored: datetime | None) -> bool:
    if incoming is None or stored is None:
        return False
    if incoming.tzinfo is None:
        incoming = incoming.replace(tzinfo=UTC)
    if stored.tzinfo is None:
        stored = stored.replace(tzinfo=UTC)
    return incoming < stored


def sync_source_url(
    sources_repo: Any, *, corpus_file_id: str, source_url: str | None, modified_at: datetime | None = None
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
    return changed
