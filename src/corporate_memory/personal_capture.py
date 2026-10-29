from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import hashlib
import logging
import re
from datetime import UTC, datetime, timedelta

from app.services.memory_capture_notify import notify_memory_capture
from app.switches import switch_value
from connectors.llm.base import StructuredExtractor
from src.audit_helpers import log_safe
from src.corporate_memory.capture_gate import Gate
from src.corporate_memory.check_judge import MAX_ANSWER_CHARS, ClaimJudge
from src.corporate_memory.retrieval import lexical_score
from src.corporate_memory.signal_routing import Notebook, route_batch, route_counts
from src.repositories import agents_repo, chat_session_repo, memory_notes_repo, memory_signals_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.session_analysis.record import ConversationRecord

logger = logging.getLogger(__name__)

PERSONAL_LOOKBACK_DAYS = 14

NEAR_DUPLICATE_SCORE = 0.8

TYPED_ORIGINS = frozenset({"session", "slack_dm"})

KEPT_STATUSES = ("active", "pending", "archived")

COVERED_PURPOSE = "personal_capture_covered"

_DIGITS = re.compile(r"\d+")

COVERED_QUESTION = "What has the person already saved to their notes in this conversation?"


def personal_capture_on() -> bool:
    from app.chat.user_memory import chat_user_memory_available

    return bool(switch_value("personal_memory_capture")) and chat_user_memory_available()


def content_hash(text: str) -> str:
    return hashlib.sha256(normalise_statement(text).encode("utf-8")).hexdigest()


def _lookback_start() -> datetime:
    return datetime.now(UTC) - timedelta(days=PERSONAL_LOOKBACK_DAYS)


def _setting_allows(user_id: str) -> bool:
    from app.chat.user_memory import personal_mode

    return personal_mode(user_id) != "off"


def _typed_by_its_owner(session) -> bool:
    from src.source_access.session_origin import LEGACY_SURFACE_ORIGINS

    surface = getattr(session.surface, "value", session.surface)
    origin = session.origin or LEGACY_SURFACE_ORIGINS.get(str(surface or ""))
    return origin in TYPED_ORIGINS


def _private_chat(thread_id: str) -> bool:
    session = chat_session_repo().get_session(thread_id)
    return (
        session is not None
        and not session.is_co_session
        and not session.memory_off
        and _typed_by_its_owner(session)
    )


def personal_owner(record: ConversationRecord, *, arrived_at: datetime | None) -> str | None:
    if not record.user_id or arrived_at is None or not personal_capture_on():
        return None
    if arrived_at < _lookback_start():
        return None
    if record.source != "chat" or not _private_chat(record.thread_id):
        return None
    return record.user_id if _setting_allows(record.user_id) else None


def same_numbers(left: str, right: str) -> bool:
    return sorted(_DIGITS.findall(left)) == sorted(_DIGITS.findall(right))


def near_duplicate(left: str, right: str) -> bool:
    return lexical_score(left, right) >= NEAR_DUPLICATE_SCORE and same_numbers(left, right)


def _duplicate(statement: str, owner_user_id: str) -> bool:
    notes = memory_notes_repo().list(reader=MemoryReader.notebook_of_user(owner_user_id))
    wanted = normalise_statement(statement)
    for note in notes:
        if note.get("status") not in KEPT_STATUSES:
            continue
        content = str(note.get("content") or "")
        if normalise_statement(content) == wanted or near_duplicate(statement, content):
            return True
    return False


def _covering_note(row: dict, statement: str, owner_user_id: str, gate: Gate) -> str | None:
    if row.get("source") != "chat":
        return None
    ranked = sorted(
        (
            note
            for note in memory_notes_repo().list(reader=MemoryReader.notebook_of_user(owner_user_id))
            if note.get("source_session_id") == row["thread_id"] and note.get("status") in KEPT_STATUSES
        ),
        key=lambda note: lexical_score(statement, str(note.get("content") or "")),
        reverse=True,
    )
    lines: list[str] = []
    size = 0
    for note in ranked:
        line = f"- {note.get('content') or ''}"
        size += len(line) + 1
        if size > MAX_ANSWER_CHARS:
            break
        lines.append(line)
    model = gate.model() if lines else None
    if model is None:
        return None
    judge = ClaimJudge(model, purpose=COVERED_PURPOSE)
    if not judge(question=COVERED_QUESTION, claim=statement, answer="\n".join(lines), session_id=None):
        return None
    return ranked[0]["id"]


def route_personal(owner_user_id: str, *, extractor: StructuredExtractor | None = None) -> dict[str, int]:
    counts = _route_personal(owner_user_id, Gate(extractor))
    if counts["written"]:
        notify_memory_capture(owner_user_id)
    return counts


def _route_personal(owner_user_id: str, gate: Gate) -> dict[str, int]:
    from app.api.agent_memory import current_memory_config

    counts = route_counts()
    signals = memory_signals_repo()
    signals.delete_stale_personal_signals(before=_lookback_start())
    with signals.personal_routing_lock(owner_user_id):
        agent = None
        cfg = current_memory_config()
        while True:
            pending = signals.unconsumed_personal_signals(
                owner_user_id=owner_user_id, since=_lookback_start(), reader=MemoryReader.personal_router(owner_user_id)
            )
            if not pending:
                return counts
            agent = agent or agents_repo().get_or_create_default(owner_user_id)
            if route_batch(pending, _notebook(signals, agent, owner_user_id), cfg, counts, gate):
                return counts


def route_pending_personal(*, extractor: StructuredExtractor | None = None) -> dict[str, int]:
    gate = Gate(extractor)
    totals = route_counts()
    if not personal_capture_on():
        return totals
    try:
        owners = memory_signals_repo().owners_with_unconsumed_personal_signals(
            since=_lookback_start(), reader=MemoryReader.personal_dispatcher()
        )
    except Exception:
        logger.exception("personal-capture: listing people with pending notes failed")
        return totals
    for owner_user_id in owners:
        try:
            counts = _route_personal(owner_user_id, gate)
        except Exception:
            logger.exception("personal-capture: routing failed for %s; the next improvement run retries", owner_user_id)
            continue
        for key, value in counts.items():
            totals[key] += value
        if counts["written"]:
            notify_memory_capture(owner_user_id)
    return totals


def _notebook(signals, agent, owner_user_id: str) -> Notebook:
    reader = MemoryReader.personal_router(owner_user_id)

    def written(row: dict, note: dict) -> None:
        log_safe(
            user_id=owner_user_id,
            action="memory.personal_capture",
            resource=note["id"],
            params={
                "signal_id": row["id"],
                "note_id": note["id"],
                "status": note.get("status"),
                "turn_ids": list(row.get("evidence_turn_ids") or []),
            },
            result="success",
        )

    return Notebook(
        label="personal-capture",
        key=owner_user_id,
        writer_user_id=owner_user_id,
        agent=agent,
        check_key="personal_signal",
        reason="From your conversation on {when}",
        known=lambda statement: _duplicate(statement, owner_user_id),
        declined=lambda statement: signals.personal_declined(
            owner_user_id=owner_user_id, content_hash=content_hash(statement), reader=reader
        ),
        mark_routed=signals.mark_personal_routed,
        session_id=lambda row: row["thread_id"] if row["source"] == "chat" else None,
        on_written=written,
        covering_note=lambda row, statement, gate: _covering_note(row, statement, owner_user_id, gate),
    )
