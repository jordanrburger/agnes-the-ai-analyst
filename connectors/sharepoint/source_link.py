from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from src.source_links import is_older_revision, safe_source_url, sync_source_url

__all__ = ["is_older_revision", "item_modified_at", "item_source_url", "sync_source_url"]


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
