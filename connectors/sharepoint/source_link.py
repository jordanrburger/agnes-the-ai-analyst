from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from src.source_links import safe_source_url, safe_source_person, sync_source_url

__all__ = ["item_modified_at", "item_modified_by", "item_source_fields", "item_source_url", "sync_source_url"]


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


_NOT_A_PERSON = frozenset({"sharepoint app", "system account", "app@sharepoint"})


def item_modified_by(item: Mapping[str, Any], *, anonymize: bool) -> str | None:
    """Display name of the person who last changed the item, as Graph reports it.

    A person's name is exactly what an anonymized scope exists to keep out,
    so it is dropped there the same way the source link is. A change made by
    an application or a system account has no person, so it is ``None``.
    """
    if anonymize:
        return None
    by = item.get("lastModifiedBy")
    if not isinstance(by, Mapping):
        return None
    user = by.get("user")
    if not isinstance(user, Mapping):
        return None
    name = safe_source_person(user.get("displayName"))
    if name is None or name.casefold() in _NOT_A_PERSON:
        return None
    return name


def item_source_fields(item: Mapping[str, Any], *, anonymize: bool) -> dict[str, Any]:
    return {
        "source_url": item_source_url(item, anonymize=anonymize),
        "modified_at": item_modified_at(item),
        "modified_by": item_modified_by(item, anonymize=anonymize),
    }
