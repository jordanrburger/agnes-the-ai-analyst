from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from typing import Any, Literal

from src.corporate_memory.capture_gate import Gate
from src.corporate_memory.check_judge import JudgeError
from src.corporate_memory.signal_pass import MemorySignalDraft
from src.session_analysis.signals import EXCERPTABLE_KINDS

logger = logging.getLogger(__name__)

Destination = Literal["personal_note", "agent_lesson", "organisation", "open_question", "dropped"]

SignalSource = Literal["conversation", "personal_repo"]

PERSONAL_ONLY_SOURCES: frozenset[SignalSource] = frozenset({"personal_repo"})

TEMPORARY_REFUSALS = frozenset({"memory_rate_limited", "memory_pending_full"})

ROUTE_COUNTS = ("written", "duplicate", "declined", "refused", "deferred")

OUTCOME_STORED = "stored"

DROPPED_PREFIX = "dropped:"

SPEAKER_ERASED = "speaker_erased"


def dropped(reason: str) -> str:
    return DROPPED_PREFIX + reason


def stays_with_agent(draft: MemorySignalDraft) -> bool:
    return draft.signal_kind in EXCERPTABLE_KINDS and draft.audience_hint == "org-wide" and not draft.pii_findings


def route_signal(
    draft: MemorySignalDraft,
    *,
    owner: str | None,
    agent: dict | None,
    source: SignalSource = "conversation",
) -> tuple[Destination, ...]:
    if source in PERSONAL_ONLY_SOURCES or draft.owner_user_id is not None or draft.audience_hint == "personal":
        return ("personal_note",) if owner is not None else ("dropped",)
    if draft.signal_kind not in EXCERPTABLE_KINDS:
        return ("open_question",)
    if agent is not None and stays_with_agent(draft):
        return ("organisation", "agent_lesson")
    return ("organisation",)


def route_counts() -> dict[str, int]:
    return dict.fromkeys(ROUTE_COUNTS, 0)


@dataclass(frozen=True)
class Notebook:
    label: str
    key: str
    writer_user_id: str
    agent: dict
    check_key: str
    reason: str
    known: Callable[[str], bool]
    declined: Callable[[str], bool]
    mark_routed: Callable[..., None]
    session_id: Callable[[dict], str | None]
    on_written: Callable[[dict, dict], None]
    on_deferred: Callable[[dict, str], None] = lambda row, code: None
    refused: Callable[[dict], bool] = lambda row: False
    source: SignalSource = "conversation"
    covering_note: Callable[[dict, str, Gate], str | None] = lambda row, statement, gate: None
    source_ref: Callable[[dict], dict | None] = lambda row: None
    private_source: Callable[[dict], bool] = lambda row: False


def _blocked(notebook: Notebook, row: dict, statement: str) -> str | None:
    if notebook.refused(row):
        return SPEAKER_ERASED
    if notebook.known(statement):
        return "duplicate"
    if notebook.declined(statement):
        return "declined"
    return None


def route_batch(rows: list[dict], notebook: Notebook, cfg: Any, counts: dict[str, int], gate: Gate) -> bool:
    from app.api.agent_memory import MemoryWriteRefused, write_memory

    for row in rows:
        statement = str(row.get("statement") or "")
        blocked = _blocked(notebook, row, statement)
        if blocked is not None:
            counts["refused" if blocked == SPEAKER_ERASED else blocked] += 1
            notebook.mark_routed(row["id"], note_id=None)
            continue
        try:
            covering = notebook.covering_note(row, statement, gate)
        except JudgeError as unknown:
            counts["deferred"] += 1
            logger.info("%s: %s, deferring the rest for %s", notebook.label, unknown.code, notebook.key)
            notebook.on_deferred(row, unknown.code)
            return True
        if covering is not None:
            counts["duplicate"] += 1
            notebook.mark_routed(row["id"], note_id=covering)
            continue
        when = (row.get("conversation_end") or row["created_at"]).astimezone(UTC).date().isoformat()
        try:
            note = write_memory(
                user_id=notebook.writer_user_id,
                agent=notebook.agent,
                session=None,
                session_id=notebook.session_id(row),
                content=statement,
                cfg=cfg,
                origin="observed",
                reason=notebook.reason.format(when=when),
                captured_signal_id=row["id"],
                source_kind=notebook.source if notebook.source in PERSONAL_ONLY_SOURCES else None,
                source_ref=notebook.source_ref(row),
                private_source=notebook.private_source(row),
                apply_check=lambda statement=statement, signal_id=row["id"]: gate.passes(
                    statement, f"{notebook.check_key}/{signal_id}"
                ),
            )
        except MemoryWriteRefused as refusal:
            if refusal.code in TEMPORARY_REFUSALS:
                counts["deferred"] += 1
                logger.info("%s: %s, deferring the rest for %s", notebook.label, refusal.code, notebook.key)
                notebook.on_deferred(row, refusal.code)
                return True
            counts["refused"] += 1
            notebook.mark_routed(row["id"], note_id=None)
            continue
        notebook.on_written(row, note)
        counts["written"] += 1
        notebook.mark_routed(row["id"], note_id=note["id"])
    return False
