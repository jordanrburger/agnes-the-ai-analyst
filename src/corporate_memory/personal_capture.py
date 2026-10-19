from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import hashlib
import logging
from datetime import UTC, datetime, timedelta

from app.services.memory_capture_notify import notify_memory_capture
from app.switches import switch_value
from connectors.llm.base import StructuredExtractor
from src.audit_helpers import log_safe
from src.corporate_memory.capture_gate import gate_extractor, note_may_apply
from src.corporate_memory.retrieval import lexical_score
from src.repositories import agents_repo, chat_session_repo, memory_notes_repo, memory_signals_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.session_analysis.record import ConversationRecord

logger = logging.getLogger(__name__)

PERSONAL_LOOKBACK_DAYS = 14

NEAR_DUPLICATE_SCORE = 0.8

TEMPORARY_REFUSALS = frozenset({"memory_rate_limited", "memory_pending_full"})

TYPED_ORIGINS = frozenset({"session", "slack_dm"})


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


def _duplicate(statement: str, owner_user_id: str) -> bool:
    notes = memory_notes_repo().list(reader=MemoryReader.notebook_of_user(owner_user_id))
    wanted = normalise_statement(statement)
    for note in notes:
        if note.get("status") not in ("active", "pending", "archived"):
            continue
        content = str(note.get("content") or "")
        if normalise_statement(content) == wanted or lexical_score(statement, content) >= NEAR_DUPLICATE_SCORE:
            return True
    return False


class _Gate:
    def __init__(self, extractor: StructuredExtractor | None) -> None:
        self._extractor = extractor
        self._built = extractor is not None

    def passes(self, statement: str, signal_id: str) -> bool:
        if not self._built:
            self._extractor = gate_extractor()
            self._built = True
        return note_may_apply(statement, self._extractor, subject_id=f"personal_signal/{signal_id}")


def route_personal(owner_user_id: str, *, extractor: StructuredExtractor | None = None) -> dict[str, int]:
    counts = _route_personal(owner_user_id, _Gate(extractor))
    if counts["written"]:
        notify_memory_capture(owner_user_id)
    return counts


def _route_personal(owner_user_id: str, gate: _Gate) -> dict[str, int]:
    from app.api.agent_memory import current_memory_config

    counts = {"written": 0, "duplicate": 0, "declined": 0, "refused": 0, "deferred": 0}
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
            deferred = _route_batch(signals, pending, agent, cfg, owner_user_id, counts, gate)
            if deferred:
                return counts


def route_pending_personal(*, extractor: StructuredExtractor | None = None) -> dict[str, int]:
    gate = _Gate(extractor)
    totals = {"written": 0, "duplicate": 0, "declined": 0, "refused": 0, "deferred": 0}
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


def _route_batch(signals, pending, agent, cfg, owner_user_id, counts, gate: _Gate) -> bool:
    from app.api.agent_memory import MemoryWriteRefused, write_memory
    from app.chat.user_memory import write_mode_of

    auto = write_mode_of(agent) == "auto"

    for row in pending:
        statement = str(row.get("statement") or "")
        if _duplicate(statement, owner_user_id):
            counts["duplicate"] += 1
            signals.mark_personal_routed(row["id"], note_id=None)
            continue
        if signals.personal_declined(
            owner_user_id=owner_user_id,
            content_hash=content_hash(statement),
            reader=MemoryReader.personal_router(owner_user_id),
        ):
            counts["declined"] += 1
            signals.mark_personal_routed(row["id"], note_id=None)
            continue
        when = (row.get("conversation_end") or row["created_at"]).astimezone(UTC).date().isoformat()
        checked = auto and gate.passes(statement, row["id"])
        try:
            note = write_memory(
                user_id=owner_user_id,
                agent=agent,
                session=None,
                session_id=row["thread_id"] if row["source"] == "chat" else None,
                content=statement,
                cfg=cfg,
                origin="observed",
                reason=f"From your conversation on {when}",
                always_pending=not checked,
                captured_signal_id=row["id"],
            )
        except MemoryWriteRefused as refusal:
            if refusal.code in TEMPORARY_REFUSALS:
                counts["deferred"] += 1
                logger.info("personal-capture: %s, deferring the rest for %s", refusal.code, owner_user_id)
                return True
            counts["refused"] += 1
            signals.mark_personal_routed(row["id"], note_id=None)
            continue
        counts["written"] += 1
        signals.mark_personal_routed(row["id"], note_id=note["id"])
        log_safe(
            user_id=owner_user_id,
            action="memory.personal_capture",
            resource=note["id"],
            params={
                "signal_id": row["id"],
                "note_id": note["id"],
                "status": note.get("status"),
                "checked": checked,
                "turn_ids": list(row.get("evidence_turn_ids") or []),
            },
            result="success",
        )
    return False
