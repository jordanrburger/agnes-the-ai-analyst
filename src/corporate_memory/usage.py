from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence

logger = logging.getLogger(__name__)

CHAT_SOURCE = "chat"
ANALYST_SOURCE = "analyst"


def _knowledge_refs(hits: Sequence[Mapping]) -> list[tuple[str, int]]:
    return [(str(h["id"]), int(h["revision"])) for h in hits if h.get("type") == "knowledge" and "revision" in h]


def _record(
    thread_id: str,
    refs: Sequence[tuple[str, int]] | Callable[[], Sequence[tuple[str, int]]],
    *,
    kind: str,
    user_id: str | None,
    source: str,
) -> int:
    try:
        from src.repositories import memory_item_usage_repo

        return memory_item_usage_repo().record(
            source=source,
            thread_id=thread_id,
            kind=kind,
            refs=refs() if callable(refs) else refs,
            user_id=user_id,
            bind_to_user=source == ANALYST_SOURCE,
        )
    except Exception:
        logger.exception("memory usage: could not record %s items for %s/%s", kind, source, thread_id)
        return 0


def record_delivered(thread_id: str, refs: Sequence[tuple[str, int]], *, user_id: str | None, source: str) -> int:
    from src.repositories.memory_item_usage_pg import DELIVERED

    return _record(thread_id, refs, kind=DELIVERED, user_id=user_id, source=source)


def record_retrieved(thread_id: str, hits: Sequence[Mapping], *, user_id: str | None, source: str) -> int:
    from src.repositories.memory_item_usage_pg import RETRIEVED

    return _record(thread_id, lambda: _knowledge_refs(hits), kind=RETRIEVED, user_id=user_id, source=source)


def record_cited(thread_id: str, refs: Sequence[tuple[str, int]], *, user_id: str | None, source: str) -> int:
    from src.repositories.memory_item_usage_pg import RETRIEVED

    return _record(thread_id, refs, kind=RETRIEVED, user_id=user_id, source=source)


MANIFEST_MAX_ITEMS = 1000


def manifest_refs(manifest: object) -> list[tuple[str, int]]:
    from src.memory_rules import SAFE_ITEM_ID_RE

    if not isinstance(manifest, list):
        return []
    refs: list[tuple[str, int]] = []
    for entry in manifest[:MANIFEST_MAX_ITEMS]:
        if not isinstance(entry, Mapping):
            continue
        item_id, revision = entry.get("id"), entry.get("revision")
        if not isinstance(item_id, str) or not SAFE_ITEM_ID_RE.match(item_id):
            continue
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            continue
        refs.append((item_id, revision))
    return refs


def record_analyst_delivered(user: Mapping, thread_id: str, manifest: object) -> int:
    from src.corporate_memory.delivery import audience_for, delivery_enabled, select_items
    from src.repositories.memory_item_usage_pg import DELIVERED

    refs = manifest_refs(manifest)
    if not refs or not thread_id or not delivery_enabled():
        return 0
    try:
        visible = {item["id"] for item in select_items(audience_for(user))}
    except Exception:
        logger.exception("memory usage: could not resolve the audience for analyst/%s", thread_id)
        return 0
    admitted = [ref for ref in refs if ref[0] in visible]
    return _record(thread_id, admitted, kind=DELIVERED, user_id=user.get("id"), source=ANALYST_SOURCE)
