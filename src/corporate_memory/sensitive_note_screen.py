from __future__ import annotations

import logging
import secrets
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from connectors.llm.base import StructuredExtractor
from src.corporate_memory.capture_gate import (
    NOT_SENSITIVE,
    SENSITIVE_LABEL_SYSTEM,
    LabelError,
    gate_prompt,
    sensitive_label,
)
from src.corporate_memory.personal_signal_pass import screened_category
from src.corporate_memory.scope import KIND_USER, MemoryReader
from src.llm_pricing import call_cost_usd
from src.session_analysis.llm_model import extractor_model

logger = logging.getLogger(__name__)

LABEL_WORKERS = 8

CHARS_PER_TOKEN = 3

SCHEMA_OVERHEAD_TOKENS = 150

LABEL_OUTPUT_TOKENS = 20


class NoLabelModel(Exception):
    pass


class NotLabelled(Exception):
    pass


@dataclass(frozen=True)
class ScreenedNote:
    id: str
    owner_user_id: str
    scope_kind: str
    scope_agent_id: str | None
    revision: int

    def reader(self) -> MemoryReader:
        if self.scope_kind == KIND_USER:
            return MemoryReader.notebook_of_user(self.owner_user_id)
        return MemoryReader.notebook_of_agent(str(self.scope_agent_id))


@dataclass(frozen=True)
class FlaggedNote:
    note: ScreenedNote
    category: str


@dataclass
class ScreenResult:
    before: datetime
    screened: int
    term_hits: Counter[str]
    flagged: list[FlaggedNote]
    model: str | None
    estimated_usd: float | None
    labelled: bool = False
    label_failed: int = 0
    archived: int = 0
    notified_owners: int = 0
    run_id: str = field(default_factory=lambda: secrets.token_hex(6))

    def report(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "before": self.before.isoformat(),
            "screened": self.screened,
            "term_hits": dict(sorted(self.term_hits.items())),
            "flagged": len(self.flagged),
            "categories": dict(sorted(Counter(f.category for f in self.flagged).items())),
            "owners": dict(sorted(Counter(f.note.owner_user_id for f in self.flagged).items())),
            "labelling": {
                "notes": self.screened,
                "model": self.model,
                "estimated_usd": self.estimated_usd,
                "ran": self.labelled,
                "failed": self.label_failed,
            },
            "archived": self.archived,
            "notified_owners": self.notified_owners,
        }


def _estimated_tokens(content: str) -> int:
    chars = len(SENSITIVE_LABEL_SYSTEM) + len(gate_prompt(content))
    return chars // CHARS_PER_TOKEN + SCHEMA_OVERHEAD_TOKENS


def label_estimate(contents: Iterable[str], model: str | None) -> float | None:
    if not model:
        return None
    total = sum(
        call_cost_usd(model=model, input_tokens=_estimated_tokens(text), output_tokens=LABEL_OUTPUT_TOKENS)
        for text in contents
    )
    return round(total, 4)


def _label_model() -> StructuredExtractor | None:
    from src.corporate_memory.llm_client import build_memory_extractor

    try:
        return build_memory_extractor()
    except Exception:
        logger.warning("sensitive note screen: no model to label notes", exc_info=True)
        return None


def _label_all(
    notes: list[tuple[ScreenedNote, str]], extractor: StructuredExtractor
) -> tuple[list[FlaggedNote], int]:
    def one(item: tuple[ScreenedNote, str]) -> str | None:
        note, content = item
        try:
            return sensitive_label(content, extractor, subject_id=f"memory_note/{note.id}")
        except LabelError:
            return None

    with ThreadPoolExecutor(max_workers=LABEL_WORKERS) as pool:
        labels = list(pool.map(one, notes))
    flagged = [
        FlaggedNote(note, label)
        for (note, _), label in zip(notes, labels, strict=True)
        if label not in (None, NOT_SENSITIVE)
    ]
    return flagged, sum(1 for label in labels if label is None)


def screen(
    before: datetime,
    *,
    label: bool,
    extractor_factory: Callable[[], StructuredExtractor | None] | None = None,
) -> ScreenResult:
    from src.repositories import memory_notes_repo

    rows = memory_notes_repo().auto_captured_personal_before(before, reader=MemoryReader.personal_dispatcher())
    notes = [
        (
            ScreenedNote(
                id=str(row["id"]),
                owner_user_id=str(row["owner_user_id"]),
                scope_kind=str(row["scope_kind"]),
                scope_agent_id=row["scope_agent_id"],
                revision=int(row["revision"]),
            ),
            str(row["content"] or ""),
        )
        for row in rows
    ]
    term_hits = Counter(category for _, content in notes if (category := screened_category(content)) is not None)
    extractor = (extractor_factory or _label_model)() if notes else None
    model = extractor_model(extractor) if extractor is not None else None
    result = ScreenResult(
        before=before,
        screened=len(notes),
        term_hits=term_hits,
        flagged=[],
        model=model or None,
        estimated_usd=label_estimate((content for _, content in notes), model),
    )
    if label and notes:
        if extractor is None:
            raise NoLabelModel
        result.flagged, result.label_failed = _label_all(notes, extractor)
        result.labelled = True
    return result


def archive_flagged(
    result: ScreenResult,
    *,
    actor_id: str,
    notify: Callable[[str, int, str], None] | None = None,
) -> None:
    from app.services.memory_screen_notify import notify_sensitive_archive
    from src.audit_helpers import log_safe
    from src.repositories import memory_notes_repo

    if result.screened and not result.labelled:
        raise NotLabelled
    send = notify or notify_sensitive_archive
    notes = memory_notes_repo()
    archived_per_owner: Counter[str] = Counter()
    for flagged in result.flagged:
        if not notes.archive(flagged.note.id, reader=flagged.note.reader(), revision=flagged.note.revision):
            continue
        archived_per_owner[flagged.note.owner_user_id] += 1
        log_safe(
            user_id=actor_id,
            action="memory.sensitive_note_archive",
            resource=f"memory_note:{flagged.note.id}",
            params={"category": flagged.category, "run_id": result.run_id},
            result="success",
        )
    result.archived = sum(archived_per_owner.values())
    for owner_user_id, count in archived_per_owner.items():
        send(owner_user_id, count, result.run_id)
    result.notified_owners = len(archived_per_owner)
