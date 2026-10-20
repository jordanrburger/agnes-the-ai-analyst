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


def statement_authors(proposal: dict[str, Any]) -> list[str]:
    authors = (
        row.get("user_id")
        for row in proposal.get("evidence") or []
        if row.get("evidence_kind") == SIGNAL_EVIDENCE
        and row.get("withdrawn_at") is None
        and row.get("confirmed_by_user") is not False
    )
    return list(dict.fromkeys(a for a in authors if a))


def owners_of(domain_sets: Sequence[Sequence[str]]) -> set[str]:
    from src.company_decisions.routing import domain_owner_ids

    domains = {d for ds in domain_sets for d in ds}
    if not domain_sets or any(not ds for ds in domain_sets):
        return set()
    owners: set[str] | None = None
    for domain_id in sorted(domains):
        held = set(domain_owner_ids(domain_id))
        owners = held if owners is None else owners & held
    return owners or set()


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
    authors = statement_authors(proposal)
    if not authors:
        return None
    named = contradicted_item_ids(proposal)
    domains = item_domains(named, conn=conn)
    owners = owners_of([domains.get(item_id, []) for item_id in named])
    return next((author for author in authors if author in owners), None)
