from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from src.corporate_memory.checks import request_memory_checks
from src.corporate_memory.retarget import copied_evidence
from src.corporate_memory.review import ReviewError
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import OPEN_STATUSES, STATUS_REJECTED, TARGET_KIND_SOURCE_GAP
from src.semantic import annotation_review

PROMOTED = "promoted"
TO_MEMORY = "memory"
TO_SEMANTIC_MODEL = annotation_review.TARGET_KIND


@dataclass(frozen=True)
class SemanticEdit:
    address: str
    op: str
    new_text: str


def _open_gap(proposals, proposal_id: str, conn) -> dict[str, Any]:
    gap = proposals.lock(proposal_id, conn=conn)
    if gap is None:
        raise ReviewError("proposal_not_found", 404)
    if gap["target_kind"] != TARGET_KIND_SOURCE_GAP:
        raise ReviewError("not_a_source_gap", 422)
    if gap["status"] not in OPEN_STATUSES:
        raise ReviewError("proposal_not_open", 409)
    return gap


def promote_to_memory(
    proposal_id: str, *, actor_id: str, statement: str | None, domain_ids: list[str] | None
) -> dict[str, Any]:
    proposals = improvement_proposals_repo()
    with memory_items_repo().transaction() as conn:
        gap = _open_gap(proposals, proposal_id, conn)
        payload = dict(gap.get("payload") or {})
        if statement is not None and statement.strip():
            payload["statement"] = statement.strip()
        if domain_ids is not None:
            payload["domain_ids"] = list(dict.fromkeys(domain_ids))
        text = str(payload.get("statement") or "").strip()
        if not text and gap["action"] != "retire":
            raise ReviewError("empty_statement", 422)
        payload["promoted_from_source_gap"] = True
        payload["promoted_by"] = actor_id
        proposals.move_to_memory(
            proposal_id,
            payload=payload,
            directive_findings=[f.to_dict() for f in scan_for_agent_directives(text)],
            conn=conn,
        )
    request_memory_checks([proposal_id])
    return proposals.get(proposal_id) or {}


def promote_to_semantic_model(proposal_id: str, *, actor_id: str, edit: SemanticEdit) -> dict[str, Any]:
    proposals = improvement_proposals_repo()
    with memory_items_repo().transaction() as conn:
        _open_gap(proposals, proposal_id, conn)
    gap = proposals.get(proposal_id) or {}
    statement = str((gap.get("payload") or {}).get("statement") or gap.get("subject") or "")
    try:
        created = annotation_review.submit_finding(
            actor_id=actor_id,
            address=edit.address,
            action="create",
            op=edit.op,
            new_text=edit.new_text,
            statement=statement,
            annotation_id=None,
            supersedes_memory_item_ids=[],
        )
    except annotation_review.AnnotationReviewError as exc:
        raise ReviewError(exc.code, exc.status) from exc
    with memory_items_repo().transaction() as conn:
        locked = _open_gap(proposals, proposal_id, conn)
        proposals.add_evidence(created["id"], copied_evidence(gap.get("evidence") or []), conn=conn)
        proposals.mark_decided(
            proposal_id,
            status=STATUS_REJECTED,
            decided_by=actor_id,
            note=f"promoted to the semantic layer as {created['id']}",
            policy_decision=PROMOTED,
            payload={**(locked.get("payload") or {}), "promoted_to": created["id"]},
            directive_findings=list(locked.get("directive_findings") or []),
            conn=conn,
        )
    return proposals.get(created["id"]) or created
