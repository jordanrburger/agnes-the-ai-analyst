from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.engine import Connection

from src.corporate_memory.checks import request_item_rechecks, request_memory_checks
from src.corporate_memory.policy import CONFLICT_AWARE_KEY, IMPROVEMENT_AGENT_ACTOR
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import EVIDENCE_KIND_WITHDRAWAL, normalise_statement
from src.repositories.memory_items_pg import ITEM_ACTIVE

RETIRE_REASON = "its only evidence, a Kai note, was deleted upstream"
RETIRE_REASON_CHANGED = "its only evidence, a Kai note, was changed upstream"
REVERT_REASON = "its latest evidence, a Kai note, was deleted upstream; this returns it to revision {revision}"
REVERT_REASON_CHANGED = "its latest evidence, a Kai note, was changed upstream; this returns it to revision {revision}"


def _withdrawal_evidence(signal: dict) -> dict[str, Any]:
    return {
        "evidence_kind": EVIDENCE_KIND_WITHDRAWAL,
        "source": signal["source"],
        "thread_id": signal["thread_id"],
        "statement": signal.get("statement") or "",
        "conversation_end": signal.get("conversation_end"),
        "approved_upstream": signal.get("approved_upstream"),
    }


def _findings(statement: str) -> list[dict]:
    return [f.to_dict() for f in scan_for_agent_directives(statement)] if statement else []


def _propose_retire(conn: Connection, item: dict, signal: dict, changed: bool) -> str | None:
    proposals = improvement_proposals_repo()
    if proposals.has_open_for_target(target_id=item["id"], action="retire", conn=conn):
        return None
    payload = {
        "title": item["title"],
        "statement": item["statement"],
        "reason": RETIRE_REASON_CHANGED if changed else RETIRE_REASON,
        "domain_ids": list(item["domain_ids"]),
        "conflict_item_ids": [],
        "audience": "all",
    }
    return proposals.create(
        action="retire",
        subject=item["title"],
        payload=payload,
        target_id=item["id"],
        created_by=IMPROVEMENT_AGENT_ACTOR,
        directive_findings=_findings(item["statement"]),
        evidence=[_withdrawal_evidence(signal)],
        conn=conn,
    )["id"]


def _propose_revert(conn: Connection, item: dict, revision: dict, signal: dict, changed: bool) -> str | None:
    proposals = improvement_proposals_repo()
    if proposals.has_open_for_target(
        target_id=item["id"], action="update", evidence_kind=EVIDENCE_KIND_WITHDRAWAL, conn=conn
    ):
        return None
    payload = {
        "title": revision["title"],
        "statement": revision["statement"],
        "entities": list(revision.get("entities") or []),
        "audience": revision["audience"],
        "domain_ids": list(revision["domain_ids"]),
        "conflict_item_ids": [],
        "reason": (REVERT_REASON_CHANGED if changed else REVERT_REASON).format(revision=revision["revision"]),
        CONFLICT_AWARE_KEY: True,
    }
    return proposals.create(
        action="update",
        subject=revision["title"],
        payload=payload,
        target_id=item["id"],
        created_by=IMPROVEMENT_AGENT_ACTOR,
        directive_findings=_findings(revision["statement"]),
        evidence=[_withdrawal_evidence(signal)],
        conn=conn,
    )["id"]


def _assess(conn: Connection, item_id: str, signal: dict, changed: bool, out: dict[str, Any]) -> None:
    items = memory_items_repo()
    item = items.get(item_id, conn=conn)
    revisions = items.list_revisions(item_id, conn=conn)
    live = improvement_proposals_repo().with_live_evidence(
        [r["proposal_id"] for r in revisions if r["proposal_id"] is not None], conn=conn
    )
    supported = [r for r in revisions if r["proposal_id"] is None or r["proposal_id"] in live]
    if not supported:
        proposal_id = _propose_retire(conn, item, signal, changed)
        if proposal_id is not None:
            out["retire_proposals"].append(proposal_id)
        return
    if any(r["revision"] == item["revision"] for r in supported):
        if item_id not in out["recheck_items"]:
            out["recheck_items"].append(item_id)
        return
    if normalise_statement(supported[-1]["statement"]) == normalise_statement(item["statement"]):
        if item_id not in out["recheck_items"]:
            out["recheck_items"].append(item_id)
        return
    proposal_id = _propose_revert(conn, item, supported[-1], signal, changed)
    if proposal_id is not None:
        out["update_proposals"].append(proposal_id)


def withdraw_evidence(signals: Sequence[dict], *, changed: bool = False) -> dict:
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    out: dict[str, Any] = {"withdrawn_evidence": 0, "retire_proposals": [], "update_proposals": [], "recheck_items": []}
    try:
        for signal in signals:
            if not signal.get("source") or not signal.get("thread_id"):
                continue
            with items.transaction() as conn:
                found: dict[str, Any] = {"retire_proposals": [], "update_proposals": [], "recheck_items": []}
                touched = proposals.withdraw_evidence_rows(
                    source=signal["source"],
                    thread_id=signal["thread_id"],
                    statement=(signal.get("statement") or "") if changed else None,
                    conn=conn,
                )
                item_ids = items.active_ids_from_proposals(touched, conn=conn)
                statuses = items.lock_items(item_ids, conn=conn)
                for item_id in item_ids:
                    if statuses.get(item_id) == ITEM_ACTIVE:
                        _assess(conn, item_id, signal, changed, found)
            out["withdrawn_evidence"] += len(touched)
            out["retire_proposals"].extend(found["retire_proposals"])
            out["update_proposals"].extend(found["update_proposals"])
            out["recheck_items"].extend(i for i in found["recheck_items"] if i not in out["recheck_items"])
    finally:
        out["checks"] = request_memory_checks(out["retire_proposals"] + out["update_proposals"])
        out["rechecks"] = request_item_rechecks(out["recheck_items"])
    return out
