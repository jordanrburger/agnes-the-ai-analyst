from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.engine import Connection

from src.corporate_memory.scope import MemoryReader

RESOLVE_CONFLICT = "resolve_conflict"
SIGNAL_EVIDENCE = "signal"


def contradicted_item_ids(proposal: dict[str, Any]) -> list[str]:
    payload = proposal.get("payload") or {}
    named = [proposal.get("target_id")] if proposal.get("action") == RESOLVE_CONFLICT else []
    named += list(payload.get("conflict_item_ids") or [])
    return list(dict.fromkeys(i for i in named if i))


def is_conflict(proposal: dict[str, Any]) -> bool:
    return (proposal.get("target_kind") or "memory") == "memory" and bool(contradicted_item_ids(proposal))


def statement_author(proposal: dict[str, Any]) -> str | None:
    first = next(
        (row for row in proposal.get("evidence") or [] if row.get("evidence_kind") == SIGNAL_EVIDENCE), None
    )
    if first is None or first.get("withdrawn_at") is not None or first.get("confirmed_by_user") is False:
        return None
    return first.get("user_id") or None


def owns_all(user_id: str, domain_sets: Sequence[Sequence[str]]) -> bool:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, users_repo
    from src.service_accounts import is_person

    if not domain_sets or any(not ds for ds in domain_sets):
        return False
    user = users_repo().get_by_id(user_id)
    if user is None or not is_person(user) or user.get("active", True) is False:
        return False
    granted = set(
        resource_grants_repo().list_resource_ids_for_user(
            user_id, ResourceType.DECISION_DOMAIN.value, include_everyone=False
        )
    )
    return all(set(ds) <= granted for ds in domain_sets)


def item_domains(item_ids: Sequence[str], *, conn: Connection | None = None) -> dict[str, list[str]]:
    from src.repositories import memory_items_repo

    items = memory_items_repo()
    if conn is not None:
        return items.domain_ids_for(list(item_ids), conn=conn, reader=MemoryReader.organisation())
    with items.transaction() as own:
        return items.domain_ids_for(list(item_ids), conn=own, reader=MemoryReader.organisation())


def conflict_owner(proposal: dict[str, Any], *, conn: Connection | None = None) -> str | None:
    if not is_conflict(proposal):
        return None
    author = statement_author(proposal)
    if author is None:
        return None
    named = contradicted_item_ids(proposal)
    domains = item_domains(named, conn=conn)
    proposed = list((proposal.get("payload") or {}).get("domain_ids") or [])
    return author if owns_all(author, [*(domains.get(i, []) for i in named), proposed]) else None
