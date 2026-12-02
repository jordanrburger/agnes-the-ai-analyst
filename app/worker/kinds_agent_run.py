from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any

from app.chat import agent_job_turns, agent_jobs
from app.worker.registry import ClaimContext, Deferred, HandedOff
from src.repositories.agent_job_protocol_pg import DISPATCHING, NOT_STARTED, TERMINAL, TURN_ERROR, TURN_INTERRUPTED
from src.repositories.agent_runs_pg import RunDispatchRefused

logger = logging.getLogger(__name__)

ADMISSION_RETRY_S = 5
CHAT_UNAVAILABLE_RETRY_S = 15
DISPATCH_STEP_TIMEOUT_S = 600
JOB_SESSION_TAMPERED = "job_session_tampered"
_UNSENT_PROMPT_MESSAGES = {
    "message_too_long": "message exceeds the current character limit",
    "message_empty": "the prompt is empty",
}


class AgentRunBindingMissing(RuntimeError):
    def __init__(self, job_id: str) -> None:
        super().__init__(f"agent_run job {job_id} has no binding; refusing to dispatch it")
        self.job_id = job_id


def _later(seconds: int) -> Deferred:
    return Deferred(run_after=datetime.now(UTC) + timedelta(seconds=seconds))


def _on_loop(loop: asyncio.AbstractEventLoop, coro: Coroutine[Any, Any, Any]) -> Any:
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout=DISPATCH_STEP_TIMEOUT_S)
    except TimeoutError:
        future.cancel()
        raise


async def _tracked_session(manager: Any, created: list[str], **kwargs: Any) -> Any:
    session = await manager.create_session(**kwargs)
    created.append(session.id)
    return session


async def _kill_created(manager: Any, created: list[str]) -> None:
    for chat_id in created:
        await manager.kill(chat_id, reason="agent_job_dispatch_timeout")


def _mark_run_running(job_id: str) -> None:
    try:
        from src.repositories import agent_runs_repo

        agent_runs_repo().mark_running_by_job_id(job_id)
    except Exception:
        logger.warning("agent_run %s: could not mark its run running", job_id, exc_info=True)


def start_agent_run(payload: dict, claim: ClaimContext) -> HandedOff | Deferred:
    repo = agent_jobs.protocol()
    binding = repo.get_binding(claim.job_id)
    if binding is None:
        raise AgentRunBindingMissing(claim.job_id)
    if binding["state"] != NOT_STARTED:
        if binding["state"] == DISPATCHING and agent_jobs.holds_claim(claim.job_id, claim.lease_token):
            agent_jobs.settle_from_outcome(claim.job_id, int(binding["generation"]))
        return HandedOff()
    from app.chat.agent_start_deadline import start_deadline_error, start_deadline_refusal
    from app.chat.copilot_background_runs import hold_worker_root, job_binding
    from app.chat.manager import get_current_chat_loop, get_current_chat_manager
    from app.worker.kinds import JOB_CREATED_AT_PAYLOAD_KEY
    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused

    refusal = start_deadline_refusal(payload.get(JOB_CREATED_AT_PAYLOAD_KEY))
    if refusal is not None:
        agent_jobs.finalize_job(
            {"id": claim.job_id, "payload_json": payload},
            None,
            "failed",
            error=start_deadline_error(refusal),
            lease_token=claim.lease_token,
        )
        return HandedOff()
    from src.artifacts.lifecycle import stops_agent_job

    if stops_agent_job(payload):
        agent_jobs.finalize_job(
            {"id": claim.job_id, "payload_json": payload},
            None,
            "failed",
            error="artifact_status_disabled",
            lease_token=claim.lease_token,
        )
        return HandedOff()
    background = job_binding(claim.job_id)
    if background is not None:
        try:
            root = hold_worker_root(background)
        except BackgroundRunRefused as exc:
            agent_jobs.finalize_job(
                {"id": claim.job_id, "payload_json": payload},
                None,
                "failed",
                error=exc.code,
                lease_token=claim.lease_token,
            )
            return HandedOff()
        else:
            root.release()
    manager, loop = get_current_chat_manager(), get_current_chat_loop()
    if manager is None or loop is None:
        return _later(CHAT_UNAVAILABLE_RETRY_S)
    if not agent_job_turns.admission.try_acquire(claim.job_id):
        return _later(ADMISSION_RETRY_S)
    handed_off = False
    try:
        from app.chat import tool_runtime

        in_process = (
            None
            if background is not None or payload.get("mandate") is not None
            else tool_runtime.in_process_agent(payload.get("agent_id"))
        )
        if in_process is not None:
            handed_off = tool_runtime.dispatch_job(payload, claim, in_process, run_id=binding.get("run_id"))
        else:
            handed_off = _dispatch(manager, loop, payload, claim, run_id=binding.get("run_id"))
    finally:
        if not handed_off:
            agent_job_turns.admission.release(claim.job_id)
    if handed_off:
        _mark_run_running(claim.job_id)
    return HandedOff()


def _dispatch(
    manager: Any, loop: asyncio.AbstractEventLoop, payload: dict, claim: ClaimContext, *, run_id: str | None = None
) -> bool:
    from app.chat import routing
    from app.chat.agent_outcome import mandate_refused_error
    from app.chat.agent_start_deadline import start_deadline_error, start_deadline_refusal
    from app.chat.headless import HeadlessSink, _bind_mandate
    from app.chat.manager import ConcurrencyCapHit, SessionNotFound
    from app.chat.types import Surface
    from app.worker.kinds import (
        CONCURRENCY_CAP_ERROR_PREFIX,
        JOB_CREATED_AT_PAYLOAD_KEY,
        _agent_response_job_timeout_seconds,
        _agent_response_origin,
    )
    from src.repositories.copilot_background_runs_pg import BackgroundRunRefused
    from src.wallet.mandates import MandateRefused, MandateSpec

    repo = agent_jobs.protocol()
    job = {"id": claim.job_id, "payload_json": payload}
    agent_id = payload.get("agent_id")
    owner_email = payload["owner_email"]
    created: list[str] = []
    try:
        session = _on_loop(
            loop,
            _tracked_session(
                manager,
                created,
                user_email=owner_email,
                surface=Surface.API,
                agent_id=agent_id,
                origin=_agent_response_origin(payload),
            ),
        )
        chat_id = session.id
        from app.chat.copilot_background_runs import bind_session

        bind_session(claim.job_id, chat_id)
        refusal = start_deadline_refusal(payload.get(JOB_CREATED_AT_PAYLOAD_KEY), session_id=chat_id)
        if refusal is not None:
            _kill_quietly(manager, loop, chat_id)
            agent_jobs.finalize_job(
                job, None, "failed", error=start_deadline_error(refusal), lease_token=claim.lease_token
            )
            return False
        if payload.get("mandate") is not None:
            _on_loop(
                loop,
                _bind_mandate(
                    manager,
                    chat_id,
                    agent_id,
                    MandateSpec(**payload["mandate"]),
                    payload.get("mandate_id"),
                    _agent_response_job_timeout_seconds(),
                ),
            )
        sink = HeadlessSink()
        _on_loop(loop, manager.attach(chat_id, sink, is_primary=True))
    except BackgroundRunRefused as exc:
        _reap_created(manager, loop, created)
        agent_jobs.finalize_job(job, None, "failed", error=exc.code, lease_token=claim.lease_token)
        return False
    except ConcurrencyCapHit as exc:
        agent_jobs.finalize_job(
            job, None, "failed", error=f"{CONCURRENCY_CAP_ERROR_PREFIX}{exc}", lease_token=claim.lease_token
        )
        return False
    except MandateRefused as exc:
        agent_jobs.finalize_job(job, None, "failed", error=mandate_refused_error(exc), lease_token=claim.lease_token)
        return False
    except TimeoutError:
        _reap_created(manager, loop, created)
        raise

    turn_id = str(uuid.uuid4())
    owner = routing.this_gateway_id()
    try:
        generation = repo.begin_dispatch(
            claim.job_id,
            claim.lease_token,
            chat_id,
            turn_id,
            owner,
            deliveries_for=lambda status: agent_jobs.deliveries_for(job, status),
        )
    except RunDispatchRefused as exc:
        logger.warning("agent_run %s: %s; the prompt was not sent", claim.job_id, exc)
        _kill_quietly(manager, loop, chat_id)
        agent_jobs.after_terminal(claim.job_id)
        return False
    if generation is None:
        _kill_quietly(manager, loop, chat_id)
        return False
    from app.chat.agent_use import AgentUnavailable

    initial_prompt_delivered = False
    try:
        if _on_loop(loop, manager.holds_user_message(chat_id)):
            _fail_unsent(
                repo,
                claim,
                chat_id,
                turn_id,
                generation,
                JOB_SESSION_TAMPERED,
                "a message reached the job's session before its prompt; the prompt was not sent",
            )
            return False
        from app.chat.copilot_background_runs import dispatch_prompt

        prompt = dispatch_prompt(claim.job_id, chat_id, turn_id, payload["prompt"])
        expect_run = getattr(manager, "expect_run", None)
        if run_id and expect_run is not None:
            _on_loop(loop, _expect_run(expect_run, chat_id, turn_id, run_id))
        output_kwargs = (
            {"response_format": payload["response_format"]} if payload.get("response_format") is not None else {}
        )
        _on_loop(
            loop,
            manager.send_user_message(chat_id, prompt, sender_email=owner_email, turn_id=turn_id, **output_kwargs),
        )
        initial_prompt_delivered = True
        drain_updates = getattr(manager, "schedule_background_updates", None)
        if drain_updates is not None:
            _on_loop(loop, drain_updates(claim.job_id))
    except RunDispatchRefused as exc:
        _fail_unsent(
            repo,
            claim,
            chat_id,
            turn_id,
            generation,
            exc.code,
            "the run was cancelled before its prompt was sent; the prompt was not sent",
        )
        return False
    except TimeoutError:
        logger.warning("agent_run %s: a dispatch step timed out after begin_dispatch; resolving", claim.job_id)
        _resolve_uncertain(repo, claim, chat_id, turn_id, generation, "dispatch_timed_out")
        _reap_created(manager, loop, created)
        return False
    except AgentUnavailable as exc:
        _fail_unsent(repo, claim, chat_id, turn_id, generation, exc.code, str(exc))
        _kill_quietly(manager, loop, chat_id)
        return False
    except SessionNotFound as exc:
        _fail_unsent(
            repo,
            claim,
            chat_id,
            turn_id,
            generation,
            "session_not_found",
            str(exc) or "the session was gone before the prompt was sent",
        )
        return False
    except Exception as exc:
        if str(exc) in _UNSENT_PROMPT_MESSAGES:
            _fail_unsent(
                repo,
                claim,
                chat_id,
                turn_id,
                generation,
                str(exc),
                _UNSENT_PROMPT_MESSAGES[str(exc)],
            )
            _kill_quietly(manager, loop, chat_id)
        else:
            logger.warning("agent_run %s: sending the prompt failed; resolving", claim.job_id, exc_info=True)
            _resolve_uncertain(repo, claim, chat_id, turn_id, generation, "dispatch_failed")
        return False
    finally:
        from app.chat.copilot_background_runs import settle_initial_updates

        try:
            settle_initial_updates(
                claim.job_id, chat_id, turn_id, "delivered" if initial_prompt_delivered else "unconfirmed"
            )
        finally:
            _detach_quietly(manager, loop, chat_id, sink)
    if repo.hand_off(claim.job_id, claim.lease_token, generation, owner, agent_job_turns.BINDING_LEASE_S) is not None:
        return True
    binding = repo.get_binding(claim.job_id)
    return binding is not None and binding["state"] != TERMINAL and binding["generation"] == generation


async def _expect_run(expect_run: Any, chat_id: str, turn_id: str, run_id: str) -> None:
    expect_run(chat_id, turn_id, run_id)


def _fail_unsent(
    repo: Any, claim: ClaimContext, chat_id: str, turn_id: str, generation: int, error_kind: str, message: str
) -> None:
    repo.record_outcome(
        chat_id, turn_id, claim.job_id, generation, TURN_ERROR, error_kind=error_kind, error_message=message
    )
    agent_jobs.settle_from_outcome(claim.job_id, generation)


def _resolve_uncertain(
    repo: Any, claim: ClaimContext, chat_id: str, turn_id: str, generation: int, error_kind: str
) -> None:
    repo.record_outcome(chat_id, turn_id, claim.job_id, generation, TURN_INTERRUPTED, error_kind=error_kind)
    agent_jobs.settle_from_outcome(claim.job_id, generation)


def _detach_quietly(manager: Any, loop: asyncio.AbstractEventLoop, chat_id: str, sink: Any) -> None:
    try:
        _on_loop(loop, manager.detach_sink(chat_id, sink))
    except Exception:
        logger.warning("agent_run: could not detach from session %s", chat_id, exc_info=True)


def _reap_created(manager: Any, loop: asyncio.AbstractEventLoop, created: list[str]) -> None:
    try:
        _on_loop(loop, _kill_created(manager, created))
    except Exception:
        logger.warning("agent_run: could not kill the sessions of a timed-out dispatch %s", created, exc_info=True)


def _kill_quietly(manager: Any, loop: asyncio.AbstractEventLoop, chat_id: str) -> None:
    try:
        _on_loop(loop, manager.kill(chat_id, reason="agent_job_superseded"))
    except Exception:
        logger.warning("agent_run: could not kill the superseded session %s", chat_id, exc_info=True)


def run_agent_job_sweep(payload: dict) -> dict:
    return agent_jobs.sweep(payload)
