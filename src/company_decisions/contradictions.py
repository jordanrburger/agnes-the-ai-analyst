from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

logger = logging.getLogger(__name__)

MAX_CONTRADICTED_ITEMS = 20
EVIDENCE_SOURCE = "company_decision"


def _reason(decision: dict[str, Any]) -> str:
    return f"Contradicted by company decision {decision['id']}: {decision['title']}"


def propose_retirements(
    user: Any, decision: dict[str, Any], item_ids: Sequence[str], actor_id: str | None
) -> list[str]:
    wanted = list(dict.fromkeys(i for i in item_ids if i))[:MAX_CONTRADICTED_ITEMS]
    if not wanted:
        return []
    try:
        from src.corporate_memory.delivery import audience_for, select_items
        from src.knowledge_directive_scan import scan_for_agent_directives
        from src.repositories import improvement_proposals_repo, memory_items_repo

        reachable = {item["id"]: item for item in select_items(audience_for(user))}
        proposals = improvement_proposals_repo()
        created: list[str] = []
        with memory_items_repo().transaction() as conn:
            for item_id in wanted:
                item = reachable.get(item_id)
                if item is None or proposals.has_open_for_target(target_id=item_id, action="retire", conn=conn):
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
                            "audience": item.get("audience") or "all",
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
