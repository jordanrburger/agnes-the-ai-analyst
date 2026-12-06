from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.instance_config import get_memory_config, get_session_analysis_config, memory_fast_path_catch_target
from app.switches import switch_value
from app.worker.registry import Deferred
from src.corporate_memory.autopilot import autopilot_on
from src.corporate_memory.fast_path import Scoring, Window, score, windows
from src.observability.brain_step import Step, brain_step
from src.session_analysis.record import ConversationRecord

logger = logging.getLogger(__name__)

KIND = "brain-fast-path"
CHAT = "chat"
TELEMETRY = "telemetry"
TELEMETRY_DELAY = timedelta(seconds=30)
READY_WAIT = timedelta(seconds=60)
READY_WAITS = 15
RATED_WAIT = timedelta(seconds=20)
RATED_WAITS = 45
NOT_READY = "not_ready"
BUDGET_SECONDS = 240
_NOT_QUEUED = (
    "NOT EXISTS (SELECT 1 FROM jobs WHERE kind = :fast_path_kind AND status = 'queued' "
    "AND payload_json = :fast_path_payload)"
)


def fast_path_on() -> bool:
    return bool(switch_value("brain_fast_path"))


def enqueue_fast_path(source: str, key: str, *, delay: timedelta = timedelta(0)) -> bool:
    if not key or not fast_path_on():
        return False
    from app.worker.registry import job_max_attempts
    from src.job_priority import PERSON_STARTED
    from src.repositories import jobs_repo

    payload = {"source": source, "key": key}
    try:
        row = jobs_repo().enqueue(
            KIND,
            payload,
            priority=PERSON_STARTED,
            run_after=datetime.now(UTC) + delay,
            max_attempts=job_max_attempts(KIND),
            require_sql=_NOT_QUEUED,
            require_params={"fast_path_kind": KIND, "fast_path_payload": json.dumps(payload)},
            lock_key=f"{KIND}:{source}:{key}",
        )
    except Exception:
        logger.warning("brain fast path: could not queue %s/%s", source, key, exc_info=True)
        return False
    return row is not None


def enqueue_telemetry_fast_path(session_ids: Iterable[str]) -> int:
    if not fast_path_on():
        return 0
    return sum(
        enqueue_fast_path(TELEMETRY, session_id, delay=TELEMETRY_DELAY) for session_id in dict.fromkeys(session_ids)
    )


def _language(text: str) -> str | None:
    from src.session_analysis.deterministic import _detect_language

    return _detect_language(text)


def _rows(
    record: ConversationRecord, found: list[Window], scoring: Scoring, catch_target: float, job_id: str | None
) -> tuple[list[dict[str, Any]], list[int]]:
    now = datetime.now(UTC)
    head_cutoff = scoring.head.cutoff(catch_target) if scoring.head is not None else None
    scores = {s.window.turn_index: s.score for s in scoring.scored}
    rows: list[dict[str, Any]] = []
    flagged: list[int] = []
    for window in found:
        value = scores.get(window.turn_index)
        cutoff = head_cutoff if value is not None else None
        hit = value is not None and cutoff is not None and value >= cutoff
        if hit:
            flagged.append(window.turn_index)
        rows.append(
            {
                "source": record.source,
                "thread_id": record.thread_id,
                "turn_index": window.turn_index,
                "user_id": record.user_id,
                "decided_at": now,
                "score": value,
                "cutoff": cutoff,
                "catch_target": catch_target,
                "flagged": hit,
                "skipped_reason": scoring.reason(window.turn_index) if value is None else None,
                "head_version": scoring.head.version if scoring.head is not None else None,
                "model": scoring.head.model if scoring.head is not None else None,
                "language": _language(window.user),
                "latency_ms": scoring.latency_ms,
                "job_id": job_id,
            }
        )
    return rows, flagged


def _chat_record(key: str) -> tuple[ConversationRecord, Any] | None:
    from app.worker.kinds_session_facets import chat_record_now

    return chat_record_now(key)


def _telemetry_record(key: str) -> tuple[ConversationRecord, dict[str, Any]] | None:
    from services.session_processors.facets_store import record_from_store
    from src.repositories import client_sessions_repo

    store = client_sessions_repo()
    session = store.get(key)
    if not session or not session.get("owner_user_id") or session.get("mirrored_from"):
        return None
    record = record_from_store(session, store.events(key))
    return (record, session) if record.has_conversation else None


def _analyse(source: str, record: ConversationRecord, context: Any, deadline: float) -> str:
    if source == CHAT:
        from app.worker.kinds_session_facets import analyse_chat_now

        return analyse_chat_now(record, context, deadline=deadline)
    from services.session_processors.facets import SessionNotSettled, build_facets_processor
    from services.session_processors.facets_store import feeds_memory

    if not feeds_memory(context):
        return "not_feeding_memory"
    try:
        build_facets_processor().analyse(record, force=True, capture_memory=True)
    except SessionNotSettled:
        return "not_ready"
    return "analysed"


def _fast_signals(record: ConversationRecord) -> list[dict[str, Any]]:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_signals_repo
    from src.session_analysis.record import SIGNALS_PROMPT_VERSION

    signals = memory_signals_repo().signals_for_conversation(
        source=record.source,
        thread_id=record.thread_id,
        prompt_version=SIGNALS_PROMPT_VERSION,
        reader=MemoryReader.organisation(),
    )
    return [{"id": s["id"], "kind": s.get("signal_kind"), "subject": s.get("subject")} for s in signals]


def _early(
    source: str, key: str, record: ConversationRecord, context: Any, turn: int, attempt: int
) -> dict[str, Any] | Deferred:
    from src.repositories import fast_path_decisions_repo

    deadline = time.monotonic() + BUDGET_SECONDS
    status = _analyse(source, record, context, deadline)
    autopilot = autopilot_on()
    if status == NOT_READY and attempt < (RATED_WAITS if autopilot else READY_WAITS):
        wait = READY_WAIT
        if autopilot:
            from app.worker.kinds_session_sensitivity import enqueue_rating_now

            if attempt == 0:
                enqueue_rating_now(record.source, record.thread_id)
            wait = RATED_WAIT
        return Deferred(datetime.now(UTC) + wait, {"source": source, "key": key, "turn": turn, "attempt": attempt + 1})
    decisions = fast_path_decisions_repo()
    signals = _fast_signals(record) if status == "analysed" else []
    decisions.mark_analysed(
        source=record.source,
        thread_id=record.thread_id,
        turn_index=turn,
        at=datetime.now(UTC),
        status=status,
        signals=signals,
    )
    result: dict[str, Any] = {"analysis": status, "signals": len(signals), "waits": attempt}
    if status == "analysed":
        from app.worker.kinds_corporate_memory import enqueue_conversation_improvement

        result["improvement_queued"] = enqueue_conversation_improvement(
            record.source, record.thread_id, fast_path_turn=turn
        )
    return result


def _fast_path_step(result: Any, payload: dict) -> Step:
    if isinstance(result, Deferred):
        return Step(decision="deferred", subject_ids=[str(payload.get("key") or "")])
    return Step(
        decision=str(result.get("status")),
        reason=result.get("reason") or result.get("skipped_reason"),
        subject_ids=[str(payload.get("key") or "")],
        counts={k: v for k, v in result.items() if k in ("scored", "flagged") and isinstance(v, int)},
    )


@brain_step("fast_path", _fast_path_step)
def run_brain_fast_path(payload: dict) -> dict | Deferred:
    if not fast_path_on():
        return {"status": "skipped", "reason": "brain_fast_path off"}
    if get_session_analysis_config() is None or get_memory_config() is None:
        return {"status": "skipped", "reason": "session_analysis or corporate_memory_v2 off"}
    from src.observability.llm_context import current_llm_context
    from src.repositories import fast_path_decisions_repo

    source, key = str(payload.get("source") or ""), str(payload.get("key") or "")
    corpus = {CHAT: "chat", TELEMETRY: "analyst"}.get(source)
    if corpus not in (get_session_analysis_config() or {}).get("corpora", ()):
        return {"status": "skipped", "reason": "corpus not analysed"}
    loaded = _chat_record(key) if source == CHAT else _telemetry_record(key) if source == TELEMETRY else None
    if loaded is None:
        return {"status": "skipped", "reason": "no conversation"}
    record, context = loaded
    if payload.get("turn") is not None:
        waited = _early(source, key, record, context, int(payload["turn"]), int(payload.get("attempt") or 0))
        return waited if isinstance(waited, Deferred) else {"status": "ok", **waited}
    decisions = fast_path_decisions_repo()
    pending = decisions.pending_flag(source=record.source, thread_id=record.thread_id)
    found = windows(record, after=decisions.last_turn_index(source=record.source, thread_id=record.thread_id))
    if not found:
        if pending is None:
            return {"status": "ok", "scored": 0}
        resumed = _early(source, key, record, context, pending, 0)
        return (
            resumed if isinstance(resumed, Deferred) else {"status": "ok", "scored": 0, "resumed": pending, **resumed}
        )
    scoring = score(found)
    rows, flagged = _rows(record, found, scoring, memory_fast_path_catch_target(), current_llm_context().job_id)
    decisions.record(rows)
    result: dict[str, Any] = {"status": "ok", "scored": len(rows), "flagged": len(flagged)}
    if scoring.skipped_reason:
        result["skipped_reason"] = scoring.skipped_reason
    if not flagged and pending is None:
        return result
    early = _early(source, key, record, context, flagged[-1] if flagged else pending, 0)
    return early if isinstance(early, Deferred) else {**result, **early}
