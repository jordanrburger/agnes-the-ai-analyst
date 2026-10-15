from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from enum import StrEnum
from typing import Any

from app.instance_config import get_memory_config
from connectors.llm.base import StructuredExtractor
from src.corporate_memory.agent_capture import capturing_agent, route_agent
from src.corporate_memory.personal_capture import content_hash, personal_owner, route_personal
from src.corporate_memory.personal_signal_pass import run_personal_signal_pass
from src.corporate_memory.signal_pass import (
    MemorySignalDraft,
    SignalPassError,
    missing_knowledge_draft,
    run_signal_pass,
)
from src.repositories import memory_signals_repo
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import Facets
from src.session_analysis.llm_model import extractor_model
from src.session_analysis.record import PERSONAL_SIGNALS_PROMPT_VERSION, SIGNALS_PROMPT_VERSION, ConversationRecord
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
    owner: str | None,
) -> tuple[list[MemorySignalDraft], int, int]:
    drafts: list[MemorySignalDraft] = []
    skipped = 0
    failed = 0
    for ordinal, ref in enumerate(refs):
        if ref.kind == PERSONAL_KIND:
            if owner is None:
                continue
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining < MIN_SIGNAL_CALL_SECONDS:
                skipped += 1
                continue
            try:
                draft = run_personal_signal_pass(
                    record, ref, ordinal, extractor, owner_user_id=owner, timeout_s=remaining
                )
            except SignalPassError:
                logger.warning(
                    "memory-signals: personal pass failed for %s/%s#%d",
                    record.source,
                    record.thread_id,
                    ordinal,
                    exc_info=True,
                )
                failed += 1
                continue
            if draft is not None:
                drafts.append(draft)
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


def _stays_with_agent(draft: MemorySignalDraft) -> bool:
    return draft.signal_kind in EXCERPTABLE_KINDS and draft.audience_hint == "org-wide" and not draft.pii_findings


def _repo(repo_factory: Callable[[], Any] | None) -> Any:
    if get_memory_config() is None:
        return None
    try:
        return (repo_factory or memory_signals_repo)()
    except RequiresPostgresBackend:
        return None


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
) -> CaptureStatus:
    repo = _repo(repo_factory)
    if repo is None:
        return CaptureStatus.OFF
    owner = _personal_owner_or_none(record, arrived_at)
    drafts, skipped, failed = _drafts(record, refs, extractor, deadline, owner)
    if skipped or failed:
        status = repo.record_incomplete(
            source=record.source,
            thread_id=record.thread_id,
            conversation_end=record.conversation_end,
            prompt_version=prompt_version,
            knowledge_signals=[ref.to_dict() for ref in refs if ref.kind != PERSONAL_KIND],
            max_attempts=MAX_CAPTURE_ATTEMPTS,
        )
        logger.warning(
            "memory-signals: degraded run for %s/%s (%d skipped, %d failed); keeping the previously stored set, "
            "capture is %s",
            record.source,
            record.thread_id,
            skipped,
            failed,
            status or "superseded",
        )
        return CaptureStatus.STALE if status is None else CaptureStatus(status)
    organisation = [draft for draft in drafts if draft.owner_user_id is None]
    personal = [draft for draft in drafts if draft.owner_user_id is not None]
    agent = _capturing_agent_or_none(record, arrived_at)
    lessons: list[MemorySignalDraft] = []
    if agent is not None:
        organisation = [replace(draft, agent_id=agent["id"]) for draft in organisation]
        lessons = [draft for draft in organisation if _stays_with_agent(draft)]
    row_model = extractor_model(extractor) or model
    stored = repo.replace_for_conversation(
        source=record.source,
        thread_id=record.thread_id,
        conversation_end=record.conversation_end,
        prompt_version=prompt_version,
        rows=[draft.to_row(record, model=row_model) for draft in organisation],
        agent_rows=[
            {**draft.to_row(record, model=row_model), "content_hash": content_hash(draft.statement)} for draft in lessons
        ],
    )
    if stored and agent is not None and lessons:
        try:
            logger.info("agent-capture: %s %s", agent["id"], route_agent(agent["id"]))
        except Exception:
            logger.exception(
                "agent-capture: routing failed for %s/%s; the next improvement run routes it",
                record.source,
                record.thread_id,
            )
    if stored and owner is not None:
        try:
            if personal:
                repo.record_personal_signals(
                    source=record.source,
                    thread_id=record.thread_id,
                    conversation_end=record.conversation_end,
                    prompt_version=prompt_version,
                    rows=[
                        {**draft.to_row(record, model=extractor_model(extractor) or model), "content_hash": content_hash(draft.statement)}
                        for draft in personal
                    ],
                )
            logger.info("personal-capture: %s %s", owner, route_personal(owner))
        except Exception:
            logger.exception("personal-capture: storing or routing failed for %s/%s", record.source, record.thread_id)
    return CaptureStatus.STORED if stored else CaptureStatus.STALE


def capture_memory_signals(
    facets: Facets,
    extractor: StructuredExtractor,
    *,
    model: str,
    arrived_at: datetime | None = None,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
) -> CaptureStatus:
    if facets.prompt_version not in (SIGNALS_PROMPT_VERSION, PERSONAL_SIGNALS_PROMPT_VERSION):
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
    return repo.pending_captures(source=source, prompt_version=SIGNALS_PROMPT_VERSION, thread_ids=list(thread_ids))


def retry_capture(
    record: ConversationRecord,
    stored_refs: list[dict[str, Any]],
    extractor: StructuredExtractor,
    *,
    model: str,
    arrived_at: datetime | None,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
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
    )
