from __future__ import annotations

import logging
import time
from collections.abc import Callable
from typing import Any

from app.instance_config import get_memory_config
from connectors.llm.base import StructuredExtractor
from src.corporate_memory.signal_pass import (
    MemorySignalDraft,
    SignalPassError,
    missing_knowledge_draft,
    run_signal_pass,
)
from src.repositories import memory_signals_repo
from src.repository_errors import RequiresPostgresBackend
from src.session_analysis.extract import Facets
from src.session_analysis.signals import EXCERPTABLE_KINDS

logger = logging.getLogger(__name__)

MIN_SIGNAL_CALL_SECONDS = 5.0


def _drafts(facets: Facets, extractor: StructuredExtractor, deadline: float | None) -> list[MemorySignalDraft]:
    record = facets.record
    drafts: list[MemorySignalDraft] = []
    for ordinal, ref in enumerate(facets.knowledge_signals):
        if ref.kind not in EXCERPTABLE_KINDS:
            drafts.append(missing_knowledge_draft(ref, ordinal))
            continue
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining < MIN_SIGNAL_CALL_SECONDS:
            logger.info("memory-signals: budget spent before %s/%s#%d", record.source, record.thread_id, ordinal)
            continue
        try:
            draft = run_signal_pass(record, ref, ordinal, extractor, timeout_s=remaining)
        except SignalPassError:
            logger.warning("memory-signals: signal pass failed for %s/%s#%d", record.source, record.thread_id, ordinal)
            continue
        if draft is not None:
            drafts.append(draft)
    return drafts


def capture_memory_signals(
    facets: Facets,
    extractor: StructuredExtractor,
    *,
    model: str,
    deadline: float | None = None,
    repo_factory: Callable[[], Any] | None = None,
) -> int | None:
    if get_memory_config() is None:
        return None
    try:
        repo = (repo_factory or memory_signals_repo)()
    except RequiresPostgresBackend:
        return None
    record = facets.record
    rows = [draft.to_row(record, model=model) for draft in _drafts(facets, extractor, deadline)]
    repo.replace_for_conversation(
        source=record.source,
        thread_id=record.thread_id,
        conversation_end=record.conversation_end,
        prompt_version=facets.prompt_version,
        rows=rows,
    )
    return len(rows)
