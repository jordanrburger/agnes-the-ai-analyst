from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.auth.super_admin import SUPER_ADMIN_REQUIRED, is_super_admin_session, super_admin_mode
from src.repositories import RequiresPostgresBackend, session_classification_repo

SENSITIVITY_RESTRICTED = "session_restricted"


def actor_reaches_restricted(actor: Any, conn: Any = None) -> bool:
    return not super_admin_mode() or is_super_admin_session(actor, conn)


def held_back_threads(source: str, thread_ids: Iterable[str | None]) -> dict[str, str | None]:
    ids = [t for t in thread_ids if t]
    if not ids:
        return {}
    try:
        return session_classification_repo().held_back(source, ids)
    except RequiresPostgresBackend:
        return {}


def hidden_from(actor: Any, source: str, thread_ids: Iterable[str | None]) -> set[str]:
    held = held_back_threads(source, thread_ids)
    if not held or actor_reaches_restricted(actor):
        return set()
    actor_id = str(actor.get("id") or "")
    return {thread for thread, owner in held.items() if not owner or owner != actor_id}


def is_hidden_from(actor: Any, source: str, thread_id: str | None) -> bool:
    return bool(thread_id) and thread_id in hidden_from(actor, source, [thread_id])


__all__ = [
    "SENSITIVITY_RESTRICTED",
    "SUPER_ADMIN_REQUIRED",
    "actor_reaches_restricted",
    "held_back_threads",
    "hidden_from",
    "is_hidden_from",
]
