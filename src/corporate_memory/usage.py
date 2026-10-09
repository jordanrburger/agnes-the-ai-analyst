from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence

logger = logging.getLogger(__name__)

CHAT_SOURCE = "chat"


def _knowledge_refs(hits: Sequence[Mapping]) -> list[tuple[str, int]]:
    return [(str(h["id"]), int(h["revision"])) for h in hits if h.get("type") == "knowledge" and "revision" in h]


def _record(
    thread_id: str,
    refs: Sequence[tuple[str, int]] | Callable[[], Sequence[tuple[str, int]]],
    *,
    kind: str,
    user_id: str | None,
) -> int:
    try:
        from src.repositories import memory_item_usage_repo

        return memory_item_usage_repo().record(
            source=CHAT_SOURCE, thread_id=thread_id, kind=kind, refs=refs() if callable(refs) else refs, user_id=user_id
        )
    except Exception:
        logger.exception("memory usage: could not record %s items for thread %s", kind, thread_id)
        return 0


def record_delivered(thread_id: str, refs: Sequence[tuple[str, int]], *, user_id: str | None) -> int:
    from src.repositories.memory_item_usage_pg import DELIVERED

    return _record(thread_id, refs, kind=DELIVERED, user_id=user_id)


def record_retrieved(thread_id: str, hits: Sequence[Mapping], *, user_id: str | None) -> int:
    from src.repositories.memory_item_usage_pg import RETRIEVED

    return _record(thread_id, lambda: _knowledge_refs(hits), kind=RETRIEVED, user_id=user_id)
