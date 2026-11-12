from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from app.auth.super_admin import SUPER_ADMIN_REQUIRED, is_super_admin_session, super_admin_mode
from src.repositories import RequiresPostgresBackend, session_classification_repo

SENSITIVITY_RESTRICTED = "session_restricted"


def actor_reaches_restricted(actor: Any, conn: Any = None) -> bool:
    return not super_admin_mode() or is_super_admin_session(actor, conn)


def _sensitivity_on() -> bool:
    from app.instance_config import get_session_sensitivity_config

    return get_session_sensitivity_config() is not None


def held_back_threads(source: str, thread_ids: Iterable[str | None]) -> dict[str, str | None]:
    ids = [t for t in thread_ids if t]
    if not ids:
        return {}
    from app.instance_config import get_session_sensitivity_config

    try:
        return session_classification_repo().held_back(
            source, ids, fail_safe=source == "analyst" and get_session_sensitivity_config() is not None
        )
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


def denies_restricted_read(actor: Any, source: str, thread_id: str | None, via: str) -> bool:
    if not thread_id:
        return source == "analyst" and _sensitivity_on() and not actor_reaches_restricted(actor)
    held = held_back_threads(source, [thread_id])
    if thread_id not in held:
        return False
    owner = held[thread_id]
    actor_id = str(actor.get("id") or "")
    if owner and owner == actor_id:
        return False
    if not actor_reaches_restricted(actor):
        return True
    from src.audit_helpers import log_safe

    log_safe(
        user_id=actor.get("id"),
        action="session_analysis.restricted_read",
        resource=f"{source}/{thread_id}",
        params={"via": via},
    )
    return False


__all__ = [
    "SENSITIVITY_RESTRICTED",
    "SUPER_ADMIN_REQUIRED",
    "actor_reaches_restricted",
    "denies_restricted_read",
    "held_back_threads",
    "hidden_from",
    "is_hidden_from",
]
