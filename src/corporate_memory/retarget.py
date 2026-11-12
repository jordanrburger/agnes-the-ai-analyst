from __future__ import annotations

from typing import Any

from src.corporate_memory.checks import request_memory_checks
from src.corporate_memory.review import ReviewError
from src.corporate_memory.scope import MemoryReader
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import EVIDENCE_KIND_WITHDRAWAL, OPEN_STATUSES, STATUS_REJECTED
from src.semantic.annotation_review import TARGET_KIND as SEMANTIC_TARGET_KIND

RETARGETED = "retargeted"
RETARGETED_TO_KEY = "retargeted_to"
EVIDENCE_FIELDS = (
    "evidence_kind",
    "source",
    "thread_id",
    "user_id",
    "signal_kind",
    "statement",
    "evidence_quote",
    "conversation_end",
    "legacy_item_id",
    "confirmed_by_user",
    "approved_upstream",
    "agent_id",
)


def _statement(payload: dict[str, Any], override: str | None) -> str:
    if override is not None and override.strip():
        return override.strip()
    return str(payload.get("new_text") or "").strip()


def copied_evidence(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {field: row.get(field) for field in EVIDENCE_FIELDS}
        for row in rows
        if row.get("withdrawn_at") is None and row.get("evidence_kind") != EVIDENCE_KIND_WITHDRAWAL
    ]


def retarget_to_memory(proposal_id: str, *, actor_id: str, statement: str | None, domain_ids: list[str]) -> dict:
    proposals = improvement_proposals_repo()
    with memory_items_repo().transaction() as conn:
        source = proposals.lock(proposal_id, conn=conn)
        if source is None:
            raise ReviewError("proposal_not_found", 404)
        if source["target_kind"] != SEMANTIC_TARGET_KIND:
            raise ReviewError("unsupported_target_kind", 422)
        if source["status"] not in OPEN_STATUSES:
            raise ReviewError("proposal_not_open", 409)
        payload = source.get("payload") or {}
        text = _statement(payload, statement)
        if not text:
            raise ReviewError("empty_statement", 422)
        evidence = proposals.get(proposal_id, reader=MemoryReader.organisation()) or {}
        created = proposals.create(
            action="create",
            subject=source["subject"],
            payload={
                "title": source["subject"],
                "statement": text,
                "entities": [],
                "scope": "all",
                "domain_ids": list(dict.fromkeys(domain_ids)),
                "conflict_item_ids": [],
                "retargeted_from": proposal_id,
                "retargeted_by": actor_id,
                "admin_only": True,
            },
            created_by=actor_id,
            directive_findings=[f.to_dict() for f in scan_for_agent_directives(text)],
            evidence=copied_evidence(evidence.get("evidence") or []),
            conn=conn,
        )
        proposals.mark_decided(
            proposal_id,
            status=STATUS_REJECTED,
            decided_by=actor_id,
            note=f"retargeted to memory as {created['id']}",
            policy_decision=RETARGETED,
            payload={**payload, RETARGETED_TO_KEY: created["id"]},
            directive_findings=list(source.get("directive_findings") or []),
            conn=conn,
        )
    request_memory_checks([created["id"]])
    return proposals.get(created["id"], reader=MemoryReader.organisation()) or created
