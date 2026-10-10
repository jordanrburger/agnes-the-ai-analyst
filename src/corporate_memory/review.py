from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from sqlalchemy.engine import Connection

from app.instance_config import get_memory_config
from src.corporate_memory.policy import policy_decision as decide_policy
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import (
    OPEN_STATUSES,
    STATUS_APPLIED,
    STATUS_REJECTED,
    TARGET_KIND_MEMORY,
)
from src.repositories.memory_items_pg import ITEM_ACTIVE, new_item_id
from src.semantic import annotation_review

logger = logging.getLogger(__name__)

ALLOWED_AUDIENCE_PREFIX = "group:"
POLICY_DECISIONS = frozenset({"review", "auto"})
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
    merged["statement"] = str(merged.get("statement") or "").strip()
    merged["title"] = " ".join(str(merged.get("title") or "").split())
    merged["entities"] = [str(e) for e in merged.get("entities") or []]
    merged["domain_ids"] = list(dict.fromkeys(str(d) for d in merged.get("domain_ids") or []))
    merged["audience"] = str(merged.get("audience") or "all")
    merged["conflict_item_ids"] = [str(i) for i in merged.get("conflict_item_ids") or []]
    return merged


def _validate(action: str, payload: dict[str, Any]) -> None:
    if action == "retire":
        return
    if not payload["statement"]:
        raise ReviewError("empty_statement", 422)
    audience = payload["audience"]
    if audience != "all" and not (
        audience.startswith(ALLOWED_AUDIENCE_PREFIX) and len(audience) > len(ALLOWED_AUDIENCE_PREFIX)
    ):
        raise ReviewError("invalid_audience", 422)


def _require_curated(curated: set[str] | None, *domain_sets: Sequence[str]) -> None:
    if curated is None:
        return
    for domains in domain_sets:
        wanted = set(domains)
        if not wanted or not wanted <= curated:
            raise ReviewError("not_a_curator", 403)


def _lock_targets(
    conn: Connection, target: str | None, losers: list[str], curated: set[str] | None
) -> dict[str, str]:
    if not target:
        raise ReviewError("target_not_active", 409)
    items = memory_items_repo()
    statuses = items.lock_items([target, *losers], conn=conn)
    domains = items.domain_ids_for(list(statuses), conn=conn)
    _require_curated(curated, *(domains.get(item_id, []) for item_id in statuses))
    if statuses.get(target) != ITEM_ACTIVE:
        raise ReviewError("target_not_active", 409)
    if any(loser not in statuses for loser in losers):
        raise ReviewError("unknown_conflict_item", 422)
    return statuses


def _apply(
    conn: Connection,
    proposal: dict[str, Any],
    payload: dict[str, Any],
    actor_id: str | None,
    curated: set[str] | None,
) -> dict | None:
    items = memory_items_repo()
    action = proposal["action"]
    target = proposal.get("target_id")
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
        if action == "update":
            _lock_targets(conn, target, [], curated)
            return items.add_revision(target, conn=conn, **fields)
        if action == "retire":
            _lock_targets(conn, target, [], curated)
            items.retire(target, conn=conn)
            return items.get(target, conn=conn)
        if action == "resolve_conflict":
            losers = list(dict.fromkeys(i for i in payload["conflict_item_ids"] if i != target))
            _lock_targets(conn, target, losers, curated)
            item = items.add_revision(target, conn=conn, **fields)
            for loser in losers:
                items.retire(loser, conn=conn)
            return item
    except LookupError as exc:
        raise ReviewError("target_not_active", 409) from exc
    except ValueError as exc:
        if str(exc).startswith("unknown_domain"):
            raise ReviewError("unknown_domain", 422) from exc
        raise
    raise ReviewError("unsupported_action", 422)


def decide(
    proposal_id: str,
    *,
    decision: str,
    actor_id: str | None,
    note: str | None = None,
    edits: dict[str, Any] | None = None,
    policy_decision: str = "review",
    curated: set[str] | None = None,
) -> dict:
    if decision not in ("approve", "reject"):
        raise ReviewError("invalid_decision", 422)
    if policy_decision not in POLICY_DECISIONS:
        raise ReviewError("invalid_policy_decision", 422)
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    item = None
    semantic = None
    with items.transaction() as conn:
        proposal = proposals.lock(proposal_id, conn=conn)
        if proposal is None:
            raise ReviewError("proposal_not_found", 404)
        original = proposal["payload"] or {}
        _require_curated(curated, original.get("domain_ids") or [])
        if proposal["status"] not in OPEN_STATUSES:
            raise ReviewError("proposal_not_open", 409)
        kind = proposal.get("target_kind") or TARGET_KIND_MEMORY
        if kind == annotation_review.TARGET_KIND:
            semantic = _decide_semantic(
                conn,
                proposal,
                decision=decision,
                actor_id=actor_id,
                note=note,
                edits=edits,
                policy_decision=policy_decision,
                curated=curated,
            )
        elif kind != TARGET_KIND_MEMORY:
            raise ReviewError("unsupported_target_kind", 422)
        else:
            if decision == "approve" and edits and "new_text" in edits:
                raise ReviewError("fields_not_editable", 422)
            payload = _merged_payload(original, edits) if decision == "approve" else original
            if decision == "approve":
                _require_curated(curated, payload["domain_ids"])
            findings = [f.to_dict() for f in scan_for_agent_directives(str(payload.get("statement") or ""))]
            if policy_decision == "auto":
                rechecked = {**proposal, "payload": payload, "directive_findings": findings}
                if decide_policy(rechecked, get_memory_config()) != "auto":
                    raise ReviewError("policy_declined", 409)
            if decision == "approve":
                _validate(proposal["action"], payload)
                item = _apply(conn, proposal, payload, actor_id, curated)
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
    if semantic is not None:
        annotation_review.after_decision(semantic, actor_id=actor_id)
    return {
        "proposal": proposals.get(proposal_id),
        "item": item,
        "annotation": semantic.annotation if semantic is not None else None,
    }


def _decide_semantic(
    conn: Connection,
    proposal: dict[str, Any],
    *,
    decision: str,
    actor_id: str | None,
    note: str | None,
    edits: dict[str, Any] | None,
    policy_decision: str,
    curated: set[str] | None,
) -> annotation_review.SemanticOutcome:
    _require_curated(curated, [])
    if policy_decision == "auto":
        raise ReviewError("policy_declined", 409)
    try:
        outcome = annotation_review.decide_locked(
            conn, proposal, decision=decision, actor_id=actor_id, note=note, edits=edits
        )
    except annotation_review.AnnotationReviewError as exc:
        raise ReviewError(exc.code, exc.status) from exc
    improvement_proposals_repo().mark_decided(
        proposal["id"],
        status=STATUS_APPLIED if decision == "approve" else STATUS_REJECTED,
        decided_by=actor_id,
        note=note,
        policy_decision=policy_decision,
        payload=outcome.payload,
        directive_findings=outcome.findings,
        conn=conn,
    )
    return outcome


def auto_apply_if_allowed(proposal_id: str) -> dict | None:
    proposal = improvement_proposals_repo().get(proposal_id)
    if proposal is None:
        logger.info("memory auto-apply declined for %s: proposal_not_found", proposal_id)
        return None
    if decide_policy(proposal, get_memory_config()) != "auto":
        logger.info("memory auto-apply declined for %s: policy_review", proposal_id)
        return None
    try:
        return decide(proposal_id, decision="approve", actor_id=None, policy_decision="auto")
    except ReviewError as exc:
        logger.info("memory auto-apply declined for %s: %s", proposal_id, exc.code)
        return None


def retire_item(item_id: str, *, curated: set[str] | None = None) -> dict:
    items = memory_items_repo()
    with items.transaction() as conn:
        statuses = items.lock_items([item_id], conn=conn)
        if item_id not in statuses:
            raise ReviewError("item_not_found", 404)
        _require_curated(curated, items.domain_ids_for([item_id], conn=conn).get(item_id, []))
        if not items.retire(item_id, conn=conn):
            raise ReviewError("target_not_active", 409)
        return items.get(item_id, conn=conn)
