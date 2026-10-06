from __future__ import annotations

from typing import Any

from app.instance_config import get_memory_config
from src.corporate_memory.policy import policy_decision as decide_policy
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import STATUS_APPLIED, STATUS_REJECTED
from src.repositories.memory_items_pg import new_item_id

ALLOWED_AUDIENCE_PREFIX = "group:"
_EDITABLE = ("title", "statement", "entities", "audience", "domain_ids")


class ReviewError(Exception):
    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _merged_payload(payload: dict[str, Any], edits: dict[str, Any] | None) -> dict[str, Any]:
    merged = dict(payload)
    for key in _EDITABLE:
        if edits and edits.get(key) is not None:
            merged[key] = edits[key]
    merged["statement"] = " ".join(str(merged.get("statement") or "").split())
    merged["title"] = " ".join(str(merged.get("title") or "").split())
    merged["entities"] = [str(e) for e in merged.get("entities") or []]
    merged["domain_ids"] = list(dict.fromkeys(str(d) for d in merged.get("domain_ids") or []))
    merged["audience"] = str(merged.get("audience") or "all")
    merged["conflict_item_ids"] = [str(i) for i in merged.get("conflict_item_ids") or []]
    return merged


def _validate(action: str, payload: dict[str, Any]) -> None:
    if action != "retire" and not payload["statement"]:
        raise ReviewError("empty_statement", 422)
    audience = payload["audience"]
    if audience != "all" and not (
        audience.startswith(ALLOWED_AUDIENCE_PREFIX) and len(audience) > len(ALLOWED_AUDIENCE_PREFIX)
    ):
        raise ReviewError("invalid_audience", 422)


def _apply(conn, action: str, proposal: dict[str, Any], payload: dict[str, Any], actor_id: str | None) -> dict | None:
    items = memory_items_repo()
    fields = {
        "title": payload["title"] or proposal["subject"],
        "statement": payload["statement"],
        "entities": payload["entities"],
        "audience": payload["audience"],
        "domain_ids": payload["domain_ids"],
        "proposal_id": proposal["id"],
        "created_by": actor_id,
    }
    try:
        if action == "create":
            return items.create_item(item_id=new_item_id(), provenance="proposal", conn=conn, **fields)
        target = proposal.get("target_id")
        if not target:
            raise ReviewError("target_not_active", 409)
        if action == "retire":
            if not items.retire(target, conn=conn):
                raise ReviewError("target_not_active", 409)
            return items.get(target, conn=conn)
        item = items.add_revision(target, conn=conn, **fields)
        if action == "resolve_conflict":
            for loser in payload["conflict_item_ids"]:
                if loser != target:
                    items.retire(loser, conn=conn)
        return item
    except LookupError as exc:
        raise ReviewError("target_not_active", 409) from exc
    except ValueError as exc:
        if str(exc).startswith("unknown_domain"):
            raise ReviewError("unknown_domain", 422) from exc
        raise


def decide(
    proposal_id: str,
    *,
    decision: str,
    actor_id: str | None,
    note: str | None = None,
    edits: dict[str, Any] | None = None,
    policy_decision: str = "review",
) -> dict:
    if decision not in ("approve", "reject"):
        raise ReviewError("invalid_decision", 422)
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    if not proposals.exists(proposal_id):
        raise ReviewError("proposal_not_found", 404)
    with items.transaction() as conn:
        proposal = proposals.lock_open(proposal_id, conn=conn)
        if proposal is None:
            raise ReviewError("proposal_not_open", 409)
        payload = _merged_payload(proposal["payload"] or {}, edits)
        findings = [f.to_dict() for f in scan_for_agent_directives(payload["statement"])]
        item = None
        if decision == "approve":
            _validate(proposal["action"], payload)
            item = _apply(conn, proposal["action"], proposal, payload, actor_id)
        proposals.mark_decided(
            proposal_id,
            status=STATUS_APPLIED if decision == "approve" else STATUS_REJECTED,
            decided_by=actor_id,
            note=note,
            policy_decision=policy_decision,
            payload=payload,
            directive_findings=findings,
            conn=conn,
        )
    return {"proposal": proposals.get(proposal_id), "item": item}


def auto_apply_if_allowed(proposal_id: str) -> dict | None:
    proposal = improvement_proposals_repo().get(proposal_id)
    if proposal is None or decide_policy(proposal, get_memory_config()) != "auto":
        return None
    try:
        return decide(proposal_id, decision="approve", actor_id=None, policy_decision="auto")
    except ReviewError:
        return None


def retire_item(item_id: str, *, actor_id: str, note: str | None) -> dict:
    items = memory_items_repo()
    if not items.retire(item_id):
        raise ReviewError("target_not_active", 409)
    return items.get(item_id)
