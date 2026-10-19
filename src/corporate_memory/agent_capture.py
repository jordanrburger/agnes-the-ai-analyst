from __future__ import annotations

from src.corporate_memory.scope import MemoryReader

import logging
from datetime import UTC, datetime, timedelta

from app.services.memory_capture_notify import notify_agent_capture, refresh_agent_capture_notice
from app.switches import switch_value
from connectors.llm.base import StructuredExtractor
from src.audit_helpers import log_safe
from src.corporate_memory.capture_gate import AGENT_LESSON, Gate
from src.corporate_memory.personal_capture import (
    NEAR_DUPLICATE_SCORE,
    PERSONAL_LOOKBACK_DAYS,
    TEMPORARY_REFUSALS,
    content_hash,
)
from src.corporate_memory.retrieval import lexical_score
from src.repositories import agents_repo, chat_session_repo, memory_notes_repo, memory_signals_repo, users_repo
from src.repositories.improvement_proposals_pg import normalise_statement
from src.session_analysis.record import ConversationRecord

logger = logging.getLogger(__name__)

ROUTE_COUNTS = ("written", "duplicate", "declined", "refused", "deferred")


def agent_capture_on() -> bool:
    from app.instance_config import get_memory_config

    return (
        bool(switch_value("agent_memory_capture"))
        and bool(switch_value("agent_profiles"))
        and get_memory_config() is not None
    )


def _lookback_start() -> datetime:
    return datetime.now(UTC) - timedelta(days=PERSONAL_LOOKBACK_DAYS)


def _counts() -> dict[str, int]:
    return dict.fromkeys(ROUTE_COUNTS, 0)


def _shared_or_memory_off(thread_id: str) -> bool:
    from app.chat.agent_profile import memory_audience_is_public

    session = chat_session_repo().get_session(thread_id)
    return (
        session is None
        or bool(session.memory_off)
        or bool(session.is_co_session)
        or memory_audience_is_public(session)
    )


def capturing_agent(record: ConversationRecord, *, arrived_at: datetime | None) -> dict | None:
    if record.source != "chat" or not record.agent_id or arrived_at is None or not agent_capture_on():
        return None
    if arrived_at < _lookback_start():
        return None
    agent = agents_repo().get_by_id(record.agent_id)
    if not agent or agent.get("deleted_at") is not None or agent.get("is_default") or (agent.get("memory_write_mode") or "propose") == "off":
        return None
    return None if _shared_or_memory_off(record.thread_id) else agent


def _known(statement: str, agent: dict) -> bool:
    from src.corporate_memory.delivery import audience_for, select_items

    notes = memory_notes_repo().list(reader=MemoryReader.notebook_of_agent(str(agent["id"])))
    texts = [str(note.get("content") or "") for note in notes if note.get("status") in ("active", "pending", "archived")]
    owner = users_repo().get_by_id(str(agent["owner_user_id"]))
    if owner:
        texts += [str(item.get("statement") or "") for item in select_items(audience_for(owner))]
    wanted = normalise_statement(statement)
    return any(
        normalise_statement(text) == wanted or lexical_score(statement, text) >= NEAR_DUPLICATE_SCORE for text in texts
    )


def route_agent(agent_id: str, *, extractor: StructuredExtractor | None = None) -> dict[str, int]:
    return _route_agent(agent_id, Gate(extractor, AGENT_LESSON))


def _route_agent(agent_id: str, gate: Gate) -> dict[str, int]:
    from app.api.agent_memory import current_memory_config

    counts = _counts()
    signals = memory_signals_repo()
    agent = agents_repo().get_by_id(agent_id)
    if not agent or agent.get("deleted_at") is not None:
        return counts
    signals.delete_stale_agent_signals(before=_lookback_start())
    with signals.agent_routing_lock(agent_id):
        cfg = current_memory_config()
        while True:
            pending = signals.unconsumed_agent_signals(
                agent_id=agent_id, since=_lookback_start(), reader=MemoryReader.agent_router(agent_id)
            )
            if not pending:
                break
            if _route_batch(signals, pending, agent, cfg, counts, gate):
                break
    if counts["written"]:
        notify_agent_capture(agent)
    return counts


def route_pending_agents(*, extractor: StructuredExtractor | None = None) -> dict[str, int]:
    gate = Gate(extractor, AGENT_LESSON)
    totals = _counts()
    try:
        memory_signals_repo().delete_stale_agent_signals(before=_lookback_start())
    except Exception:
        logger.exception("agent-capture: deleting stale lessons failed")
    if not agent_capture_on():
        return totals
    try:
        agent_ids = memory_signals_repo().agents_with_unconsumed_signals(since=_lookback_start(), reader=MemoryReader.organisation())
    except Exception:
        logger.exception("agent-capture: listing agents with pending lessons failed")
        return totals
    for agent_id in agent_ids:
        try:
            counts = _route_agent(agent_id, gate)
        except Exception:
            logger.exception("agent-capture: routing failed for %s; the next improvement run retries", agent_id)
            continue
        for key, value in counts.items():
            totals[key] += value
    return totals


def erase_agent_lessons_from(user_id: str) -> int:
    signals = memory_signals_repo()
    notes = memory_notes_repo()
    erased = 0
    for agent_id in signals.agents_with_signals_from_user(user_id):
        reader = MemoryReader.notebook_of_agent(agent_id)
        with signals.agent_routing_lock(agent_id):
            for note_id in signals.agent_notes_from_user(user_id, agent_id=agent_id):
                note = notes.get(note_id, reader=reader)
                if note is not None and (note.get("status") == "pending" or note.get("auto_applied_at") is not None):
                    notes.erase(note_id, reader=reader)
                    erased += 1
            erased += signals.delete_agent_signals_from_user(user_id, agent_id=agent_id)
        agent = agents_repo().get_by_id(agent_id)
        if agent:
            refresh_agent_capture_notice(agent)
    return erased


def erase_lessons_of_agent(agent_id: str) -> int:
    return memory_signals_repo().delete_agent_signals_of_agent(agent_id)


def _audit(owner: str, agent_id: str, resource: str, params: dict) -> None:
    log_safe(
        user_id=owner,
        action="memory.agent_capture",
        resource=resource,
        params={"agent_id": agent_id, **params},
        result="success",
    )


def _speaker_erased(row: dict) -> bool:
    speaker = row.get("user_id")
    return bool(speaker) and users_repo().get_by_id(str(speaker)) is None


def _route_batch(signals, pending, agent, cfg, counts, gate: Gate) -> bool:
    from app.api.agent_memory import MemoryWriteRefused, write_memory

    owner = str(agent["owner_user_id"])
    for row in pending:
        statement = str(row.get("statement") or "")
        if _speaker_erased(row):
            counts["refused"] += 1
            signals.mark_agent_routed(row["id"], note_id=None)
            continue
        if _known(statement, agent):
            counts["duplicate"] += 1
            signals.mark_agent_routed(row["id"], note_id=None)
            continue
        if signals.agent_declined(
            agent_id=agent["id"], content_hash=content_hash(statement), reader=MemoryReader.agent_router(agent["id"])
        ):
            counts["declined"] += 1
            signals.mark_agent_routed(row["id"], note_id=None)
            continue
        when = (row.get("conversation_end") or row["created_at"]).astimezone(UTC).date().isoformat()
        try:
            note = write_memory(
                user_id=owner,
                agent=agent,
                session=None,
                session_id=None,
                content=statement,
                cfg=cfg,
                origin="observed",
                reason=f"From a conversation with this agent on {when}",
                captured_signal_id=row["id"],
                apply_check=lambda statement=statement, signal_id=row["id"]: gate.passes(
                    statement, f"agent_signal/{signal_id}"
                ),
            )
        except MemoryWriteRefused as refusal:
            if refusal.code in TEMPORARY_REFUSALS:
                counts["deferred"] += 1
                logger.info("agent-capture: %s, deferring the rest for %s", refusal.code, agent["id"])
                _audit(
                    owner,
                    agent["id"],
                    row["id"],
                    {"signal_id": row["id"], "status": "deferred", "reason": refusal.code},
                )
                return True
            counts["refused"] += 1
            signals.mark_agent_routed(row["id"], note_id=None)
            continue
        memory_notes_repo().set_shared(note["id"], True, reader=MemoryReader.notebook_of_agent(str(agent["id"])))
        counts["written"] += 1
        signals.mark_agent_routed(row["id"], note_id=note["id"])
        _audit(
            owner,
            agent["id"],
            note["id"],
            {"signal_id": row["id"], "note_id": note["id"], "status": note.get("status")},
        )
    return False
