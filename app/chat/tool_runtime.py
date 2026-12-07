from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.chat.tool_runtime_turn import ToolTurn, TurnOutcome

logger = logging.getLogger(__name__)

RUNTIME_SANDBOX = "sandbox"
RUNTIME_TOOLS = "tools"
RUNTIMES = (RUNTIME_SANDBOX, RUNTIME_TOOLS)
RUN_REVIEW_OFF = "off"
RUN_REVIEW_BACKGROUND = "background"
RUN_REVIEW_ALWAYS = "always"
RUN_REVIEWS = (RUN_REVIEW_OFF, RUN_REVIEW_BACKGROUND, RUN_REVIEW_ALWAYS)
RESULT_POLL_S = 2.0
BINDING_RENEW_S = 60.0
RUN_THREADS = 32

_runs = ThreadPoolExecutor(max_workers=RUN_THREADS, thread_name_prefix="agent-tools")
_running_lock = threading.Lock()
_running: dict[str, set[str]] = {}


def tools_runtime_available() -> bool:
    from connectors.llm.runtime import runtime_enabled
    from src.repositories import use_pg

    return use_pg() and runtime_enabled()


def stored_runtime(agent: dict[str, Any] | None) -> str:
    value = (agent or {}).get("runtime")
    return value if value in RUNTIMES else RUNTIME_SANDBOX


def effective_runtime(agent: dict[str, Any] | None) -> str:
    if stored_runtime(agent) == RUNTIME_TOOLS and tools_runtime_available():
        return RUNTIME_TOOLS
    return RUNTIME_SANDBOX


def runs_in_process(agent: dict[str, Any] | None) -> bool:
    return effective_runtime(agent) == RUNTIME_TOOLS


def stored_run_review(agent: dict[str, Any] | None) -> str:
    value = (agent or {}).get("run_review")
    return value if value in RUN_REVIEWS else RUN_REVIEW_OFF


def effective_run_review(agent: dict[str, Any] | None) -> str:
    from connectors.llm.routing import routing_enabled

    if routing_enabled() and runs_in_process(agent):
        return stored_run_review(agent)
    return RUN_REVIEW_OFF


def reviews_run(agent: dict[str, Any] | None, *, background: bool) -> bool:
    mode = effective_run_review(agent)
    return mode == RUN_REVIEW_ALWAYS or (mode == RUN_REVIEW_BACKGROUND and background)


def in_process_agent(agent_id: str | None) -> dict[str, Any] | None:
    if not agent_id or not tools_runtime_available():
        return None
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id, include_managed=True)
    if agent is None or agent.get("deleted_at") is not None or stored_runtime(agent) != RUNTIME_TOOLS:
        return None
    return agent


def refuse_scoring(session: Any, user_email: str | None = None) -> None:
    from app.auth.scoring_identity import is_scoring_runner, session_is_scoring

    if is_scoring_runner(user_email) or session_is_scoring(session):
        raise ValueError("scoring_requires_sandbox")


def open_session(
    *,
    user_email: str,
    agent: dict[str, Any],
    origin: str | None = None,
    delegation_depth: int = 0,
    delegated_from: str | None = None,
    private: bool = False,
) -> Any:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo
    from src.voice.instructions import assert_email_may_use

    assert_email_may_use(user_email, agent["id"])
    link: dict[str, Any] = {}
    if delegated_from is not None:
        link["delegated_from"] = delegated_from
    if private:
        link["private"] = True
    return chat_session_repo().create_session(
        user_email=user_email,
        surface=Surface.API,
        agent_id=agent["id"],
        delegation_depth=delegation_depth,
        origin=origin,
        **link,
    )


def chat_config() -> Any:
    from app.chat.config import load_chat_config
    from app.secrets import _state_dir

    return load_chat_config(_state_dir() / "instance.yaml")


def running_session_ids(user_email: str) -> set[str]:
    with _running_lock:
        return set(_running.get(user_email, ()))


def _leased_chat_ids(user_email: str) -> set[str]:
    from app.chat.manager import foreign_lease_session_ids
    from app.chat.persistence import ChatRepository
    from app.chat.session_status import session_counts_toward_cap

    try:
        ids = foreign_lease_session_ids(ChatRepository(None), user_email)
        return {chat_id for chat_id in ids if session_counts_toward_cap(chat_id, None)}
    except Exception:
        logger.warning("tool runtime: the running chats of %s could not be counted", user_email, exc_info=True)
        return set()


def _reserve(user_email: str, session_id: str, cap: int, chats: set[str]) -> None:
    from app.chat.manager import ConcurrencyCapHit

    with _running_lock:
        active = chats | _running.get(user_email, set())
        if len(active) >= cap:
            raise ConcurrencyCapHit(
                f"user {user_email} has {len(active)} active sessions; cap = {cap}",
                active=len(active),
                cap=cap,
                session_ids=tuple(sorted(active)),
            )
        _running.setdefault(user_email, set()).add(session_id)


async def _reserve_with_manager(manager: Any, user_email: str, session_id: str, cap: int) -> None:
    async with manager.cap_lock(user_email):
        _reserve(user_email, session_id, cap, manager.cap_counted_session_ids(user_email))


def take_slot(user_email: str, session_id: str, config: Any) -> Callable[[], None]:
    from app.chat.config import concurrency_cap_for
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager

    cap = concurrency_cap_for(config, user_email)
    manager, loop = get_current_chat_manager(), get_current_chat_loop()
    if manager is None or loop is None or not loop.is_running():
        _reserve(user_email, session_id, cap, _leased_chat_ids(user_email))
    else:
        asyncio.run_coroutine_threadsafe(_reserve_with_manager(manager, user_email, session_id, cap), loop).result()

    def release() -> None:
        with _running_lock:
            running = _running.get(user_email, set())
            running.discard(session_id)
            if not running:
                _running.pop(user_email, None)

    return release


def admit(user_email: str, chat_id: str, prompt: str) -> Callable[[], None]:
    from app.chat.manager import enforce_sender_limits
    from app.chat.persistence import ChatRepository
    from app.chat.tool_runtime_turn import ENGINE
    from connectors.llm.runtime import run_coroutine

    config = chat_config()
    repo = ChatRepository(None)
    run_coroutine(lambda: enforce_sender_limits(repo, config, user_email, chat_id, text=prompt, harness=ENGINE))
    return take_slot(user_email, chat_id, config)


def tool_turn(
    agent: dict[str, Any],
    session_id: str,
    turn_id: str,
    prompt: str,
    caller_email: str,
    *,
    background: bool = False,
    **ids: str | None,
) -> ToolTurn:
    from app.chat.tool_runtime_turn import ToolTurn
    from src.repositories import users_repo

    caller = users_repo().get_by_email(caller_email)
    if caller is None:
        raise LookupError(f"no user {caller_email!r} to run agent {agent.get('id')} for")
    return ToolTurn(
        agent=agent,
        session_id=session_id,
        turn_id=turn_id,
        prompt=prompt,
        caller_id=str(caller["id"]),
        caller_email=caller_email,
        run_id=ids.get("run_id"),
        job_id=ids.get("job_id"),
        background=background,
    )


def record_prompt(
    turn: ToolTurn,
    *,
    sender_agent_id: str | None = None,
    sender_session_id: str | None = None,
    client_msg_id: str | None = None,
) -> None:
    from app.chat.audit import write_audit
    from app.chat.manager import _fenced_by_agent, _record_message_sent, emit_chat_message_event
    from app.chat.types import Surface
    from src.repositories import chat_message_repo

    with _fenced_by_agent(turn.agent.get("id")):
        message = chat_message_repo().append_message(
            session_id=turn.session_id,
            role="user",
            content=turn.prompt,
            sender_email=turn.caller_email,
            turn_id=turn.turn_id,
            sender_agent_id=sender_agent_id,
            sender_session_id=sender_session_id,
            client_msg_id=client_msg_id,
        )
    chars = len(turn.prompt)
    write_audit(
        user_email=turn.caller_email,
        action="chat.user_message",
        details={"session_id": turn.session_id, "chars": chars},
    )
    _record_message_sent(
        turn.session_id, Surface.API, turn.caller_email, getattr(message, "id", None), chars, turn.turn_id
    )
    emit_chat_message_event(chat_id=turn.session_id, surface=Surface.API.value, sender=turn.caller_email)


def memory_text(turn: ToolTurn) -> str:
    from app.chat.memory_rules import (
        decisions_payload,
        record_session_decision_delivery,
        record_session_memory_delivery,
    )
    from app.chat.session_memory import organisation_rule_files, select_session_memory, session_memory_members
    from src.memory_rules import DECISIONS_FILENAME
    from src.repositories import chat_session_repo, users_repo

    session = chat_session_repo().get_session(turn.session_id)
    if session is None:
        return ""
    person = users_repo().get_by_email(session.user_email)
    owner = dict(person) if person is not None else None
    selection = select_session_memory(session, owner)
    started = getattr(session, "started_at", None)
    decisions = None if selection.subject is None else decisions_payload(selection.subject, session.user_email, started)
    members = session_memory_members(session, owner, decisions, selection=selection)
    files = organisation_rule_files(selection, decisions)
    if files:
        record_session_memory_delivery(session, owner=owner, selection=selection)
        record_session_decision_delivery(session, selection.subject, owner, rendered=files.get(DECISIONS_FILENAME))
    return "".join(f"\n\n---\n\n{body.decode('utf-8').strip()}\n" for _path, body in sorted(members.items()))


def execute(turn: ToolTurn) -> TurnOutcome:
    from app.chat.agent_profile import record_snapshot, tool_runtime_prompt
    from app.chat.tool_runtime_turn import run_turn, turn_limits
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(turn.session_id)
    refuse_scoring(session, turn.caller_email)
    record_snapshot(turn.session_id, turn.agent, turn.caller_email)
    instructions = tool_runtime_prompt(turn.agent, user_email=turn.caller_email, session=session)
    try:
        instructions += memory_text(turn)
    except Exception:
        logger.warning("tool runtime: memory for session %s could not be delivered", turn.session_id, exc_info=True)
    return run_turn(turn, limits=turn_limits(turn.agent), instructions=instructions)


def offer_shadow(turn: ToolTurn, outcome: TurnOutcome) -> None:
    try:
        from app.chat.run_shadow import offer

        offer(turn, outcome)
    except Exception:
        logger.warning("tool runtime: turn %s could not be offered for a shadow run", turn.turn_id, exc_info=True)


def message_fields(outcome: TurnOutcome) -> dict[str, Any]:
    from app.chat.manager import TURN_FAILED_REASON
    from app.chat.message_parts import parts_to_tool_calls

    tool_calls = parts_to_tool_calls(outcome.parts) or []
    if outcome.error_kind:
        marker = {
            "interrupted": True,
            "reason": TURN_FAILED_REASON,
            "error_kind": outcome.error_kind,
            "error_message": outcome.error_message or outcome.error_kind,
        }
        tool_calls = [marker, *tool_calls]
    return {
        "content": outcome.answer,
        "tool_calls": tool_calls or None,
        "parts": outcome.parts,
        "tokens_in": outcome.tokens["input_tokens"],
        "tokens_out": outcome.tokens["output_tokens"],
        "cache_read_tokens": outcome.tokens["cache_read_tokens"],
        "cache_creation_tokens": outcome.tokens["cache_creation_tokens"],
        "llm_calls": outcome.llm_calls,
        "llm_duration_ms": outcome.llm_duration_ms,
        "model": outcome.model,
        "spend_usd": outcome.spend_usd,
    }


def record_end(turn: ToolTurn, outcome: TurnOutcome) -> None:
    from app.chat.agent_run_chat import record_turn_end_frame
    from app.chat.tool_runtime_turn import ENGINE

    record_turn_end_frame(
        turn.session_id,
        turn.run_id,
        {"type": "run_end", "turn_id": turn.turn_id, "seq": 1, "engine": ENGINE, "facts": outcome.end_facts},
    )


def record_answer(turn: ToolTurn, outcome: TurnOutcome) -> None:
    from src.repositories import chat_message_repo

    chat_message_repo().append_message(
        session_id=turn.session_id, role="assistant", turn_id=turn.turn_id, **message_fields(outcome)
    )
    record_end(turn, outcome)


def run_result(turn: ToolTurn, outcome: TurnOutcome | None) -> dict[str, Any]:
    from src.agent_runs import COMPLETION_EXECUTOR_END, COMPLETION_UNVERIFIED

    result: dict[str, Any] = {
        "chat_id": turn.session_id,
        "turn_id": turn.turn_id,
        "runtime": RUNTIME_TOOLS,
        "answer": outcome.answer if outcome is not None else "",
        "timed_out": outcome is None,
        "turn_ended": outcome is not None,
        "error": None,
        "completion": COMPLETION_EXECUTOR_END if outcome is not None else COMPLETION_UNVERIFIED,
    }
    if outcome is not None and outcome.error_kind:
        result["error"] = {"kind": outcome.error_kind, "message": outcome.error_message or outcome.error_kind}
    if outcome is not None and outcome.review is not None:
        result["review"] = outcome.review
    if outcome is not None and outcome.unattended_denials:
        result["unattended_denials"] = outcome.unattended_denials
        result["unattended_denied_tool"] = outcome.unattended_denied_tool
    return result


def _run_and_record(turn: ToolTurn) -> TurnOutcome:
    try:
        outcome = execute(turn)
    except Exception as exc:
        logger.warning("tool runtime: agent %s turn %s crashed", turn.agent.get("id"), turn.turn_id, exc_info=True)
        outcome = crashed_outcome(turn, exc)
    record_answer(turn, outcome)
    offer_shadow(turn, outcome)
    return outcome


def _run_released(turn: ToolTurn, release: Callable[[], None]) -> TurnOutcome:
    try:
        return _run_and_record(turn)
    finally:
        release()


def crashed_outcome(turn: ToolTurn, exc: BaseException) -> TurnOutcome:
    from app.chat.tool_runtime_turn import TurnOutcome, model_for

    return TurnOutcome(
        answer="",
        parts=None,
        model=model_for(turn.agent),
        tokens={"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_creation_tokens": 0},
        llm_calls=0,
        llm_duration_ms=0,
        error_kind="turn_crashed",
        error_message=f"The run stopped on an internal error: {type(exc).__name__}",
        end_facts={
            "terminal_observed": True,
            "result_subtype": "error_during_execution",
            "local_cause": "turn_crashed",
        },
    )


async def run_one_shot(
    *,
    user_email: str,
    agent: dict[str, Any],
    prompt: str,
    timeout_s: float,
    origin: str | None = None,
    start_guard: Callable[[str | None], None] | None = None,
    bind_run: Callable[[str, str], str] | None = None,
    run_id: str | None = None,
    on_session_created: Callable[[str], None] | None = None,
    session: Any = None,
    background: bool = False,
) -> dict[str, Any]:
    from src.repositories import chat_session_repo
    from src.repositories.agent_runs_pg import BIND_DISPATCHABLE, RunDispatchRefused

    refuse_scoring(session, user_email)
    if start_guard is not None:
        start_guard(None)
    if session is None:
        session = await asyncio.to_thread(open_session, user_email=user_email, agent=agent, origin=origin)
    chat_id = session.id
    turn_id = str(uuid.uuid4())
    release: Callable[[], None] | None = None
    try:
        if on_session_created is not None:
            await asyncio.to_thread(on_session_created, chat_id)
        release = await asyncio.to_thread(admit, user_email, chat_id, prompt)
        if start_guard is not None:
            start_guard(chat_id)
        if bind_run is not None:
            bound = await asyncio.to_thread(bind_run, chat_id, turn_id)
            if bound not in BIND_DISPATCHABLE:
                raise RunDispatchRefused(bound)
        turn = await asyncio.to_thread(
            partial(tool_turn, agent, chat_id, turn_id, prompt, user_email, run_id=run_id, background=background)
        )
        await asyncio.to_thread(record_prompt, turn)
    except (Exception, asyncio.CancelledError):
        if release is not None:
            release()
        await asyncio.to_thread(chat_session_repo().archive_session, chat_id)
        raise
    task = asyncio.wrap_future(_runs.submit(_run_released, turn, release))
    done, _ = await asyncio.wait({task}, timeout=timeout_s)
    return run_result(turn, task.result() if done else None)


def _turn_result(chat_id: str, turn_id: str) -> dict[str, Any] | None:
    from app.chat.manager import TURN_FAILED_REASON
    from app.chat.tool_runtime_turn import unattended_denials
    from src.agent_runs import turn_review
    from src.repositories import chat_message_repo

    message = chat_message_repo().assistant_message_for_turn(chat_id, turn_id)
    if message is None:
        return None
    marker = next(
        (
            call
            for call in getattr(message, "tool_calls", None) or []
            if isinstance(call, dict) and call.get("interrupted") and call.get("reason") == TURN_FAILED_REASON
        ),
        None,
    )
    denials, denied_tool = unattended_denials(getattr(message, "parts", None))
    denied = {"unattended_denials": denials, "unattended_denied_tool": denied_tool} if denials else {}
    content = getattr(message, "content", None) or ""
    if marker is not None and not content.strip():
        kind = str(marker.get("error_kind") or "turn_failed")
        error = {"kind": kind, "message": str(marker.get("error_message") or kind)}
        return {"answer": None, "error": error, **denied}
    review = turn_review(chat_id, turn_id)
    return {"answer": content, "error": None, **denied, **({"review": review} if review is not None else {})}


async def await_result(*, chat_id: str, turn_id: str | None, timeout_s: float) -> dict[str, Any]:
    from src.agent_runs import COMPLETION_EXECUTOR_END

    if not turn_id:
        return {
            "chat_id": chat_id,
            "answer": None,
            "timed_out": False,
            "error": {"kind": "turn_unknown", "message": "the run's turn is unknown, so its answer cannot be found"},
        }
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while True:
        found = await asyncio.to_thread(_turn_result, chat_id, turn_id)
        if found is not None:
            return {"chat_id": chat_id, "timed_out": False, "completion": COMPLETION_EXECUTOR_END, **found}
        remaining = deadline - loop.time()
        if remaining <= 0:
            return {"chat_id": chat_id, "answer": None, "timed_out": True, "error": None}
        await asyncio.sleep(min(RESULT_POLL_S, remaining))


def dispatch_job(payload: dict, claim: Any, agent: dict[str, Any], *, run_id: str | None = None) -> bool:
    from app.chat import agent_job_turns, agent_jobs, routing
    from app.chat.agent_outcome import SENDER_LIMIT_MESSAGES, sender_limit_error
    from app.chat.agent_use import AgentUnavailable
    from app.chat.manager import ConcurrencyCapHit
    from app.worker.kinds import CONCURRENCY_CAP_ERROR_PREFIX, _agent_response_origin
    from app.worker.kinds_agent_run import _fail_unsent
    from src.repositories import chat_session_repo
    from src.repositories.agent_job_protocol_pg import TERMINAL
    from src.repositories.agent_runs_pg import RunDispatchRefused

    repo = agent_jobs.protocol()
    job = {"id": claim.job_id, "payload_json": payload}
    session = open_session(user_email=payload["owner_email"], agent=agent, origin=_agent_response_origin(payload))
    try:
        release = admit(payload["owner_email"], session.id, payload["prompt"])
    except (ConcurrencyCapHit, RuntimeError) as exc:
        chat_session_repo().archive_session(session.id)
        if isinstance(exc, ConcurrencyCapHit):
            error = f"{CONCURRENCY_CAP_ERROR_PREFIX}{exc}"
        elif str(exc) in SENDER_LIMIT_MESSAGES:
            error = sender_limit_error(str(exc), session.id)
        else:
            error = str(exc)
        agent_jobs.finalize_job(job, None, "failed", error=error, lease_token=claim.lease_token)
        return False
    turn_id = str(uuid.uuid4())
    owner = routing.this_gateway_id()
    try:
        generation = repo.begin_dispatch(
            claim.job_id,
            claim.lease_token,
            session.id,
            turn_id,
            owner,
            deliveries_for=lambda status: agent_jobs.deliveries_for(job, status),
        )
    except RunDispatchRefused as exc:
        logger.warning("agent_run %s: %s; the prompt was not sent", claim.job_id, exc)
        release()
        chat_session_repo().archive_session(session.id)
        agent_jobs.after_terminal(claim.job_id)
        return False
    if generation is None:
        release()
        chat_session_repo().archive_session(session.id)
        return False
    try:
        turn = tool_turn(
            agent,
            session.id,
            turn_id,
            payload["prompt"],
            payload["owner_email"],
            job_id=claim.job_id,
            run_id=run_id,
            background=True,
        )
        record_prompt(turn)
    except AgentUnavailable as exc:
        release()
        _fail_unsent(repo, claim, session.id, turn_id, generation, exc.code, str(exc))
        return False
    except Exception as exc:
        logger.warning("agent_run %s: the prompt could not be recorded", claim.job_id, exc_info=True)
        release()
        _fail_unsent(repo, claim, session.id, turn_id, generation, "dispatch_failed", str(exc) or "dispatch_failed")
        return False
    if repo.hand_off(claim.job_id, claim.lease_token, generation, owner, agent_job_turns.BINDING_LEASE_S) is None:
        binding = repo.get_binding(claim.job_id)
        if binding is None or binding["state"] == TERMINAL or binding["generation"] != generation:
            release()
            return False
    threading.Thread(
        target=_run_bound,
        args=(turn, int(generation), owner, release),
        name=f"agent-tools-{claim.job_id[:12]}",
        daemon=True,
    ).start()
    return True


def _renew_binding(job_id: str, generation: int, owner: str, stop: threading.Event) -> None:
    from app.chat import agent_job_turns, agent_jobs

    while not stop.wait(BINDING_RENEW_S):
        try:
            if not agent_jobs.protocol().renew(job_id, generation, owner, agent_job_turns.BINDING_LEASE_S):
                logger.warning("agent_run %s: lost its binding while the tools runtime ran it", job_id)
                return
        except Exception:
            logger.warning("agent_run %s: renewing the binding lease failed", job_id, exc_info=True)


def _run_bound(turn: ToolTurn, generation: int, owner: str, release: Callable[[], None]) -> None:
    from app.chat import agent_job_turns, agent_jobs
    from src.repositories.agent_job_protocol_pg import TURN_ERROR

    job_id = str(turn.job_id)
    stop = threading.Event()
    threading.Thread(target=_renew_binding, args=(job_id, generation, owner, stop), daemon=True).start()
    try:
        try:
            outcome = execute(turn)
        except Exception as exc:
            logger.warning("tool runtime: agent_run %s crashed", job_id, exc_info=True)
            outcome = crashed_outcome(turn, exc)
        repo = agent_jobs.protocol()
        written = repo.record_final_answer(
            turn.session_id,
            turn.turn_id,
            job_id,
            generation,
            unattended_denials=outcome.unattended_denials or None,
            unattended_denied_tool=outcome.unattended_denied_tool,
            error_kind=outcome.error_kind,
            error_message=outcome.error_message,
            **message_fields(outcome),
        )
        if written is None:
            repo.record_outcome(
                turn.session_id,
                turn.turn_id,
                job_id,
                generation,
                TURN_ERROR,
                error_kind=outcome.error_kind or "outcome_not_recorded",
                error_message=outcome.error_message,
            )
        record_end(turn, outcome)
        agent_jobs.settle_from_outcome(job_id, generation, completion_verified=True)
        if written is not None:
            offer_shadow(turn, outcome)
    except Exception:
        logger.warning("tool runtime: agent_run %s could not be settled; the sweep resolves it", job_id, exc_info=True)
    finally:
        stop.set()
        release()
        agent_job_turns.admission.release(job_id)
