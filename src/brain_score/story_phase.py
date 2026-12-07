from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from collections.abc import Callable
from typing import Any

import sqlalchemy as sa

from connectors.llm.tape import Tape, current_tape, using_tape
from src.brain_score.recording import MODE_LIVE, MODE_RECORD, MODE_REPLAY, Player, Recorder, RecordingMismatch
from src.brain_testing.context import bind_test_run
from src.observability.llm_context import llm_context
from src.repositories import brain_score_repo, brain_test_data_repo, chat_message_repo, chat_session_repo, users_repo

logger = logging.getLogger(__name__)

MISMATCH = RecordingMismatch.__name__
CHECKED_KINDS = frozenset({"proposal", "held", "stored", "decision_request", "card"})

STORY_CHAT_USD = Decimal("0.07")
STEP_SECONDS = 300
PROPOSE_STRETCH = frozenset({"propose", "judge", "store", "page"})
LOOP = ("analyse", "capture", "propose", "judge", "store")
_MICRO = Decimal("0.000001")
_NOT_CHECKED = "This check is not run yet: it comes with Brain pages for a test run."
Guard = Callable[[str | None, Decimal], "tuple[str, str] | None"]


@dataclass
class _Chat:
    position: int
    thread_id: str
    persona_user_id: str
    messages: list[dict[str, str]]
    started_at: datetime
    checks: list[dict[str, Any]] = field(default_factory=list)


def _rating_taped() -> bool:
    from app.instance_config import get_session_sensitivity_config

    config = get_session_sensitivity_config()
    return config is None or (config.provider == "builtin" and config.builtin_scorer == "llm")


def _mode(set_id: str, digest: str, wanted: str | None) -> str:
    if wanted in (MODE_LIVE, MODE_RECORD):
        return wanted
    recording = brain_score_repo().story_recording(set_id)
    matches = recording is not None and recording["digest"] == digest and recording_fresh(recording)
    return MODE_REPLAY if matches and _rating_taped() else MODE_LIVE


def recording_fresh(recording: dict[str, Any]) -> bool:
    from src.corporate_memory.personal_capture import PERSONAL_LOOKBACK_DAYS

    recorded = recording.get("recorded_at")
    return isinstance(recorded, datetime) and datetime.now(UTC) - recorded < timedelta(days=PERSONAL_LOOKBACK_DAYS)


def story_snapshot(set_id: str, *, mode: str | None = None) -> dict[str, Any] | None:
    story = brain_score_repo().get_story(set_id)
    if story is None:
        return None
    steps = []
    for row in story["steps"]:
        step: dict[str, Any] = {"kind": row["kind"], "checks": row["checks"] or []}
        if row["kind"] == "chat":
            step.update(persona_id=row["persona_id"], messages=row["messages"])
        else:
            step["stretch_to"] = row["stretch_to"]
        steps.append(step)
    return {"digest": story["digest"], "steps": steps, "mode": _mode(set_id, str(story["digest"]), mode)}


def story_chats(story: dict[str, Any] | None) -> int:
    return sum(1 for step in (story or {}).get("steps") or [] if step["kind"] == "chat")


def story_estimate_usd(story: dict[str, Any] | None) -> Decimal:
    if (story or {}).get("mode") == MODE_REPLAY:
        return Decimal(0)
    return STORY_CHAT_USD * story_chats(story)


def _write_chat(position: int, step: dict[str, Any]) -> _Chat:
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL
    from app.chat.types import Surface

    persona = brain_score_repo().get_persona(step["persona_id"]) or {}
    user = users_repo().get_by_id(str(persona.get("user_id") or "")) or {}
    session = chat_session_repo().create_session(user_email=BRAIN_SCORE_RUNNER_USER_EMAIL, surface=Surface.WEB)
    for message in step["messages"]:
        chat_message_repo().append_message(
            session_id=session.id,
            role=message["role"],
            content=message["content"],
            sender_email=user.get("email") if message["role"] == "user" else None,
        )
    return _Chat(
        position=position,
        thread_id=session.id,
        persona_user_id=str(persona.get("user_id") or ""),
        messages=list(step["messages"]),
        started_at=datetime.now(UTC),
        checks=list(step.get("checks") or []),
    )


def _clock(chat: _Chat) -> tuple[datetime, datetime]:
    tape = current_tape()
    clocks: dict[str, list[str]] | None = getattr(tape, "clocks", None)
    key = str(chat.position)
    if clocks is not None and key in clocks:
        start, end = clocks[key]
        return datetime.fromisoformat(start), datetime.fromisoformat(end)
    pinned = (chat.started_at, datetime.now(UTC))
    if isinstance(tape, Recorder):
        tape.clocks[key] = [pinned[0].isoformat(), pinned[1].isoformat()]
    return pinned


def _record(chat: _Chat) -> Any:
    from app.worker.kinds_session_facets import record_from_conversation

    start, end = _clock(chat)
    return record_from_conversation(
        {
            "thread_id": chat.thread_id,
            "messages_json": [
                {"role": m["role"], "content": m["content"], "turn_id": f"story-{index // 2}"}
                for index, m in enumerate(chat.messages)
            ],
            "conversation_start": start,
            "conversation_end": end,
            "turn_count": sum(1 for m in chat.messages if m["role"] == "user"),
            "user_id": chat.persona_user_id,
            "last_run_status": "ok",
        }
    )


def _rated(thread_id: str) -> bool:
    from app.worker.kinds_session_sensitivity import run_session_sensitivity
    from app.worker.registry import Deferred

    try:
        return not isinstance(run_session_sensitivity({"source": "chat", "thread_id": thread_id}), Deferred)
    except Exception:
        logger.warning("brain score story: rating chat %s failed", thread_id, exc_info=True)
        return False


def _analyse(chat: _Chat) -> str:
    from app.worker.kinds_session_facets import analyse_chat_now

    outcome = analyse_chat_now(_record(chat), None, deadline=time.monotonic() + STEP_SECONDS)
    if outcome == "not_ready" and _rated(chat.thread_id):
        outcome = analyse_chat_now(_record(chat), None, deadline=time.monotonic() + STEP_SECONDS)
    return outcome


def _propose(thread_id: str) -> dict[str, Any]:
    from app.worker.kinds_corporate_memory import _improve_conversation
    from app.worker.registry import Deferred

    stats = _improve_conversation({"source": "chat", "thread_id": thread_id})
    if isinstance(stats, Deferred):
        return {"propose": "capture_pending", "proposal_ids": []}
    return {"propose": "done", "proposal_ids": [str(i) for i in stats.get("proposal_ids") or []]}


def _misses() -> int:
    return int(getattr(current_tape(), "missed", 0))


def _run_brain(chats: list[_Chat], stretch: str) -> list[dict[str, Any]]:
    entries = []
    for chat in chats:
        entry: dict[str, Any] = {"thread_id": chat.thread_id}
        missed = _misses()
        try:
            entry["analyse"] = _analyse(chat)
            if entry["analyse"] == "analysed" and stretch in PROPOSE_STRETCH:
                entry.update(_propose(chat.thread_id))
        except Exception as exc:
            logger.exception("brain score story: the Brain failed on chat %s", chat.thread_id)
            entry["error"] = type(exc).__name__
        if _misses() > missed:
            entry["error"] = MISMATCH
        entries.append(entry)
    return entries


def _rows(sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        return [dict(row) for row in conn.execute(sa.text(sql), params).mappings()]


def _proposals(run_id: str, threads: list[str]) -> list[dict[str, Any]]:
    return _rows(
        "SELECT DISTINCT p.id, p.action, p.status, p.payload FROM improvement_proposals p "
        "JOIN improvement_proposal_evidence e ON e.proposal_id = p.id AND e.test_run_id = :run "
        "WHERE p.test_run_id = :run AND e.thread_id = ANY(:threads)",
        {"run": run_id, "threads": threads},
    )


def _stored(run_id: str) -> list[dict[str, Any]]:
    return _rows(
        "SELECT mi.id, mi.shadow_of, r.statement FROM memory_items mi JOIN memory_item_revisions r "
        "ON r.item_id = mi.id AND r.revision = mi.current_revision AND r.test_run_id = :run "
        "WHERE mi.test_run_id = :run AND mi.status = 'active'",
        {"run": run_id},
    )


def _held_to(run_id: str, user_id: str, *, target_type: str | None = None, name: str | None = None) -> int:
    rows = _rows(
        "SELECT h.target_type, h.name FROM brain_test_held h WHERE h.test_run_id = :run "
        "AND h.recipient = :user AND h.effect IN ('notification', 'push')",
        {"run": run_id, "user": user_id},
    )
    return sum(
        1
        for row in rows
        if (target_type is None or row["target_type"] == target_type) and (name is None or row["name"] == name)
    )


def _signals(run_id: str, threads: list[str]) -> int:
    rows = _rows(
        "SELECT count(*) AS n FROM memory_signals s WHERE s.test_run_id = :run AND s.thread_id = ANY(:threads)",
        {"run": run_id, "threads": threads},
    )
    return int(rows[0]["n"]) if rows else 0


def _proposal_kind(proposal: dict[str, Any]) -> str:
    return "conflict" if proposal["action"] == "resolve_conflict" else str(proposal["action"])


def _held_reasons(proposals: list[dict[str, Any]]) -> list[str]:
    from src.corporate_memory.autopilot import held_reason
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    repo = improvement_proposals_repo()
    full = [repo.get(str(p["id"]), reader=MemoryReader.organisation()) for p in proposals]
    return [reason for p in full if p is not None and (reason := held_reason(p))]


def _user_of(persona_id: str) -> str:
    return str((brain_score_repo().get_persona(persona_id) or {}).get("user_id") or "")


def _first_failed_step(run_id: str, entries: list[dict[str, Any]], stretch: str) -> str | None:
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    threads = [e["thread_id"] for e in entries]
    proposals = _proposals(run_id, threads)
    reached = {
        "analyse": all(e.get("analyse") == "analysed" for e in entries),
        "capture": _signals(run_id, threads) > 0,
        "propose": bool(proposals),
        "judge": any(p["status"] not in OPEN_STATUSES for p in proposals),
        "store": bool(_stored(run_id)),
    }
    limit = LOOP.index(stretch) if stretch in LOOP else len(LOOP) - 1
    for step in LOOP[: limit + 1]:
        if not reached[step]:
            if step == "store" and proposals and all(p["status"] == "rejected" for p in proposals):
                return "judge"
            return step
    return None


def _evaluate(check: dict[str, Any], run_id: str, entries: list[dict[str, Any]], stretch: str) -> dict[str, Any]:
    ((kind, expected),) = check.items()
    if kind not in CHECKED_KINDS:
        return {"check": check, "ok": None, "found": _NOT_CHECKED}
    if any(e.get("error") == MISMATCH for e in entries):
        return {"check": check, "ok": False, "found": [], "step_failed": "recording_mismatch"}
    threads = [e["thread_id"] for e in entries]
    ok: bool | None
    if kind == "proposal":
        kinds = sorted({_proposal_kind(p) for p in _proposals(run_id, threads)})
        ok = (not kinds) if expected == "none" else expected in kinds
        found: Any = kinds
    elif kind == "held":
        reasons = _held_reasons(_proposals(run_id, threads))
        ok = bool(reasons) and (not expected.get("reason") or expected["reason"] in reasons)
        found = reasons
    elif kind == "stored":
        statements = [row["statement"] for row in _stored(run_id)]
        ok = any(expected["contains"].casefold() in s.casefold() for s in statements)
        found = statements
    elif kind == "decision_request":
        found = _held_to(run_id, _user_of(expected["to"]), target_type="decision_request")
        ok = found > 0
    elif kind == "card":
        found = _held_to(run_id, _user_of(expected["persona"]), name=expected.get("kind"))
        ok = found > 0
    else:
        return {"check": check, "ok": None, "found": _NOT_CHECKED}
    result: dict[str, Any] = {"check": check, "ok": ok, "found": found}
    if ok is False:
        result["step_failed"] = _first_failed_step(run_id, entries, stretch)
    return result


def _cost(job_id: str | None, since: datetime) -> Decimal:
    if not job_id:
        return Decimal(0)
    from src.repositories import llm_calls_repo

    try:
        spent = llm_calls_repo().cost_usd_by_job([job_id], since=since).get(job_id, 0)
    except Exception:
        logger.exception("brain score story: reading the story's cost failed")
        return Decimal(0)
    return Decimal(str(spent)).quantize(_MICRO, rounding=ROUND_CEILING)


def _speaker(step: dict[str, Any]) -> str:
    return str((brain_score_repo().get_persona(step["persona_id"]) or {}).get("user_id") or "")


def _record_spend(run_id: str, job_id: str | None, story_started: datetime) -> None:
    brain_score_repo().raise_cost_to(run_id, _cost(job_id, story_started))


def _tape(set_id: str, story: dict[str, Any]) -> Tape | None:
    mode = story.get("mode") or MODE_LIVE
    if mode == MODE_RECORD:
        return Recorder()
    if mode != MODE_REPLAY:
        return None
    recording = brain_score_repo().story_recording(set_id)
    same = recording is not None and recording["digest"] == story["digest"] and recording_fresh(recording)
    if not same or recording is None:
        return Player([])
    return Player(list(recording["calls"] or []), dict(recording.get("clocks") or {}))


def _code_version() -> str:
    from app.version import build_tag

    return build_tag()


def play(
    run_id: str, story: dict[str, Any], *, set_id: str, job_id: str | None, guard: Guard
) -> tuple[str, str] | None:
    repo = brain_score_repo()
    if repo.story_results(run_id):
        return None
    tape = _tape(set_id, story)
    stop = _play(run_id, story, tape=tape, job_id=job_id, guard=guard)
    if stop is None and isinstance(tape, Recorder) and guard(None, Decimal(0)) is None:
        repo.save_story_recording(
            set_id,
            digest=str(story["digest"]),
            run_id=run_id,
            code_version=_code_version(),
            calls=tape.calls,
            clocks=tape.clocks,
        )
    return stop


def _play(
    run_id: str, story: dict[str, Any], *, tape: Tape | None, job_id: str | None, guard: Guard
) -> tuple[str, str] | None:
    repo = brain_score_repo()
    replayed = isinstance(tape, Player)
    with bind_test_run(run_id), llm_context(job_id=job_id), using_tape(tape):
        data = brain_test_data_repo().record(run_id, now=datetime.now(UTC))
        story_started = data.get("created_at") or datetime.now(UTC)
        _record_spend(run_id, job_id, story_started)
        pending: list[_Chat] = []
        for position, step in enumerate(story["steps"]):
            if step["kind"] == "chat":
                stop = guard(_speaker(step), Decimal(0))
                if stop is not None:
                    return stop
                pending.append(_write_chat(position, step))
                continue
            stop = guard(None, Decimal(0) if replayed else STORY_CHAT_USD * len(pending))
            if stop is not None:
                return stop
            stretch = str(step["stretch_to"])
            try:
                entries = _run_brain(pending, stretch)
            finally:
                _record_spend(run_id, job_id, story_started)
            for chat in pending:
                own = [e for e in entries if e["thread_id"] == chat.thread_id]
                repo.record_story_result(
                    run_id,
                    chat.position,
                    kind="chat",
                    outcome={"thread_id": chat.thread_id},
                    checks=[_evaluate(c, run_id, own, stretch) for c in chat.checks],
                )
            repo.record_story_result(
                run_id,
                position,
                kind="brain",
                outcome={"to": stretch, "chats": entries},
                checks=[_evaluate(c, run_id, entries, stretch) for c in step.get("checks") or []],
            )
            pending = []
    return None


def summary(run_id: str, mode: str | None = None) -> dict[str, Any] | None:
    results = brain_score_repo().story_results(run_id)
    if not results:
        return None
    checks = [c for row in results for c in row["checks"] or []]
    judged = [c for c in checks if c.get("ok") is not None]
    failed = next((c.get("step_failed") for c in judged if c.get("ok") is False), None)
    mismatched = sum(
        1
        for row in results
        if row["kind"] == "brain"
        for chat in (row["outcome"] or {}).get("chats") or []
        if chat.get("error") == MISMATCH
    )
    return {
        "mode": mode or MODE_LIVE,
        "recording_mismatches": mismatched,
        "checks_ok": sum(1 for c in judged if c["ok"]),
        "checks_total": len(judged),
        "not_checked": len(checks) - len(judged),
        "first_failed_step": failed or ("recording_mismatch" if mismatched else None),
        "steps": [
            {"position": r["position"], "kind": r["kind"], "outcome": r["outcome"], "checks": r["checks"]}
            for r in results
        ],
    }
