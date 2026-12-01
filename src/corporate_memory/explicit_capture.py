from __future__ import annotations

from src.corporate_memory.scope import MemoryReader
from src.corporate_memory.scope_moves import (
    ORGANISATION_REVIEW,
    PERSONAL_REPO,
    REPOSITORY_DERIVED_NOTE,
    ScopeMoveRefused,
    refuse_leaving,
)

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_memory_config, get_session_analysis_config
from src.anonymization import find_contact_details, redact_contact_details
from src.knowledge_directive_scan import scan_for_agent_directives
from src.repositories import use_pg

logger = logging.getLogger(__name__)

SUBJECT_MAX_CHARS = 80
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


@dataclass(frozen=True)
class PreparedStatement:
    subject: str
    statement: str
    pii_findings: list[str]
    directive_findings: list[dict]


def organization_capture_available() -> bool:
    try:
        return get_memory_config() is not None and get_session_analysis_config() is not None and bool(use_pg())
    except Exception:
        logger.exception("explicit capture: availability could not be resolved; treating it as unavailable")
        return False


def _subject(statement: str) -> str:
    first = _SENTENCE_END.split(statement, maxsplit=1)[0].strip()
    if len(first) <= SUBJECT_MAX_CHARS:
        return first
    cut = first[:SUBJECT_MAX_CHARS].rsplit(" ", 1)[0]
    return (cut or first[:SUBJECT_MAX_CHARS]).rstrip(" ,;:")


def prepare_statement(content: str) -> PreparedStatement:
    text = " ".join((content or "").split())
    statement = redact_contact_details(text)
    return PreparedStatement(
        subject=_subject(statement),
        statement=statement,
        pii_findings=list(dict.fromkeys(find_contact_details(text))),
        directive_findings=[finding.to_dict() for finding in scan_for_agent_directives(statement)],
    )


class SuggestRefused(Exception):
    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code


def _enqueue() -> bool:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement

    return enqueue_direct_improvement()


INVALID_ORGANIZATION_NOTE = "invalid_organization_note"
QUOTE_MAX_CHARS = 2000
QUOTE_WINDOW = 40


def _said(content: str) -> str:
    from app.chat.artifact_selection import question_of

    return question_of(content).strip()


def persons_words(note: Mapping[str, Any]) -> str:
    session_id, turn_id = note.get("source_session_id"), note.get("source_turn_id")
    if not session_id or not turn_id:
        return ""
    try:
        from src.repositories import chat_message_repo

        messages = chat_message_repo()
        asked = next(
            (
                m
                for m in messages.list_messages_for_turn(str(session_id), str(turn_id))
                if m.role == "user" and m.content
            ),
            None,
        )
        if asked is None:
            return ""
        recent = [m for m in messages.list_recent_messages(str(session_id), limit=QUOTE_WINDOW) if m.role == "user"]
        at = next((i for i, m in enumerate(recent) if m.id == asked.id), None)
        before = recent[at + 1] if at is not None and at + 1 < len(recent) and recent[at + 1].content else None
        words = [_said(m.content) for m in (before, asked) if m is not None]
        return "\n".join(w for w in words if w)[-QUOTE_MAX_CHARS:]
    except Exception:
        logger.warning(
            "explicit capture: the person's words for note %s could not be read", note.get("id"), exc_info=True
        )
        return ""


def not_suggestable(note: Mapping[str, Any]) -> bool:
    return note.get("origin") == "observed" or bool((note.get("replaces_id") or "").strip())


def suggest_memory_note(*, note: dict, user_id: str, content: str | None, cfg) -> dict:
    from src.repositories import memory_signals_repo

    if note.get("source_kind") == PERSONAL_REPO:
        raise SuggestRefused(422, REPOSITORY_DERIVED_NOTE)
    if not organization_capture_available():
        raise SuggestRefused(501, "organization_scope_unavailable")
    if not_suggestable(note):
        raise SuggestRefused(400, INVALID_ORGANIZATION_NOTE)
    if note.get("status") != "pending":
        raise SuggestRefused(409, "memory_not_pending")
    try:
        refuse_leaving(note, ORGANISATION_REVIEW)
    except ScopeMoveRefused as exc:
        raise SuggestRefused(exc.status, exc.code) from exc
    signals = memory_signals_repo()
    since = datetime.now(UTC) - timedelta(hours=1)
    recent = signals.count_direct_since(
        origin="explicit_capture", user_id=user_id, since=since, reader=MemoryReader.organisation()
    )
    if recent >= cfg.agent_memory_writes_per_hour:
        raise SuggestRefused(429, "memory_rate_limited")
    prepared = prepare_statement(content if content is not None else note["content"])
    try:
        signal = signals.suggest_note(
            note_id=note["id"],
            owner_user_id=user_id,
            content=content,
            subject=prepared.subject,
            statement=prepared.statement,
            pii_findings=prepared.pii_findings,
            evidence_quote=redact_contact_details(persons_words(note)),
        )
    except ScopeMoveRefused as exc:
        raise SuggestRefused(exc.status, exc.code) from exc
    if signal is None:
        raise SuggestRefused(409, "memory_not_pending")
    _enqueue()
    return signal
