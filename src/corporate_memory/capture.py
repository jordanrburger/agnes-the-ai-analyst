from __future__ import annotations

from src.observability.brain_step import Step, brain_step
from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.usage import ANALYST_SOURCE, CHAT_SOURCE

import logging
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from sqlalchemy.engine import Connection

from app.instance_config import get_memory_config, memory_keep_quoted_min_chars
from connectors.llm.base import StructuredExtractor
from src.audit_helpers import log_safe
from src.corporate_memory.agent_capture import capturing_agent, route_agent
from src.corporate_memory.personal_capture import (
    NEAR_DUPLICATE_SCORE,
    content_hash,
    personal_owner,
    route_personal,
    same_numbers,
)
from src.corporate_memory.personal_signal_pass import run_personal_signal_pass
from src.corporate_memory.retrieval import tokens
from src.corporate_memory.signal_pass import (
    MemorySignalDraft,
    SignalDrop,
    draft_or_drop,
    missing_knowledge_draft,
)
from src.corporate_memory.signal_routing import OUTCOME_STORED, dropped, route_signal
from src.corporate_memory.withdrawal import (
    KEPT_REASON,
    finish_superseded,
    quoted_in,
    reconcile_superseded,
)
from src.db_transient import is_transient_db_error
from src.repositories import client_sessions_repo, memory_signals_repo
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import Facets
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.record import PERSONAL_SIGNALS_PROMPT_VERSION, SIGNALS_PROMPT_VERSION, ConversationRecord
from src.session_analysis.signals import (
    EXCERPTABLE_KINDS,
    MAX_PERSONAL_SIGNALS,
    PERSONAL_KIND,
    KnowledgeSignalRef,
    parse_knowledge_signals,
)

logger = logging.getLogger(__name__)

MIN_SIGNAL_CALL_SECONDS = 5.0
MAX_CAPTURE_ATTEMPTS = 3

UNCAPTURED_GRACE = timedelta(minutes=30)

MAX_PERSONAL_NOTES = 6

FACET_VERSIONS = (SIGNALS_PROMPT_VERSION, PERSONAL_SIGNALS_PROMPT_VERSION)

PERSONAL_AUDIENCE = "personal_audience"


class CaptureStatus(StrEnum):
    OFF = "off"
    STORED = "stored"
    STALE = "stale"
    PENDING = "pending"
    ABANDONED = "abandoned"


def _entry(ref: KnowledgeSignalRef, outcome: str, *, personal: bool = False) -> dict[str, Any]:
    if personal:
        return {"kind": ref.kind, "outcome": outcome}
    return {**ref.to_dict(), "outcome": outcome}


@dataclass
class Dispatch:
    organisation: list[MemorySignalDraft] = field(default_factory=list)
    lessons: list[MemorySignalDraft] = field(default_factory=list)
    personal: list[MemorySignalDraft] = field(default_factory=list)
    ledger: list[dict[str, Any]] = field(default_factory=list)
    offers: list[tuple[KnowledgeSignalRef, int]] = field(default_factory=list)
    skipped: int = 0
    failed: int = 0


def _remaining(deadline: float | None) -> float | None:
    return None if deadline is None else deadline - time.monotonic()


def _offer_personal(
    dispatch: Dispatch,
    record: ConversationRecord,
    ref: KnowledgeSignalRef,
    ordinal: int,
    extractor: StructuredExtractor,
    deadline: float | None,
    owner: str | None,
) -> None:
    if owner is None or len(dispatch.personal) >= MAX_PERSONAL_NOTES:
        return
    remaining = _remaining(deadline)
    if remaining is not None and remaining < MIN_SIGNAL_CALL_SECONDS:
        logger.info("personal-capture: budget spent before %s/%s#%d", record.source, record.thread_id, ordinal)
        return
    try:
        drafts = run_personal_signal_pass(
            record, replace(ref, kind=PERSONAL_KIND), ordinal, extractor, owner_user_id=owner, timeout_s=remaining
        )
    except Exception:
        logger.warning(
            "personal-capture: personal pass failed for %s/%s#%d; the proposal is dropped",
            record.source,
            record.thread_id,
            ordinal,
            exc_info=True,
        )
        return
    for draft in drafts:
        _keep_personal(dispatch.personal, draft, record)


def _words(statement: str) -> set[str]:
    return {word for word in tokens(statement) if word != "user" and not word.isdigit()}


def _same_fact(left: str, right: str) -> bool:
    a, b = _words(left), _words(right)
    return bool(a and b) and len(a & b) / len(a | b) >= NEAR_DUPLICATE_SCORE


def _said_at(record: ConversationRecord, quote: str) -> int:
    wanted = " ".join(quote.split())
    return max(
        (
            index
            for index, message in enumerate(record.messages)
            if message.role == "user"
            and not message.by_other_person
            and not message.by_agent
            and wanted in " ".join(message.content.split())
        ),
        default=-1,
    )


def _keep_personal(kept: list[MemorySignalDraft], draft: MemorySignalDraft, record: ConversationRecord) -> None:
    for index, other in enumerate(kept):
        if _same_fact(draft.statement, other.statement):
            if same_numbers(draft.statement, other.statement):
                wins = len(tokens(draft.statement)) > len(tokens(other.statement))
            else:
                wins = _said_at(record, draft.evidence_quote) > _said_at(record, other.evidence_quote)
            if wins:
                kept[index] = draft
            return
    if len(kept) < MAX_PERSONAL_NOTES:
        kept.append(draft)


def _place(
    dispatch: Dispatch,
    record: ConversationRecord,
    ref: KnowledgeSignalRef,
    ordinal: int,
    draft: MemorySignalDraft,
    owner: str | None,
    agent: dict | None,
) -> None:
    destinations = route_signal(draft, owner=owner, agent=agent)
    if "dropped" in destinations or "personal_note" in destinations:
        logger.info(
            "memory-signals: %s/%s#%d is personal, not the organisation's", record.source, record.thread_id, ordinal
        )
        dispatch.ledger.append(_entry(ref, dropped(PERSONAL_AUDIENCE), personal=True))
        if "personal_note" in destinations:
            dispatch.offers.append((ref, ordinal))
        return
    if agent is not None:
        draft = replace(draft, agent_id=agent["id"])
    dispatch.organisation.append(draft)
    if "agent_lesson" in destinations:
        dispatch.lessons.append(draft)
    dispatch.ledger.append(_entry(ref, OUTCOME_STORED))


def _dispatch(
    record: ConversationRecord,
    refs: Sequence[KnowledgeSignalRef],
    extractor: StructuredExtractor,
    deadline: float | None,
    owner: str | None,
    agent: dict | None,
) -> Dispatch:
    dispatch = Dispatch()
    for ordinal, ref in enumerate(refs):
        if ref.kind == PERSONAL_KIND:
            dispatch.offers.append((ref, ordinal))
            continue
        if ref.kind not in EXCERPTABLE_KINDS:
            _place(dispatch, record, ref, ordinal, missing_knowledge_draft(ref, ordinal), owner, agent)
            continue
        remaining = _remaining(deadline)
        if remaining is not None and remaining < MIN_SIGNAL_CALL_SECONDS:
            logger.info("memory-signals: budget spent before %s/%s#%d", record.source, record.thread_id, ordinal)
            dispatch.skipped += 1
            continue
        try:
            outcome = draft_or_drop(
                record,
                ref,
                ordinal,
                extractor,
                timeout_s=remaining,
                other_subjects=[
                    other.subject for other in refs if other is not ref and other.kind in EXCERPTABLE_KINDS
                ],
            )
        except Exception:
            logger.warning(
                "memory-signals: signal pass failed for %s/%s#%d",
                record.source,
                record.thread_id,
                ordinal,
                exc_info=True,
            )
            dispatch.failed += 1
            continue
        if isinstance(outcome, SignalDrop):
            logger.info(
                "memory-signals: dropped %s/%s#%d (%s, %s)",
                record.source,
                record.thread_id,
                ordinal,
                ref.kind,
                outcome.reason,
            )
            dispatch.ledger.append(_entry(ref, dropped(outcome.reason)))
            continue
        _place(dispatch, record, ref, ordinal, outcome, owner, agent)
    if not (dispatch.skipped or dispatch.failed):
        direct_first = sorted(dispatch.offers, key=lambda offer: offer[0].kind != PERSONAL_KIND)
        for ref, ordinal in direct_first[:MAX_PERSONAL_SIGNALS]:
            _offer_personal(dispatch, record, ref, ordinal, extractor, deadline, owner)
    return dispatch


def _personal_owner_or_none(record: ConversationRecord, arrived_at: datetime | None) -> str | None:
    try:
        return personal_owner(record, arrived_at=arrived_at)
    except Exception:
        logger.exception("personal-capture: owner lookup failed for %s/%s", record.source, record.thread_id)
        return None


def _capturing_agent_or_none(record: ConversationRecord, arrived_at: datetime | None) -> dict | None:
    try:
        return capturing_agent(record, arrived_at=arrived_at)
    except Exception:
        logger.exception("agent-capture: agent lookup failed for %s/%s", record.source, record.thread_id)
        return None


def _repo(repo_factory: Callable[[], Any] | None) -> Any:
    if get_memory_config() is None:
        return None
    try:
        return (repo_factory or memory_signals_repo)()
    except RequiresPostgresBackend:
        return None


def analyst_mark_held(record: ConversationRecord) -> AbstractContextManager[bool]:
    if record.source != ANALYST_SOURCE or not record.user_id:
        return nullcontext(False)
    try:
        sessions = client_sessions_repo()
    except RequiresPostgresBackend:
        return nullcontext(False)
    return sessions.private_mark_held(record.thread_id, record.user_id)


class ReconcileFailed(Exception):
    pass


def store_signals(
    repo: Any,
    *,
    source: str,
    thread_id: str,
    conversation_end: datetime | None,
    prompt_version: int,
    rows: list[dict[str, Any]],
    knowledge_signals: list[dict[str, Any]] | None = None,
    agent_rows: Sequence[dict[str, Any]] = (),
    recapture: bool = False,
    still_quoted: Callable[[dict], bool],
) -> bool:
    superseded: list[dict[str, Any]] = []

    def reconcile(conn: Connection, old: list[dict[str, Any]], new: list[dict[str, Any]]) -> None:
        if conversation_end is None:
            return
        try:
            result = reconcile_superseded(
                conn,
                old,
                new,
                source=source,
                thread_id=thread_id,
                conversation_end=conversation_end,
                prompt_version=prompt_version,
                still_quoted=still_quoted,
            )
        except Exception as exc:
            raise ReconcileFailed(f"{source}/{thread_id}") from exc
        superseded.append(result)

    stored = repo.replace_for_conversation(
        source=source,
        thread_id=thread_id,
        conversation_end=conversation_end,
        prompt_version=prompt_version,
        rows=rows,
        on_superseded=reconcile,
        knowledge_signals=knowledge_signals,
        agent_rows=agent_rows,
        **({"same_end_recapture": True} if recapture else {}),
        reconcile_without_superseded=True,
    )
    for result in superseded:
        outcome = finish_superseded(result)
        for proposal_id, counts in sorted(outcome["proposals"].items()):
            log_safe(
                user_id=None,
                action="memory.evidence_superseded",
                resource=f"improvement_proposal:{proposal_id}",
                params={
                    "source": source,
                    "thread_id": thread_id,
                    "prompt_version": prompt_version,
                    **counts,
                },
                result="success",
                client_kind="system",
            )
        for proposal_id, kept in sorted(outcome["kept"].items()):
            log_safe(
                user_id=None,
                action="memory.evidence_kept",
                resource=f"improvement_proposal:{proposal_id}",
                params={
                    "source": source,
                    "thread_id": thread_id,
                    "prompt_version": prompt_version,
                    "kept": kept,
                    "reason": KEPT_REASON,
                },
                result="success",
                client_kind="system",
            )
        if outcome["withdrawn_evidence"] or outcome["repointed_evidence"] or outcome["kept_evidence"]:
            logger.info(
                "memory-signals: re-read of %s/%s at v%d withdrew %d, re-pointed %d and kept %d evidence rows",
                source,
                thread_id,
                prompt_version,
                outcome["withdrawn_evidence"],
                outcome["repointed_evidence"],
                outcome["kept_evidence"],
            )
    return stored


def capture_signals(
    record: ConversationRecord,
    refs: Sequence[KnowledgeSignalRef],
    extractor: StructuredExtractor,
    *,
    prompt_version: int,
    model: str,
    arrived_at: datetime | None = None,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
    recapture: bool = False,
) -> CaptureStatus:
    repo = _repo(repo_factory)
    if repo is None:
        return CaptureStatus.OFF
    owner = _personal_owner_or_none(record, arrived_at)
    keep = not recapture and _keeps_unchanged_capture(repo, record, prompt_version)
    if keep and owner is None:
        logger.info(
            "memory-signals: %s/%s is captured at v%d for this end; keeping its signals",
            record.source,
            record.thread_id,
            prompt_version,
        )
        return CaptureStatus.STALE
    agent = None if keep else _capturing_agent_or_none(record, arrived_at)
    dispatch = _dispatch(record, refs, extractor, deadline, owner, agent)
    if dispatch.skipped or dispatch.failed:
        return _record_incomplete(repo, record, refs, prompt_version, skipped=dispatch.skipped, failed=dispatch.failed)
    row_model = extractor_model(extractor) or model
    if keep:
        if owner is not None:
            _store_personal(repo, record, dispatch.personal, owner, prompt_version, row_model)
        return CaptureStatus.STALE
    try:
        with analyst_mark_held(record) as private:
            if private:
                logger.info("memory-signals: %s/%s is private, storing nothing", record.source, record.thread_id)
                return CaptureStatus.STALE
            stored = store_signals(
                repo,
                source=record.source,
                thread_id=record.thread_id,
                conversation_end=record.conversation_end,
                prompt_version=prompt_version,
                rows=[draft.to_row(record, model=row_model) for draft in dispatch.organisation],
                knowledge_signals=dispatch.ledger,
                agent_rows=[
                    {**draft.to_row(record, model=row_model), "content_hash": content_hash(draft.statement)}
                    for draft in dispatch.lessons
                ],
                recapture=recapture,
                still_quoted=quoted_in(record.messages, min_chars=memory_keep_quoted_min_chars()),
            )
    except Exception as exc:
        logger.exception("memory-signals: could not store the signals of %s/%s", record.source, record.thread_id)
        return _record_incomplete(
            repo, record, refs, prompt_version, skipped=0, failed=max(len(refs), 1), transient=_transient(exc)
        )
    if stored and agent is not None and dispatch.lessons:
        try:
            logger.info("agent-capture: %s %s", agent["id"], route_agent(agent["id"]))
        except Exception:
            logger.exception(
                "agent-capture: routing failed for %s/%s; the next improvement run routes it",
                record.source,
                record.thread_id,
            )
    if stored and owner is not None:
        _store_personal(repo, record, dispatch.personal, owner, prompt_version, row_model)
    return CaptureStatus.STORED if stored else CaptureStatus.STALE


def _keeps_unchanged_capture(repo: Any, record: ConversationRecord, prompt_version: int) -> bool:
    if record.conversation_end is None or record.source != CHAT_SOURCE:
        return False
    return bool(
        repo.captured_at_end(
            source=record.source,
            thread_id=record.thread_id,
            prompt_version=prompt_version,
            conversation_end=record.conversation_end,
            reader=MemoryReader.organisation(),
        )
    )


def _transient(exc: BaseException | None) -> bool:
    seen: set[int] = set()
    while exc is not None and id(exc) not in seen:
        if is_transient_db_error(exc):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def _store_personal(
    repo: Any,
    record: ConversationRecord,
    personal: list[MemorySignalDraft],
    owner: str,
    prompt_version: int,
    model: str,
) -> None:
    try:
        if personal:
            with analyst_mark_held(record) as private:
                if private:
                    return
                repo.record_personal_signals(
                    source=record.source,
                    thread_id=record.thread_id,
                    conversation_end=record.conversation_end,
                    prompt_version=prompt_version,
                    rows=[
                        {**draft.to_row(record, model=model), "content_hash": content_hash(draft.statement)}
                        for draft in personal
                    ],
                )
    except Exception:
        logger.exception("personal-capture: storing failed for %s/%s", record.source, record.thread_id)
        return
    try:
        logger.info("personal-capture: %s %s", owner, route_personal(owner))
    except Exception:
        logger.exception("personal-capture: routing failed for %s/%s", record.source, record.thread_id)


def _record_incomplete(
    repo: Any,
    record: ConversationRecord,
    refs: Sequence[KnowledgeSignalRef],
    prompt_version: int,
    *,
    skipped: int,
    failed: int,
    transient: bool = False,
) -> CaptureStatus:
    with analyst_mark_held(record) as private:
        if private:
            return CaptureStatus.STALE
        status = repo.record_incomplete(
            source=record.source,
            thread_id=record.thread_id,
            conversation_end=record.conversation_end,
            prompt_version=prompt_version,
            knowledge_signals=[ref.to_dict() for ref in refs if ref.kind != PERSONAL_KIND],
            max_attempts=MAX_CAPTURE_ATTEMPTS,
            count_attempt=failed > 0 and not transient,
        )
    logger.warning(
        "memory-signals: degraded run for %s/%s (%d skipped, %d failed%s); keeping the previously stored set, "
        "capture is %s",
        record.source,
        record.thread_id,
        skipped,
        failed,
        ", transient, no attempt counted" if transient else "",
        status or "superseded",
    )
    return CaptureStatus.STALE if status is None else CaptureStatus(status)


def _capture_step(result: CaptureStatus, facets: Facets, *args: Any, **kwargs: Any) -> Step:
    return Step(
        decision=str(result),
        subject_ids=[facets.record.thread_id],
        counts={"signals": len(facets.knowledge_signals or [])},
    )


@brain_step("capture", _capture_step)
def capture_memory_signals(
    facets: Facets,
    extractor: StructuredExtractor,
    *,
    model: str,
    arrived_at: datetime | None = None,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
) -> CaptureStatus:
    if facets.prompt_version not in FACET_VERSIONS:
        return CaptureStatus.OFF
    return capture_signals(
        facets.record,
        facets.knowledge_signals,
        extractor,
        prompt_version=SIGNALS_PROMPT_VERSION,
        model=model,
        arrived_at=arrived_at,
        deadline=deadline,
        repo_factory=repo_factory,
    )


def pending_captures(
    source: str,
    thread_ids: Sequence[str],
    *,
    repo_factory: Callable[[], Any] | None = None,
) -> dict[str, tuple[datetime | None, list[dict[str, Any]]]]:
    repo = _repo(repo_factory)
    if repo is None or not thread_ids:
        return {}
    found = repo.pending_captures(
        source=source,
        prompt_version=SIGNALS_PROMPT_VERSION,
        thread_ids=list(thread_ids),
        reader=MemoryReader.organisation(),
    )
    found.update(
        {
            row["thread_id"]: (row["conversation_end"], row["knowledge_signals"])
            for row in repo.uncaptured_facets(
                source=source,
                prompt_version=SIGNALS_PROMPT_VERSION,
                facet_versions=FACET_VERSIONS,
                limit=len(thread_ids),
                thread_ids=list(thread_ids),
                reader=MemoryReader.organisation(),
            )
        }
    )
    return found


def due_captures(source: str, *, limit: int, repo_factory: Callable[[], Any] | None = None) -> list[dict[str, Any]]:
    repo = _repo(repo_factory)
    if repo is None:
        return []
    due = {
        row["thread_id"]: row
        for row in repo.pending_captures_due(
            source=source, prompt_version=SIGNALS_PROMPT_VERSION, limit=limit, reader=MemoryReader.organisation()
        )
    }
    if len(due) < limit:
        uncaptured = repo.uncaptured_facets(
            source=source,
            prompt_version=SIGNALS_PROMPT_VERSION,
            facet_versions=FACET_VERSIONS,
            limit=limit,
            older_than=UNCAPTURED_GRACE,
            reader=MemoryReader.organisation(),
        )
        for row in uncaptured:
            if row["thread_id"] in due or len(due) < limit:
                due[row["thread_id"]] = row
    return list(due.values())


def defer_capture(source: str, thread_id: str, *, repo_factory: Callable[[], Any] | None = None) -> None:
    repo = _repo(repo_factory)
    if repo is not None:
        repo.defer(source=source, thread_id=thread_id, prompt_version=SIGNALS_PROMPT_VERSION)


def unreadable_capture(
    source: str,
    thread_id: str,
    conversation_end: datetime | None,
    stored_refs: list[dict[str, Any]],
    *,
    repo_factory: Callable[[], Any] | None = None,
) -> CaptureStatus:
    repo = _repo(repo_factory)
    if repo is None:
        return CaptureStatus.OFF
    status = repo.record_incomplete(
        source=source,
        thread_id=thread_id,
        conversation_end=conversation_end,
        prompt_version=SIGNALS_PROMPT_VERSION,
        knowledge_signals=stored_refs,
        max_attempts=MAX_CAPTURE_ATTEMPTS,
        count_attempt=True,
    )
    logger.warning("memory-signals: conversation %s/%s can no longer be read; capture is %s", source, thread_id, status)
    return CaptureStatus.STALE if status is None else CaptureStatus(status)


def retry_capture(
    record: ConversationRecord,
    stored_refs: list[dict[str, Any]],
    extractor: StructuredExtractor,
    *,
    model: str,
    arrived_at: datetime | None = None,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
    recapture: bool = False,
) -> CaptureStatus:
    return capture_signals(
        record,
        parse_knowledge_signals(stored_refs, message_count=len(record.messages)),
        extractor,
        prompt_version=SIGNALS_PROMPT_VERSION,
        model=model,
        arrived_at=arrived_at,
        deadline=deadline,
        repo_factory=repo_factory,
        recapture=recapture,
    )
