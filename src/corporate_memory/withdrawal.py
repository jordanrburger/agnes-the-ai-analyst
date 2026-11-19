from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy.engine import Connection

from src.anonymization import redact_contact_details
from src.corporate_memory.checks import request_item_rechecks, request_memory_checks
from src.corporate_memory.policy import CONFLICT_AWARE_KEY, IMPROVEMENT_AGENT_ACTOR
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import improvement_proposals_repo, memory_items_repo
from src.repositories.improvement_proposals_pg import EVIDENCE_KIND_WITHDRAWAL, normalise_statement
from src.repositories.memory_items_pg import ITEM_ACTIVE
from src.repositories.memory_signals_pg import signal_key
from src.session_analysis.record import Message
from src.session_analysis.signals import USER_EVIDENCE_KINDS

KEEP_QUOTED_SWITCH = "memory_keep_quoted_evidence"
KEPT_REASON = "quote still in the conversation"
EARLIER_CAPTURES_SWITCH = "memory_reconcile_earlier_captures"

RETIRE_REASON = "its only evidence, a Kai note, was deleted upstream"
RETIRE_REASON_CHANGED = "its only evidence, a Kai note, was changed upstream"
REVERT_REASON = "its latest evidence, a Kai note, was deleted upstream; this returns it to revision {revision}"
REVERT_REASON_CHANGED = "its latest evidence, a Kai note, was changed upstream; this returns it to revision {revision}"
RETIRE_REASON_SUPERSEDED = (
    "its only evidence, a lesson from a conversation, was not found again when the conversation was re-read "
    "at signal prompt version {version}"
)
REVERT_REASON_SUPERSEDED = (
    "its latest evidence, a lesson from a conversation, was not found again when the conversation was re-read "
    "at signal prompt version {version}; this returns it to revision {revision}"
)


class Reasons(NamedTuple):
    retire: str
    revert: str


KAI_DELETED = Reasons(RETIRE_REASON, REVERT_REASON)
KAI_CHANGED = Reasons(RETIRE_REASON_CHANGED, REVERT_REASON_CHANGED)


def superseded_reasons(prompt_version: int) -> Reasons:
    return Reasons(
        RETIRE_REASON_SUPERSEDED.format(version=prompt_version),
        REVERT_REASON_SUPERSEDED.replace("{version}", str(prompt_version)),
    )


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


def _propose_retire(conn: Connection, item: dict, signal: dict, reasons: Reasons) -> str | None:
    proposals = improvement_proposals_repo()
    if proposals.has_open_for_target(target_id=item["id"], action="retire", conn=conn, reader=MemoryReader.organisation()):
        return None
    payload = {
        "title": item["title"],
        "statement": item["statement"],
        "reason": reasons.retire,
        "domain_ids": list(item["domain_ids"]),
        "conflict_item_ids": [],
        "scope": "all",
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


def _propose_revert(conn: Connection, item: dict, revision: dict, signal: dict, reasons: Reasons) -> str | None:
    proposals = improvement_proposals_repo()
    if proposals.has_open_for_target(
        target_id=item["id"], action="update", evidence_kind=EVIDENCE_KIND_WITHDRAWAL, conn=conn, reader=MemoryReader.organisation()):
        return None
    payload = {
        "title": revision["title"],
        "statement": revision["statement"],
        "entities": list(revision.get("entities") or []),
        "scope": revision["scope"],
        "domain_ids": list(revision["domain_ids"]),
        "conflict_item_ids": [],
        "reason": reasons.revert.format(revision=revision["revision"]),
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


def _assess(conn: Connection, item_id: str, signal: dict, reasons: Reasons, out: dict[str, Any]) -> None:
    items = memory_items_repo()
    item = items.get(item_id, conn=conn, reader=MemoryReader.organisation())
    revisions = items.list_revisions(item_id, conn=conn, reader=MemoryReader.organisation())
    live = improvement_proposals_repo().with_live_evidence(
        [r["proposal_id"] for r in revisions if r["proposal_id"] is not None], conn=conn, reader=MemoryReader.organisation())
    supported = [r for r in revisions if r["proposal_id"] is None or r["proposal_id"] in live]
    if not supported:
        proposal_id = _propose_retire(conn, item, signal, reasons)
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
    proposal_id = _propose_revert(conn, item, supported[-1], signal, reasons)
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
                item_ids = items.active_ids_from_proposals(touched, conn=conn, reader=MemoryReader.organisation())
                statuses = items.lock_items(item_ids, conn=conn)
                for item_id in item_ids:
                    if statuses.get(item_id) == ITEM_ACTIVE:
                        _assess(conn, item_id, signal, KAI_CHANGED if changed else KAI_DELETED, found)
            out["withdrawn_evidence"] += len(touched)
            out["retire_proposals"].extend(found["retire_proposals"])
            out["update_proposals"].extend(found["update_proposals"])
            out["recheck_items"].extend(i for i in found["recheck_items"] if i not in out["recheck_items"])
    finally:
        out["checks"] = request_memory_checks(out["retire_proposals"] + out["update_proposals"])
        out["rechecks"] = request_item_rechecks(out["recheck_items"])
    return out


def _folded(text: str) -> str:
    return " ".join(text.split()).casefold()


def quoted_in(messages: Sequence[Message], *, min_chars: int) -> Callable[[dict], bool]:
    said = [(message.role, _folded(redact_contact_details(message.content or ""))) for message in messages]

    def still_quoted(evidence: dict) -> bool:
        quote = _folded(evidence.get("evidence_quote") or "")
        if len(quote) < min_chars:
            return False
        users_only = evidence.get("signal_kind") in USER_EVIDENCE_KINDS
        return any(quote in text for role, text in said if role == "user" or not users_only)

    return still_quoted


def keep_quoted_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(KEEP_QUOTED_SWITCH))


def earlier_captures_on() -> bool:
    from app.switches import switch_value

    return bool(switch_value(EARLIER_CAPTURES_SWITCH))


def _pair_superseded(
    superseded: Sequence[dict], current: Sequence[dict], *, subject_end: datetime | None = None
) -> tuple[dict[tuple[str, str], dict], set[tuple[str, str]]]:
    by_subject = {signal_key(row.get("signal_kind"), row.get("subject")): row for row in current}
    by_kind_and_statement = {
        (str(row.get("signal_kind") or ""), normalise_statement(row.get("statement"))): row for row in current
    }
    by_statement: dict[str, dict] = {}
    for row in current:
        by_statement.setdefault(normalise_statement(row.get("statement")), row)
    repoint: dict[tuple[str, str], dict] = {}
    unmatched: set[tuple[str, str]] = set()
    for old in superseded:
        key = (str(old.get("signal_kind") or ""), normalise_statement(old.get("statement")))
        same_state = subject_end is None or old.get("conversation_end") == subject_end
        match = (
            (by_subject.get(signal_key(old.get("signal_kind"), old.get("subject"))) if same_state else None)
            or by_kind_and_statement.get(key)
            or by_statement.get(key[1])
        )
        if match is not None:
            repoint.setdefault(key, match)
        else:
            unmatched.add(key)
    return repoint, unmatched - repoint.keys()


def reconcile_superseded(
    conn: Connection,
    superseded: Sequence[dict],
    current: Sequence[dict],
    *,
    source: str,
    thread_id: str,
    conversation_end: datetime,
    prompt_version: int,
    still_quoted: Callable[[dict], bool] | None = None,
    earlier_ends: bool = False,
) -> dict[str, Any]:
    proposals = improvement_proposals_repo()
    items = memory_items_repo()
    widened = {"earlier_ends": True} if earlier_ends else {}
    if still_quoted is not None:
        superseded = [
            *superseded,
            *proposals.kept_signal_evidence(
                source=source,
                thread_id=thread_id,
                conversation_end=conversation_end,
                conn=conn,
                reader=MemoryReader.organisation(),
                **widened,
            ),
        ]
    repoint, withdraw = _pair_superseded(
        superseded, current, subject_end=conversation_end if earlier_ends else None
    )
    subjects: dict[tuple[str, str], str | None] = {}
    for old in superseded:
        subjects.setdefault(
            (str(old.get("signal_kind") or ""), normalise_statement(old.get("statement"))), old.get("subject")
        )
    changed = proposals.supersede_signal_evidence(
        source=source,
        thread_id=thread_id,
        conversation_end=conversation_end,
        repoint=repoint,
        withdraw=withdraw,
        conn=conn,
        keep=still_quoted,
        subjects=subjects,
        **({"earlier_ends": True, "restore_from": current} if earlier_ends else {}),
    )
    out: dict[str, Any] = {
        "source": source,
        "thread_id": thread_id,
        "prompt_version": prompt_version,
        "repointed": changed["repointed"],
        "withdrawn": changed["withdrawn"],
        "kept": changed["kept"],
        "restored": changed.get("restored", []),
        "retire_proposals": [],
        "update_proposals": [],
        "recheck_items": [],
    }
    reasons = superseded_reasons(prompt_version)
    by_proposal: dict[str, dict] = {}
    for row in changed["withdrawn"]:
        by_proposal.setdefault(row["proposal_id"], row)
    for proposal_id, row in sorted(by_proposal.items()):
        item_ids = items.active_ids_from_proposals([proposal_id], conn=conn, reader=MemoryReader.organisation())
        statuses = items.lock_items(item_ids, conn=conn)
        for item_id in item_ids:
            if statuses.get(item_id) == ITEM_ACTIVE:
                _assess(conn, item_id, row, reasons, out)
    return out


def finish_superseded(result: dict[str, Any]) -> dict[str, Any]:
    proposals: dict[str, dict[str, int]] = {}
    for outcome in ("withdrawn", "repointed"):
        for row in result[outcome]:
            counts = proposals.setdefault(row["proposal_id"], {"withdrawn": 0, "repointed": 0})
            counts[outcome] += 1
    for row in result.get("restored", ()):
        counts = proposals.setdefault(row["proposal_id"], {"withdrawn": 0, "repointed": 0})
        counts["restored"] = counts.get("restored", 0) + 1
    kept: dict[str, int] = {}
    for row in result.get("kept", ()):
        kept[row["proposal_id"]] = kept.get(row["proposal_id"], 0) + 1
    return {
        "proposals": proposals,
        "kept": kept,
        "withdrawn_evidence": len(result["withdrawn"]),
        "repointed_evidence": len(result["repointed"]),
        "kept_evidence": len(result.get("kept", ())),
        "retire_proposals": result["retire_proposals"],
        "update_proposals": result["update_proposals"],
        "checks": request_memory_checks(result["retire_proposals"] + result["update_proposals"]),
        "rechecks": request_item_rechecks(result["recheck_items"]),
    }
