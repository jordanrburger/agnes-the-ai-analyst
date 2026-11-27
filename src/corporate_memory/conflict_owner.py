from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.engine import Connection

from src.corporate_memory.scope import MemoryReader
from src.repositories.memory_item_links_pg import PROMOTION_SOURCE
from src.repositories.memory_signals_pg import ARTIFACT_COMMENT_SOURCE, ORIGIN_EXPLICIT_CAPTURE

RESOLVE_CONFLICT = "resolve_conflict"
OWNER_UPDATE = "update"
SIGNAL_EVIDENCE = "signal"
ORGANISATION_SCOPE = "all"
STATEMENT_AUTHOR_KEY = "statement_author"
SESSION_ANALYSIS_ORIGIN = "session_analysis"
TYPED_DIRECT_ORIGINS = frozenset({"explicit_capture", "open_question", "item_report"})


def _ids(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def contradicted_item_ids(proposal: dict[str, Any]) -> list[str]:
    payload = proposal.get("payload") or {}
    named = [proposal.get("target_id")] if proposal.get("action") == RESOLVE_CONFLICT else []
    named += _ids(payload.get("conflict_item_ids"))
    return list(dict.fromkeys(str(i) for i in named if i))


def reached_item_ids(proposal: dict[str, Any]) -> list[str]:
    target = [str(proposal["target_id"])] if proposal.get("target_id") else []
    return list(dict.fromkeys([*contradicted_item_ids(proposal), *target]))


def is_conflict(proposal: dict[str, Any]) -> bool:
    return (proposal.get("target_kind") or "memory") == "memory" and bool(contradicted_item_ids(proposal))


def is_owner_update(proposal: dict[str, Any]) -> bool:
    return (
        (proposal.get("target_kind") or "memory") == "memory"
        and proposal.get("action") == OWNER_UPDATE
        and bool(proposal.get("target_id"))
        and not _ids((proposal.get("payload") or {}).get("conflict_item_ids"))
    )


def on_owner_path(proposal: dict[str, Any]) -> bool:
    return is_conflict(proposal) or is_owner_update(proposal)


def _confirmed(row: dict[str, Any]) -> bool:
    return row.get("confirmed_by_user") is True


def signal_author(signal: dict[str, Any]) -> str | None:
    if signal.get("withdrawn_at") is not None or not _confirmed(signal):
        return None
    if signal.get("source") == PROMOTION_SOURCE:
        return None
    if signal.get("origin") == SESSION_ANALYSIS_ORIGIN:
        author = signal.get("author_user_id")
        return author if author and author == signal.get("user_id") else None
    if signal.get("origin") in TYPED_DIRECT_ORIGINS:
        return signal.get("user_id") or None
    return None


def _typed(text: Any) -> str:
    from src.repositories.improvement_proposals_pg import normalise_statement

    return normalise_statement(text)


def authored_by(signal: dict[str, Any], statement: Any) -> dict[str, str] | None:
    author = signal_author(signal)
    typed = _typed(signal.get("statement"))
    if author is None or not typed or typed != _typed(statement):
        return None
    return {
        "user_id": author,
        "source": str(signal.get("source") or ""),
        "thread_id": str(signal.get("thread_id") or ""),
        "origin": str(signal.get("origin") or ""),
        "statement": typed,
    }


def statement_author(proposal: dict[str, Any]) -> str | None:
    payload = proposal.get("payload") or {}
    stored = payload.get(STATEMENT_AUTHOR_KEY)
    if not isinstance(stored, dict) or not stored.get("user_id"):
        return None
    if not stored.get("statement") or stored["statement"] != _typed(payload.get("statement")):
        return None
    for row in proposal.get("evidence") or []:
        if (
            row.get("evidence_kind") == SIGNAL_EVIDENCE
            and row.get("withdrawn_at") is None
            and _confirmed(row)
            and row.get("user_id") == stored["user_id"]
            and str(row.get("source") or "") == stored.get("source")
            and str(row.get("thread_id") or "") == stored.get("thread_id")
        ):
            return str(stored["user_id"])
    return None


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


def organisation_wide(proposal: dict[str, Any], items: Sequence[dict[str, Any]]) -> bool:
    scopes = [(proposal.get("payload") or {}).get("scope"), *(i.get("scope") for i in items)]
    return all((scope or ORGANISATION_SCOPE) == ORGANISATION_SCOPE for scope in scopes)


def _items(item_ids: Sequence[str], conn: Connection) -> list[dict[str, Any] | None]:
    from src.repositories import memory_items_repo

    items = memory_items_repo()
    return [items.get(i, conn=conn, reader=MemoryReader.organisation()) for i in item_ids]


def _reaches_only_the_organisation(proposal: dict[str, Any], item_ids: Sequence[str], conn: Connection | None) -> bool:
    from src.repositories import memory_items_repo

    if conn is not None:
        found = _items(item_ids, conn)
    else:
        with memory_items_repo().transaction() as own:
            found = _items(item_ids, own)
    return all(i is not None for i in found) and organisation_wide(proposal, [i for i in found if i is not None])


def owner_words(origin: Any, source: Any) -> bool:
    return origin == ORIGIN_EXPLICIT_CAPTURE and source != ARTIFACT_COMMENT_SOURCE


def _from_note(proposal: dict[str, Any]) -> bool:
    stored = (proposal.get("payload") or {}).get(STATEMENT_AUTHOR_KEY)
    return isinstance(stored, dict) and owner_words(stored.get("origin"), stored.get("source"))


def decision_owner(proposal: dict[str, Any], *, conn: Connection | None = None) -> str | None:
    if not on_owner_path(proposal):
        return None
    if is_owner_update(proposal) and not _from_note(proposal):
        return None
    author = statement_author(proposal)
    return author if author is not None and _settles(author, proposal, conn) else None


def could_settle(user_id: str, proposal: dict[str, Any]) -> bool:
    from src.corporate_memory.policy import ORG_WIDE_HINT

    payload = proposal.get("payload") or {}
    return (
        on_owner_path(proposal)
        and len(_ids(payload.get("domain_ids"))) == 1
        and payload.get("audience_hint") in (None, ORG_WIDE_HINT)
        and _settles(user_id, proposal, None)
    )


def _settles(user_id: str, proposal: dict[str, Any], conn: Connection | None) -> bool:
    named = reached_item_ids(proposal)
    if not _reaches_only_the_organisation(proposal, named, conn):
        return False
    domains = item_domains(named, conn=conn)
    proposed = _ids((proposal.get("payload") or {}).get("domain_ids"))
    if not _keeps_domains(proposal, named, domains, proposed):
        return False
    return owns_all(user_id, [*(domains.get(i, []) for i in named), proposed])


def _keeps_domains(
    proposal: dict[str, Any], named: Sequence[str], domains: dict[str, list[str]], proposed: Sequence[str]
) -> bool:
    revised = [proposal["target_id"]] if proposal.get("target_id") else list(named)
    return all(set(proposed) <= set(domains.get(i, [])) for i in revised)
