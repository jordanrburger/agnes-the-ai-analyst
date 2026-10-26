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
