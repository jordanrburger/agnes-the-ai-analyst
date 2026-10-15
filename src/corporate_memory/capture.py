from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy.engine import Connection

from app.instance_config import get_memory_config
from connectors.llm.base import StructuredExtractor
from src.audit_helpers import log_safe
from src.corporate_memory.signal_pass import (
    MemorySignalDraft,
    SignalPassError,
    missing_knowledge_draft,
    run_signal_pass,
)
from src.corporate_memory.withdrawal import finish_superseded, reconcile_superseded
from src.repositories import memory_signals_repo
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import Facets
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.record import SIGNALS_PROMPT_VERSION, ConversationRecord
from src.session_analysis.signals import (
    EXCERPTABLE_KINDS,
    PERSONAL_KIND,
    KnowledgeSignalRef,
    parse_knowledge_signals,
)

logger = logging.getLogger(__name__)

MIN_SIGNAL_CALL_SECONDS = 5.0
MAX_CAPTURE_ATTEMPTS = 3


class CaptureStatus(StrEnum):
    OFF = "off"
    STORED = "stored"
    STALE = "stale"
    PENDING = "pending"
    ABANDONED = "abandoned"


def _drafts(
    record: ConversationRecord,
    refs: Sequence[KnowledgeSignalRef],
    extractor: StructuredExtractor,
    deadline: float | None,
) -> tuple[list[MemorySignalDraft], int, int]:
    drafts: list[MemorySignalDraft] = []
    skipped = 0
    failed = 0
    for ordinal, ref in enumerate(refs):
        if ref.kind == PERSONAL_KIND:
            continue
        if ref.kind not in EXCERPTABLE_KINDS:
            drafts.append(missing_knowledge_draft(ref, ordinal))
            continue
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining < MIN_SIGNAL_CALL_SECONDS:
            logger.info("memory-signals: budget spent before %s/%s#%d", record.source, record.thread_id, ordinal)
            skipped += 1
            continue
        try:
            draft = run_signal_pass(
                record,
                ref,
                ordinal,
                extractor,
                timeout_s=remaining,
                other_subjects=[
                    other.subject for other in refs if other is not ref and other.kind in EXCERPTABLE_KINDS
                ],
            )
        except SignalPassError:
            logger.warning(
                "memory-signals: signal pass failed for %s/%s#%d",
                record.source,
                record.thread_id,
                ordinal,
                exc_info=True,
            )
            failed += 1
            continue
        if draft is None:
            continue
        if draft.audience_hint == "personal":
            logger.debug(
                "memory-signals: dropped personal-audience signal for %s/%s#%d",
                record.source,
                record.thread_id,
                ordinal,
            )
            continue
        drafts.append(draft)
    return drafts, skipped, failed


def _repo(repo_factory: Callable[[], Any] | None) -> Any:
    if get_memory_config() is None:
        return None
    try:
        return (repo_factory or memory_signals_repo)()
    except RequiresPostgresBackend:
        return None


class ReconcileFailed(Exception):
    pass


def _record_incomplete(
    repo: Any, record: ConversationRecord, refs: Sequence[KnowledgeSignalRef], prompt_version: int
) -> CaptureStatus:
    status = repo.record_incomplete(
        source=record.source,
        thread_id=record.thread_id,
        conversation_end=record.conversation_end,
        prompt_version=prompt_version,
        knowledge_signals=[ref.to_dict() for ref in refs if ref.kind != PERSONAL_KIND],
        max_attempts=MAX_CAPTURE_ATTEMPTS,
    )
    return CaptureStatus.STALE if status is None else CaptureStatus(status)


def store_signals(
    repo: Any,
    *,
    source: str,
    thread_id: str,
    conversation_end: datetime | None,
    prompt_version: int,
    rows: list[dict[str, Any]],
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
        if outcome["withdrawn_evidence"] or outcome["repointed_evidence"]:
            logger.info(
                "memory-signals: re-read of %s/%s at v%d withdrew %d and re-pointed %d evidence rows",
                source,
                thread_id,
                prompt_version,
                outcome["withdrawn_evidence"],
                outcome["repointed_evidence"],
            )
    return stored


def capture_signals(
    record: ConversationRecord,
    refs: Sequence[KnowledgeSignalRef],
    extractor: StructuredExtractor,
    *,
    prompt_version: int,
    model: str,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
) -> CaptureStatus:
    repo = _repo(repo_factory)
    if repo is None:
        return CaptureStatus.OFF
    drafts, skipped, failed = _drafts(record, refs, extractor, deadline)
    if skipped or failed:
        status = _record_incomplete(repo, record, refs, prompt_version)
        logger.warning(
            "memory-signals: degraded run for %s/%s (%d skipped, %d failed); keeping the previously stored set, "
            "capture is %s",
            record.source,
            record.thread_id,
            skipped,
            failed,
            "superseded" if status is CaptureStatus.STALE else status,
        )
        return status
    try:
        stored = store_signals(
            repo,
            source=record.source,
            thread_id=record.thread_id,
            conversation_end=record.conversation_end,
            prompt_version=prompt_version,
            rows=[draft.to_row(record, model=extractor_model(extractor) or model) for draft in drafts],
        )
    except ReconcileFailed:
        status = _record_incomplete(repo, record, refs, prompt_version)
        logger.exception(
            "memory-signals: evidence of the replaced signals of %s/%s could not be reconciled; the older signals "
            "are kept and the capture is %s",
            record.source,
            record.thread_id,
            "superseded" if status is CaptureStatus.STALE else status,
        )
        return status
    return CaptureStatus.STORED if stored else CaptureStatus.STALE


def capture_memory_signals(
    facets: Facets,
    extractor: StructuredExtractor,
    *,
    model: str,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
) -> CaptureStatus:
    if facets.prompt_version != SIGNALS_PROMPT_VERSION:
        return CaptureStatus.OFF
    return capture_signals(
        facets.record,
        facets.knowledge_signals,
        extractor,
        prompt_version=facets.prompt_version,
        model=model,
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
    return repo.pending_captures(source=source, prompt_version=SIGNALS_PROMPT_VERSION, thread_ids=list(thread_ids))


def retry_capture(
    record: ConversationRecord,
    stored_refs: list[dict[str, Any]],
    extractor: StructuredExtractor,
    *,
    model: str,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
) -> CaptureStatus:
    return capture_signals(
        record,
        parse_knowledge_signals(stored_refs, message_count=len(record.messages)),
        extractor,
        prompt_version=SIGNALS_PROMPT_VERSION,
        model=model,
        deadline=deadline,
        repo_factory=repo_factory,
    )
