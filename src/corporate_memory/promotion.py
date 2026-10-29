from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.exc import IntegrityError

from connectors.llm.base import StructuredExtractor
from src.corporate_memory.explicit_capture import prepare_statement
from src.corporate_memory.promotion_prompt import SCHEMA, SCHEMA_NAME, promotion_prompt, promotion_system
from src.corporate_memory.scope import KIND_AGENT, KIND_AGENT_USER, KIND_USER, MemoryReader, Scope
from src.corporate_memory.scope_moves import MEMORY_NOT_SHAREABLE, ScopeMovePermit, ScopeMoveRefused
from src.corporate_memory.signal_pass import MAX_STATEMENT_CHARS, unsupported_numbers
from src.observability.llm_context import llm_context
from src.repositories.memory_item_links_pg import (
    PROMOTION_SOURCE,
    STATUS_APPLIED,
    STATUS_NOT_APPLIED,
    STATUS_SUBMITTED,
    STATUS_WITHDRAWN,
    Outcome,
    new_link_id,
    promotion_thread,
)
from src.repositories.memory_signals_pg import ORIGIN_EXPLICIT_CAPTURE, DirectCapReached

logger = logging.getLogger(__name__)

PROMOTION_PENDING = "promotion_pending"
PROMOTION_SETTLED = "promotion_settled"
PROMOTION_NOT_SUBMITTED = "promotion_not_submitted"
STATEMENT_TOO_LONG = "statement_too_long"
EMPTY_STATEMENT = "empty_content"
MEMORY_NOT_ACTIVE = "memory_not_active"
MEMORY_RATE_LIMITED = "memory_rate_limited"
DRAFT_TIMEOUT_S = 30.0
MAX_DRAFT_TOKENS = 400
SETTLE_PAGE = 200
WITHDRAWN_DECISION = "withdrawn"
WITHDRAWN_NOTE = "Withdrawn by the person who suggested it."


@dataclass(frozen=True)
class Draft:
    statement: str | None
    reason: str | None


def may_promote(note: Mapping[str, Any], actor_user_id: str) -> bool:
    try:
        scope = Scope.parse(str(note.get("scope") or ""))
    except ValueError:
        return False
    if scope.kind == KIND_AGENT:
        return True
    if scope.kind in (KIND_USER, KIND_AGENT_USER):
        return scope.user_id == actor_user_id
    return False


def check_promotable(note: Mapping[str, Any], actor_user_id: str) -> None:
    if not may_promote(note, actor_user_id):
        raise ScopeMoveRefused(409, MEMORY_NOT_SHAREABLE)
    if note.get("status") != "active":
        raise ScopeMoveRefused(409, MEMORY_NOT_ACTIVE)


def check_draftable(note: Mapping[str, Any], actor_user_id: str) -> None:
    if not may_promote(note, actor_user_id):
        raise ScopeMoveRefused(409, MEMORY_NOT_SHAREABLE)
    if note.get("status") not in ("active", "pending"):
        raise ScopeMoveRefused(409, MEMORY_NOT_ACTIVE)
    from src.corporate_memory.explicit_capture import INVALID_ORGANIZATION_NOTE, not_suggestable

    if note.get("status") == "pending" and not_suggestable(note):
        raise ScopeMoveRefused(400, INVALID_ORGANIZATION_NOTE)


def _agent_of(note: Mapping[str, Any]) -> str | None:
    scope = Scope.parse(str(note["scope"]))
    return scope.agent_id if scope.kind in (KIND_AGENT, KIND_AGENT_USER) else None


def submit(
    permit: ScopeMovePermit, note: Mapping[str, Any], statement: str, *, actor_user_id: str, writes_per_hour: int
) -> dict[str, Any]:
    from src.corporate_memory.explicit_capture import _enqueue
    from src.repositories import memory_item_links_repo, memory_items_repo, memory_signals_repo

    prepared = prepare_statement(statement)
    if not prepared.statement:
        raise ScopeMoveRefused(400, EMPTY_STATEMENT)
    if len(prepared.statement) > MAX_STATEMENT_CHARS:
        raise ScopeMoveRefused(413, STATEMENT_TOO_LONG)
    signals = memory_signals_repo()
    since = datetime.now(UTC) - timedelta(hours=1)
    link_id = new_link_id()
    try:
        with memory_items_repo().transaction() as conn:
            signals.hold_direct_cap(
                origin=ORIGIN_EXPLICIT_CAPTURE, user_id=actor_user_id, since=since, cap=writes_per_hour, conn=conn
            )
            memory_item_links_repo().claim_note(permit, conn=conn)
            signal = signals.record_promotion(
                link_id=link_id,
                user_id=actor_user_id,
                subject=prepared.subject,
                statement=prepared.statement,
                pii_findings=prepared.pii_findings,
                agent_id=_agent_of(note),
                conn=conn,
            )
            link = memory_item_links_repo().create(link_id, permit=permit, signal_id=signal["id"], conn=conn)
            _carry_file_dependencies(str(note["id"]), promotion_thread(link_id), conn)
    except DirectCapReached as exc:
        raise ScopeMoveRefused(429, MEMORY_RATE_LIMITED) from exc
    except IntegrityError as exc:
        raise ScopeMoveRefused(409, PROMOTION_PENDING) from exc
    _enqueue()
    return {"link": link, "statement_length": len(prepared.statement)}


def _carry_file_dependencies(note_id: str, thread_id: str, conn: Any) -> None:
    from src.sharepoint_access.dependencies import SubjectKind, files_for, record

    note_files = files_for(SubjectKind.AGENT_MEMORY, [note_id])
    if not note_files.unknown:
        record(SubjectKind.AGENT_MEMORY, thread_id, note_files.files, conn=conn)


def _close_unsupported(proposal_ids: Sequence[str], conn: Any) -> None:
    from src.repositories import improvement_proposals_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES, STATUS_REJECTED

    proposals = improvement_proposals_repo()
    held = list(dict.fromkeys(proposal_ids))
    supported = proposals.with_live_evidence(held, conn=conn, reader=MemoryReader.organisation())
    for proposal_id in sorted(set(held) - supported):
        proposal = proposals.lock(proposal_id, conn=conn)
        if proposal is None or proposal["status"] not in OPEN_STATUSES:
            continue
        proposals.mark_decided(
            proposal_id,
            status=STATUS_REJECTED,
            decided_by=None,
            note=WITHDRAWN_NOTE,
            policy_decision=WITHDRAWN_DECISION,
            payload=proposal.get("payload") or {},
            directive_findings=list(proposal.get("directive_findings") or []),
            conn=conn,
        )


def _retract(thread_id: str, signal_id: str | None, conn: Any) -> list[str]:
    from src.repositories import improvement_proposals_repo, memory_signals_repo

    touched = improvement_proposals_repo().withdraw_evidence_rows(
        source=PROMOTION_SOURCE, thread_id=thread_id, conn=conn
    )
    if signal_id is not None:
        memory_signals_repo().withdraw_signal(signal_id, conn=conn)
    return touched


def _decided(holders: Sequence[Mapping[str, Any]]) -> bool:
    return settle_link({"withdrawn_at": None, "consumed_at": None}, holders, max_attempts=1) is not None


def withdraw(note: Mapping[str, Any], *, reader: MemoryReader) -> None:
    from src.repositories import memory_item_links_repo, memory_items_repo, memory_signals_repo

    settle_promotions_quietly()
    links = memory_item_links_repo()
    try:
        with memory_items_repo().transaction() as conn:
            link = links.lock_submitted(str(note["id"]), conn=conn)
            if link is None:
                latest = links.latest_for_items([str(note["id"])], reader=reader).get(str(note["id"]))
                settled = latest is not None and latest["status"] in (STATUS_APPLIED, STATUS_NOT_APPLIED)
                raise ScopeMoveRefused(409, PROMOTION_SETTLED if settled else PROMOTION_NOT_SUBMITTED)
            memory_signals_repo().lock_signal(str(link["signal_id"]), conn=conn)
            if _decided(links.lock_holders(str(link["id"]), conn=conn)):
                raise ScopeMoveRefused(409, PROMOTION_SETTLED)
            touched = _retract(promotion_thread(str(link["id"])), str(link["signal_id"]), conn)
            _close_unsupported(touched, conn)
    except ScopeMoveRefused as exc:
        if exc.code == PROMOTION_SETTLED:
            settle_promotions_quietly()
        raise


def retract_undecided(note_ids: Sequence[str], conn: Any) -> None:
    from src.repositories import memory_item_links_repo, memory_signals_repo

    links = memory_item_links_repo()
    submitted = links.lock_submitted_for(note_ids, conn=conn)
    for link in submitted:
        memory_signals_repo().lock_signal(str(link["signal_id"]), conn=conn)
    for link in submitted:
        if _decided(links.lock_holders(str(link["id"]), conn=conn)):
            continue
        touched = _retract(promotion_thread(str(link["id"])), str(link["signal_id"]), conn)
        _close_unsupported(touched, conn)


def erase_promotions_of(user_id: str) -> int:
    from src.repositories import improvement_proposals_repo, memory_items_repo, memory_signals_repo

    signals = memory_signals_repo()
    threads = signals.promotion_threads_of(user_id)
    with memory_items_repo().transaction() as conn:
        touched = [proposal_id for _, thread_id in threads for proposal_id in _retract(thread_id, None, conn)]
        _close_unsupported(touched, conn)
    improvement_proposals_repo().delete_evidence_for_threads(threads)
    return signals.delete_threads(threads)


def _given_up(signal: Mapping[str, Any], max_attempts: int) -> bool:
    claimed = signal.get("claimed_until")
    return int(signal.get("attempts") or 0) >= max_attempts and (claimed is None or claimed <= datetime.now(UTC))


def settle_link(
    signal: Mapping[str, Any] | None, holders: Sequence[Mapping[str, Any]], *, max_attempts: int
) -> Outcome | None:
    from src.corporate_memory.retarget import RETARGETED
    from src.corporate_memory.source_gap_promotion import PROMOTED
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES, STATUS_REJECTED

    if signal is None or signal.get("withdrawn_at") is not None:
        return Outcome(STATUS_WITHDRAWN)
    moved = [
        h for h in holders if h["status"] == STATUS_REJECTED and h.get("policy_decision") in (RETARGETED, PROMOTED)
    ]
    live = [h for h in holders if h not in moved]
    if any(h["status"] in OPEN_STATUSES for h in live):
        return None
    applied = [h for h in live if h["status"] == STATUS_APPLIED]
    if applied:
        holder = max(applied, key=lambda h: (h.get("decided_at") or datetime.min.replace(tzinfo=UTC), h["id"]))
        return Outcome(
            STATUS_APPLIED,
            target_kind=holder.get("target_kind"),
            target_action=holder.get("action"),
            target_ref=holder.get("target_id") or holder.get("created_item_id"),
        )
    if any(h["status"] == STATUS_REJECTED for h in live):
        return Outcome(STATUS_NOT_APPLIED)
    if moved:
        return None
    if signal.get("consumed_at") is not None or _given_up(signal, max_attempts):
        return Outcome(STATUS_NOT_APPLIED)
    return None


def settle_promotions() -> int:
    from src.corporate_memory.improvement_agent import DIRECT_MAX_ATTEMPTS
    from src.repositories import memory_item_links_repo

    links = memory_item_links_repo()
    after = None
    settled = 0
    while True:
        result = links.reconcile(
            after=after,
            limit=SETTLE_PAGE,
            settle=lambda signal, holders: settle_link(signal, holders, max_attempts=DIRECT_MAX_ATTEMPTS),
        )
        settled += result.settled
        if result.scanned < SETTLE_PAGE:
            return settled
        after = result.cursor


def settle_promotions_quietly() -> None:
    try:
        settle_promotions()
    except Exception:
        logger.warning("memory promotion: settling outcomes failed; the next run retries", exc_info=True)


def promotion_state(links: Mapping[str, Mapping[str, Any]], note_id: str) -> dict[str, Any] | None:
    link = links.get(note_id)
    if link is None or link["status"] == STATUS_WITHDRAWN:
        return None
    mark = None
    if link["status"] == STATUS_APPLIED:
        corrected = link.get("target_action") == "retire" or link.get("target_kind") not in (None, "memory")
        mark = "led_to_correction" if corrected else "shared"
    return {"status": link["status"], "target_kind": link.get("target_kind"), "mark": mark}


def submitted(links: Mapping[str, Mapping[str, Any]], note_id: str) -> bool:
    link = links.get(note_id)
    return link is not None and link["status"] == STATUS_SUBMITTED


def _draft_extractor() -> StructuredExtractor | None:
    from src.corporate_memory.llm_client import build_memory_extractor

    try:
        return build_memory_extractor()
    except Exception:
        logger.warning("memory promotion: no model for the draft", exc_info=True)
        return None


def draft_statement(note_text: str, *, note_id: str, extractor: StructuredExtractor | None = None) -> Draft:
    model = extractor if extractor is not None else _draft_extractor()
    if model is None:
        return Draft(None, "no_model")
    try:
        with llm_context(workload="corporate_memory", purpose="personal_promotion_draft", subject_id=f"promotion/{note_id}"):
            payload = model.extract_json(
                prompt=promotion_prompt(note_text),
                max_tokens=MAX_DRAFT_TOKENS,
                json_schema=SCHEMA,
                schema_name=SCHEMA_NAME,
                system=promotion_system(),
                timeout_s=DRAFT_TIMEOUT_S,
            )
    except Exception:
        logger.warning("memory promotion: the draft failed for %s", note_id, exc_info=True)
        return Draft(None, "model_failed")
    raw = payload.get("statement") if isinstance(payload, dict) else None
    statement = prepare_statement(str(raw or "")).statement
    if not statement:
        return Draft(None, "nothing_to_share")
    if len(statement) > MAX_STATEMENT_CHARS:
        return Draft(None, "too_long")
    if unsupported_numbers(statement, note_text):
        return Draft(None, "unsupported_number")
    return Draft(statement, None)
