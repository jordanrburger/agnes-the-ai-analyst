from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from src.company_decisions.errors import DecisionError

logger = logging.getLogger(__name__)

MAX_CONTRADICTED_ITEMS = 20
EVIDENCE_SOURCE = "company_decision"


def _reason(decision: dict[str, Any]) -> str:
    return f"Contradicted by company decision {decision['id']}: {decision['title']}"


def qualifying_items(user: Any, domain_id: str | None, item_ids: Sequence[str]) -> list[dict[str, Any]]:
    wanted = list(dict.fromkeys(i for i in item_ids if i))
    if not wanted:
        return []
    if len(wanted) > MAX_CONTRADICTED_ITEMS:
        raise DecisionError("too_many_contradicted_items", 422)
    from src.corporate_memory.delivery import audience_for, select_items
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    reachable = {item["id"] for item in select_items(audience_for(user))}
    items = memory_items_repo()
    found: list[dict[str, Any]] = []
    for item_id in wanted:
        item = items.get(item_id, reader=MemoryReader.organisation())
        in_domain = item is not None and domain_id is not None and domain_id in (item.get("domain_ids") or [])
        if item is None or item.get("status") != "active" or not (item_id in reachable or in_domain):
            raise DecisionError("contradicted_item_not_found", 422)
        found.append(item)
    return found


def propose_retirements(decision: dict[str, Any], items: Sequence[dict[str, Any]], actor_id: str | None) -> list[str]:
    if not items:
        return []
    try:
        from src.corporate_memory.scope import MemoryReader
        from src.knowledge_directive_scan import scan_for_agent_directives
        from src.repositories import improvement_proposals_repo, memory_items_repo

        proposals = improvement_proposals_repo()
        created: list[str] = []
        with memory_items_repo().transaction() as conn:
            for item in items:
                item_id = item["id"]
                if proposals.has_open_for_target(
                    target_id=item_id, action="retire", conn=conn, reader=MemoryReader.organisation()
                ):
                    continue
                statement = str(item.get("statement") or "")
                created.append(
                    proposals.create(
                        action="retire",
                        subject=str(item.get("title") or ""),
                        payload={
                            "title": item.get("title"),
                            "statement": statement,
                            "reason": _reason(decision),
                            "domain_ids": list(item.get("domain_ids") or []),
                            "conflict_item_ids": [],
                            "scope": item.get("scope") or "all",
                            "decision_id": decision["id"],
                        },
                        target_id=item_id,
                        created_by=actor_id,
                        directive_findings=[f.to_dict() for f in scan_for_agent_directives(statement)],
                        evidence=[
                            {
                                "evidence_kind": "reviewer",
                                "source": EVIDENCE_SOURCE,
                                "thread_id": decision["id"],
                                "user_id": actor_id,
                                "statement": _reason(decision),
                            }
                        ],
                        conn=conn,
                    )["id"]
                )
        return created
    except Exception:
        logger.exception("retire proposals for decision %s could not be filed", decision.get("id"))
        return []


def settled_items(user: Any, rows: Sequence[dict[str, Any]], owned: set[str] | None) -> dict[str, dict[str, Any]]:
    try:
        return _settled_items(user, rows, owned)
    except Exception:
        logger.warning("settled memory items could not be read", exc_info=True)
        return {}


def _reaches(audience: Any, item: dict[str, Any]) -> bool:
    if not audience.reader.admits(str(item.get("scope") or "")):
        return False
    domains = [str(d) for d in item.get("domain_ids") or []]
    if not domains:
        return not audience.restricted
    return audience.domain_ids is None or any(d in audience.domain_ids for d in domains)


def _settled_items(user: Any, rows: Sequence[dict[str, Any]], owned: set[str] | None) -> dict[str, dict[str, Any]]:
    from src.company_decisions.rights import owns
    from src.corporate_memory.delivery import audience_for
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo, memory_items_repo

    reader = MemoryReader.organisation()
    targets = improvement_proposals_repo().retire_targets_by_decision([row["id"] for row in rows], reader=reader)
    if not targets:
        return {}
    found = memory_items_repo().current_many([i for ids in targets.values() for i in ids], reader=reader)
    audience = audience_for(user)
    domain_of = {row["id"]: row.get("domain_id") for row in rows}
    settled: dict[str, dict[str, Any]] = {}
    for decision_id, item_ids in targets.items():
        items = [found[i] for i in item_ids if i in found]
        shown = [
            {"id": item["id"], "title": str(item.get("title") or "")}
            for item in items
            if owned is None or _reaches(audience, item) or any(owns(owned, d) for d in item.get("domain_ids") or [])
        ]
        manages = owned is None or owns(owned, domain_of.get(decision_id))
        count = len(items) if manages else len(shown)
        if count:
            settled[decision_id] = {"count": count, "items": shown}
    return settled
