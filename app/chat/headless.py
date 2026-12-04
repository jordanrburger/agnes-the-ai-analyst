"""Headless (no-WebSocket) one-shot chat runs — Task 9's
``POST /api/v1/agents/{slug}/responses``.

``HeadlessSink`` is a duck-typed frame sink (``send_json``/``close``,
exactly what ``ChatManager.attach``/``_broadcast`` expect — see
``app/chat/manager.py``) that collects a single turn's frames in memory
instead of writing them to a live WebSocket.

**Frame shape note (verified against ``app/chat/manager.py``, not
assumed):** the task brief's sketch reads an ``assistant_message`` frame's
``text``/``content`` field. The real frame — see
``_pump_frames``'s (the loop behind ``_pump_subprocess_to_ws``)
``self._repo.append_message(... content=frame.get("content", "") ...)`` and ``add_sink``'s history-replay frames
(``{"type": "assistant_message", "content": ..., "sender_email": ...}``)
— only ever carries the text under ``content``, never ``text``. This
sink reads ``content`` only (no ``text`` fallback) to match the real
producer exactly; a differently-shaped duck-typed frame from some future
producer would just leave ``answer`` at its previous value rather than
raise.

Turn completion is the ``"done"`` frame type (``manager.py``'s
``_pump_frames``, ``ftype == "done"`` branch) — NOT
``assistant_message`` itself, since a turn can in principle emit more than
one frame before the runner signals it's finished (e.g. tool calls interleave
with the answer). ``done_event`` is only set on ``"done"``.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Optional

from app.chat import routing
from app.chat.types import Surface
from src.agent_runs import COMPLETION_UNVERIFIED, COMPLETIONS
from src.repositories.agent_runs_pg import RunDispatchRefused
from src.wallet.mandates import MandateSpec

if TYPE_CHECKING:
    from app.auth.scoring_identity import ScoringBinding

logger = logging.getLogger(__name__)

_MANDATE_GRACE_S = 3600
_OBSERVE_POLL_S = 3.0
_TURN_RESULT_FRAMES = frozenset({"assistant_message", "error", "done"})


def _unattended_fields(live: Any) -> dict[str, Any]:
    """The turn's ``ChatManager._resolve_if_unattended`` denial count, off
    ``live`` — empty when there were none, so a caller's ``.get(...)`` reads
    the same as before this existed. ``live`` is duck-typed and may be a test
    double with neither attribute, hence ``getattr`` with a default rather
    than a plain access.
    """
    if live is None:
        return {}
    denials = getattr(live, "turn_unattended_denials", 0) or 0
    if not denials:
        return {}
    return {
        "unattended_denials": denials,
        "unattended_denied_tool": getattr(live, "turn_unattended_denied_tool", None),
    }


class HeadlessSink:
    """Duck-typed frame sink (``send_json``/``close``) collecting a
    one-shot run's frames in memory.

    ``answer`` tracks the most recent ``assistant_message`` frame's
    ``content`` seen so far — for a normal one-shot turn there is exactly
    one, but taking "most recent" rather than "first" is harmless and
    matches how a live WS client would render sequential frames.
    """

    def __init__(self, expected_turn_id: str | None = None) -> None:
        self.frames: list[dict] = []
        self.done_event = asyncio.Event()
        self.answer: str = ""
        self.expected_turn_id = expected_turn_id
        self.turn_done = False
        self.completion: str | None = None
        self.done_turn_id: str | None = None
        #: The last ``error`` frame's ``{kind, message}`` — an engine failure,
        #: a crashed runner, a budget cap. A turn can end with ``done`` after
        #: one and no answer at all; without this the caller could not tell
        #: that from a turn that simply answered nothing.
        self.error: Optional[dict] = None

    async def send_json(self, frame: dict) -> None:
        self.frames.append(frame)
        if (
            self.expected_turn_id is not None
            and frame.get("type") in _TURN_RESULT_FRAMES
            and frame.get("turn_id") not in (None, self.expected_turn_id)
        ):
            return
        if frame.get("type") == "assistant_message":
            content = frame.get("content")
            if content:
                self.answer = content
        if frame.get("type") == "error":
            kind = str(frame.get("kind") or "error")
            self.error = {"kind": kind, "message": str(frame.get("message") or kind)}
        if frame.get("type") == "done":
            if self.turn_done and self.done_turn_id == frame.get("turn_id"):
                return
            self.turn_done = True
            self.completion = frame.get("completion")
            self.done_turn_id = frame.get("turn_id")
            self.done_event.set()

    def verified_completion(self) -> str:
        if self.expected_turn_id is None or not self.turn_done or self.done_turn_id != self.expected_turn_id:
            return COMPLETION_UNVERIFIED
        return self.completion if self.completion in COMPLETIONS else COMPLETION_UNVERIFIED

    async def close(self) -> None:
        # Mirrors a live WS's disconnect: unblock any waiter rather than
        # hang forever if the sink is torn down (e.g. session killed)
        # before a "done" frame ever arrived.
        self.done_event.set()


@asynccontextmanager
async def _harvest_gate(manager: Any, chat_id: str) -> AsyncIterator[None]:
    """The manager's per-session harvest mutex, or a no-op when the manager
    shape has none (a fake, or one that predates ``harvest_gate``) — the same
    degrade-rather-than-fail posture the rest of this module takes towards
    duck-typed managers."""
    gate = getattr(manager, "harvest_gate", None)
    if gate is None:
        yield
        return
    async with gate(chat_id):
        yield


async def _harvest_after_turn(
    manager,
    chat_id: str,
    agent_id: Optional[str],
    owner_user_id: Optional[str],
) -> None:
    """Best-effort artifact harvest for a one-shot turn that just completed
    (C4, V1b Task 5) — fired from :func:`_wait_for_sink` right after the
    ``"done"`` frame lands, BEFORE the sink detaches (so the sandbox handle
    is guaranteed still live; detach only starts the pause/linger countdown,
    it doesn't tear anything down synchronously, but harvesting before it
    rather than after removes any race with that countdown entirely).

    No-ops when ``owner_user_id`` is unknown (older/other call sites that
    don't thread it through) or when the manager has no live handle for
    this session (already torn down, or never spawned — e.g. the sink's
    ``close()`` fired ``done_event`` without a real run). Never raises —
    a harvest failure must not turn a successful chat turn into a 500.

    Runs under the manager's per-session harvest gate
    (``ChatManager.harvest_gate``, PR #2487 review): the same ``done`` frame
    that brings us here also fires the manager's own turn-end harvest, and a
    delete can land on top of both. Without the shared gate all of them list
    ``outputs/`` before any has written its rows and each inserts an
    ``agent_artifacts`` row for the same object key — a duplicate deliverable
    that also spends the session's file budget twice. The live lookup happens
    INSIDE the gate so this path reads the sandbox only once it owns it.
    """
    if owner_user_id is None:
        return
    list_live = getattr(manager, "list_live", None)
    if list_live is None:
        return
    try:
        from app.chat.artifact_harvest import caps_from_manager, harvest_session_artifacts

        async with _harvest_gate(manager, chat_id):
            live = next((entry for entry in list_live() if entry.chat_id == chat_id), None)
            if live is None or live.handle is None:
                return
            await harvest_session_artifacts(
                chat_id,
                agent_id,
                owner_user_id,
                live.handle,
                turn_id=live.turn_id,
                **caps_from_manager(manager),
            )
    except Exception:
        logger.exception("headless: artifact harvest failed for %s — continuing", chat_id)


async def _wait_for_sink(
    manager,
    chat_id: str,
    sink: "HeadlessSink",
    timeout_s: int,
    *,
    agent_id: Optional[str] = None,
    owner_user_id: Optional[str] = None,
) -> bool:
    """Await ``sink.done_event`` up to ``timeout_s``, always detaching the
    sink afterward. Returns ``True`` if the wait timed out.

    Detaching on timeout is deliberate, not a "give up on the run" signal —
    the sandbox keeps running the turn regardless (see the module
    docstring's timeout-vs-kill contract). ``ChatManager.detach_sink``
    starts the normal linger→pause countdown when this was the last sink;
    a later re-``attach()`` (the sync-timeout-degrades-to-background-job
    path in ``app.api.agent_runtime``) cancels that countdown the same way
    a reconnecting WS client would.

    On a genuine (non-timeout) completion, harvests any artifacts the turn
    produced (:func:`_harvest_after_turn`) before detaching — a timed-out
    wait does NOT harvest, since the turn isn't actually done yet (the
    caller either degrades to a background job that resumes waiting on the
    same session, or gives up; either way there is nothing to harvest yet).
    """
    timed_out = False
    try:
        await asyncio.wait_for(sink.done_event.wait(), timeout=timeout_s)
        await _harvest_after_turn(manager, chat_id, agent_id, owner_user_id)
    except asyncio.TimeoutError:
        timed_out = True
    finally:
        try:
            await manager.detach_sink(chat_id, sink)
        except Exception:
            logger.exception("headless: detach_sink failed for %s — sink leak, non-fatal", chat_id)
    return timed_out


async def _bind_mandate(
    manager,
    chat_id: str,
    agent_id: str | None,
    mandate: MandateSpec,
    mandate_id: str | None,
    timeout_s: int,
) -> None:
    from src.wallet.mandates import MandateRefused, bind_mandate_to_session

    try:
        if agent_id is None:
            raise MandateRefused("agent_required", 422, "a Spending Mandate needs an agent run")
        bind_mandate_to_session(
            mandate,
            agent_id,
            chat_id,
            expires_at=datetime.now(UTC) + timedelta(seconds=timeout_s + _MANDATE_GRACE_S),
            mandate_id=mandate_id,
        )
    except Exception:
        try:
            await manager.kill(chat_id, reason="mandate_refused")
        except Exception:
            logger.exception("headless: kill after a refused mandate failed for %s", chat_id)
        raise


async def run_one_shot(
    manager,
    *,
    user_email: str,
    agent_id: Optional[str],
    prompt: str,
    timeout_s: int,
    owner_user_id: Optional[str] = None,
    profile: Optional[str] = None,
    origin: Optional[str] = None,
    mandate: MandateSpec | None = None,
    mandate_id: str | None = None,
    start_guard: Callable[[str | None], None] | None = None,
    bind_run: Callable[[str, str], str] | None = None,
    run_id: str | None = None,
    memory_off: bool = False,
    on_session_created: Callable[[str], None] | None = None,
    response_format: dict[str, Any] | None = None,
    profile_context_json: dict[str, Any] | None = None,
    background: bool = False,
    scoring: ScoringBinding | None = None,
) -> dict[str, Any]:
    """Create a FRESH session, send ``prompt``, and wait up to
    ``timeout_s`` seconds for the turn to complete.

    Returns ``{"chat_id": ..., "answer": ..., "timed_out": bool}``.
    ``answer`` is whatever was collected before the wait ended — the empty
    string if no ``assistant_message`` frame ever arrived (e.g. an
    immediate timeout). A timeout does NOT stop the run: the sandbox keeps
    processing the turn after this function returns; see
    ``app.api.agent_runtime`` for how the caller degrades a sync timeout
    into a background job that resumes waiting on the same ``chat_id``
    (via :func:`await_completion`) instead of re-sending the prompt.

    ``owner_user_id`` (optional, keyword-only) — when provided, threaded
    through to :func:`_wait_for_sink` so a genuine (non-timeout) completion
    triggers an artifact harvest (V1b Task 5, C4) scoped to that owner.
    Callers that don't pass it simply get no harvest, same as before this
    parameter existed.

    ``profile`` (optional, keyword-only) — a registered chat profile slug
    (``app.chat.profiles``) to spawn the session with, for callers with no
    ``agent_id`` of their own (e.g. the semantic-layer auto-draft sweep,
    which authenticates as a system identity rather than a named agent).
    ``None`` (the default, every pre-existing caller) leaves session
    spawning exactly as before.

    ``surface`` is always ``Surface.API`` here, never a caller-supplied
    parameter — every headless one-shot run is unattended by construction,
    and ``Surface.API`` is what makes ``ChatManager._resolve_if_unattended``
    resolve a question/approval instantly instead of waiting out the full
    approval timeout.
    """
    if scoring is not None:
        from app.auth.scoring_identity import SCORING_ORIGIN

        await _check_scoring_start(user_email, scoring, mandate=mandate, profile=profile, owner_user_id=owner_user_id)
        origin, memory_off = SCORING_ORIGIN, True
    elif mandate is None and profile is None:
        from app.chat import tool_runtime

        in_process = await asyncio.to_thread(tool_runtime.in_process_agent, agent_id)
        if in_process is not None:
            return await tool_runtime.run_one_shot(
                user_email=user_email,
                agent=in_process,
                prompt=prompt,
                timeout_s=timeout_s,
                origin=origin,
                start_guard=start_guard,
                bind_run=bind_run,
                run_id=run_id,
                on_session_created=on_session_created,
                background=background,
            )
    if start_guard is not None:
        start_guard(None)
    session = await manager.create_session(
        user_email=user_email,
        surface=Surface.API,
        agent_id=agent_id,
        profile=profile,
        origin=origin,
        **({"memory_off": True} if memory_off else {}),
        **({"profile_context_json": profile_context_json} if profile_context_json is not None else {}),
        **({"scoring": scoring} if scoring is not None else {}),
    )
    chat_id = session.id
    try:
        if on_session_created is not None:
            try:
                await asyncio.to_thread(on_session_created, chat_id)
            except (Exception, asyncio.CancelledError):
                await _kill_abandoned(manager, chat_id, "one_shot_hook_refused", archive=True)
                raise
        if start_guard is not None:
            try:
                start_guard(chat_id)
            except (Exception, asyncio.CancelledError):
                await _kill_abandoned(manager, chat_id, "one_shot_start_refused", archive=True)
                raise
        if mandate is not None:
            await _bind_mandate(manager, chat_id, agent_id, mandate, mandate_id, timeout_s)
        turn_id: str | None = None
        if bind_run is not None:
            turn_id = str(uuid.uuid4())
            await _bind_run_or_kill(manager, chat_id, turn_id, bind_run)
        sink = HeadlessSink(expected_turn_id=turn_id)
        try:
            await manager.attach(chat_id, sink, is_primary=True)
        except (Exception, asyncio.CancelledError):
            await _kill_abandoned(manager, chat_id, "one_shot_attach_failed", archive=True)
            raise
        turn_kwargs = {"turn_id": turn_id} if turn_id is not None else {}
        if response_format is not None:
            turn_kwargs["response_format"] = response_format
        expect_run = getattr(manager, "expect_run", None)
        if turn_id is not None and run_id and expect_run is not None:
            expect_run(chat_id, turn_id, run_id)
        if scoring is not None:
            await asyncio.to_thread(_revalidate_fresh, scoring)
        try:
            await manager.send_user_message(chat_id, prompt, sender_email=user_email, **turn_kwargs)
        except RunDispatchRefused:
            try:
                await manager.detach_sink(chat_id, sink)
            except Exception:
                logger.exception("headless: detach after a refused delivery failed for %s", chat_id)
            raise
        except (Exception, asyncio.CancelledError):
            try:
                await manager.detach_sink(chat_id, sink)
            except Exception:
                logger.exception("headless: detach after a failed delivery failed for %s", chat_id)
            await _kill_abandoned(manager, chat_id, "one_shot_delivery_failed")
            raise
        timed_out = await _wait_for_sink(
            manager,
            chat_id,
            sink,
            timeout_s,
            agent_id=agent_id,
            owner_user_id=owner_user_id,
        )
        live = next((entry for entry in manager.list_live() if entry.chat_id == chat_id), None)
        turn_ended = (
            sink.turn_done if turn_id is not None else any(frame.get("type") == "done" for frame in sink.frames)
        )
        return {
            "chat_id": chat_id,
            "answer": sink.answer,
            "timed_out": timed_out,
            "turn_ended": turn_ended,
            "error": sink.error,
            "turn_id": turn_id,
            "completion": sink.verified_completion(),
            **_unattended_fields(live),
        }
    finally:
        if scoring is not None:
            await _finish_scoring_attempt(manager, chat_id)


def _revalidate_fresh(scoring: ScoringBinding) -> None:
    from app.auth import scoring_identity
    from src.request_memo import without_request_memo

    with without_request_memo():
        scoring_identity.revalidate(scoring)


async def _check_scoring_start(
    user_email: str,
    scoring: ScoringBinding,
    *,
    mandate: MandateSpec | None,
    profile: str | None,
    owner_user_id: str | None,
) -> None:
    from app.auth.system_users import BRAIN_SCORE_RUNNER_USER_EMAIL

    if user_email != BRAIN_SCORE_RUNNER_USER_EMAIL:
        raise ValueError("scoring_requires_runner")
    if mandate is not None:
        raise ValueError("scoring_refuses_mandate")
    if profile is not None:
        raise ValueError("scoring_refuses_profile")
    if owner_user_id is not None:
        raise ValueError("scoring_refuses_owner")
    await asyncio.to_thread(_revalidate_fresh, scoring)


async def _finish_scoring_attempt(manager, chat_id: str) -> None:
    cleanup = asyncio.create_task(_end_scoring_attempt(manager, chat_id))
    interrupted: asyncio.CancelledError | None = None
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError as exc:
            interrupted = exc
    if interrupted is not None:
        raise interrupted


async def _end_scoring_attempt(manager, chat_id: str) -> None:
    from app.api.sandbox_foundation import drop_mcp_token

    try:
        await asyncio.to_thread(drop_mcp_token, chat_id)
    except Exception:
        logger.exception("headless: dropping the MCP token of a Brain Score attempt failed for %s", chat_id)
    try:
        await manager.kill(chat_id, reason="brain_score_attempt_done", revoke_preview_tokens=True)
    except Exception:
        logger.exception("headless: kill of a Brain Score attempt failed for %s", chat_id)
    try:
        await asyncio.to_thread(manager.archive_abandoned_session, chat_id)
    except Exception:
        logger.exception("headless: archiving a Brain Score attempt failed for %s", chat_id)
    try:
        await asyncio.to_thread(manager._workdir_mgr.purge_scoring_session_dir, chat_id)
    except Exception:
        logger.exception("headless: purging the workspace of a Brain Score attempt failed for %s", chat_id)


async def _kill_abandoned(manager, chat_id: str, reason: str, *, archive: bool = False) -> None:
    try:
        await manager.kill(chat_id, reason=reason, revoke_preview_tokens=False)
    except Exception:
        logger.exception("headless: kill of an abandoned one-shot session failed for %s", chat_id)
        return
    if archive:
        try:
            await asyncio.to_thread(manager.archive_abandoned_session, chat_id)
        except Exception:
            logger.exception("headless: archiving an abandoned one-shot session failed for %s", chat_id)


async def _bind_run_or_kill(manager, chat_id: str, turn_id: str, bind_run: Callable[[str, str], str]) -> None:
    from src.repositories.agent_runs_pg import BIND_DISPATCHABLE

    try:
        outcome = await asyncio.to_thread(bind_run, chat_id, turn_id)
    except Exception:
        logger.warning("headless: binding the run to %s failed; nothing is sent", chat_id, exc_info=True)
        outcome = "bind_failed"
    if outcome in BIND_DISPATCHABLE:
        return
    try:
        await manager.kill(chat_id, reason="agent_run_not_dispatched")
    except Exception:
        logger.exception("headless: kill after a refused run bind failed for %s", chat_id)
    raise RunDispatchRefused(outcome)


def _last_assistant_message(manager, chat_id: str) -> Optional[str]:
    """Best-effort read of the most recent persisted assistant message for
    ``chat_id`` — the fallback path in :func:`await_completion` for a turn
    that already finished (and had its ``turn_buffer`` cleared) before the
    job worker attached, so no ``"done"`` frame is ever coming for a fresh
    sink to see.

    Reaches into ``ChatManager._repo`` (private) rather than a public
    accessor — ``ChatManager`` has none for a single "last assistant
    message" read today. Documented adaptation (Task 9): acceptable here
    because ``headless.py`` lives in the same ``app.chat`` package as
    ``manager.py``, and a failure (attribute missing, repo error) is
    swallowed — this is a best-effort fallback, not the primary path.
    """
    repo = getattr(manager, "_repo", None)
    if repo is None:
        return None
    try:
        messages = repo.list_messages(chat_id)
    except Exception:
        logger.exception("headless: _last_assistant_message lookup failed for %s", chat_id)
        return None
    for msg in reversed(messages):
        if getattr(msg, "role", None) == "assistant":
            return getattr(msg, "content", None) or ""
    return None


def _turn_already_ended(sink: HeadlessSink, live: Any) -> bool:
    if any(frame.get("type") == "done" for frame in sink.frames):
        return False
    if live is not None:
        return not live.turn_in_flight
    ready = next((frame for frame in reversed(sink.frames) if frame.get("type") == "ready"), None)
    return ready is not None and not ready.get("turn_in_flight", True)


def _latest_turn_result(manager, chat_id: str, expected_turn_id: str | None = None) -> dict[str, Any] | None:
    repo = getattr(manager, "_repo", None)
    if repo is None:
        return None
    try:
        turn_id = expected_turn_id or repo.latest_turn_id(chat_id)
        message = repo.assistant_message_for_turn(chat_id, turn_id) if turn_id else None
    except Exception:
        logger.exception("headless: _latest_turn_result lookup failed for %s", chat_id)
        return None
    if message is None:
        return None
    interrupted = next(
        (
            call
            for call in getattr(message, "tool_calls", None) or []
            if isinstance(call, dict) and call.get("interrupted")
        ),
        None,
    )
    content = getattr(message, "content", None)
    if interrupted is not None and _answered_before_failure(interrupted, content):
        return {"answer": content, "error": None}
    if interrupted is not None:
        failed_kind = interrupted.get("error_kind")
        if failed_kind:
            failure = interrupted.get("error_message") or failed_kind
            answer = content if (content or "").strip() else None
            return {"answer": answer, "error": {"kind": str(failed_kind), "message": str(failure)}}
        reason = str(interrupted.get("reason") or "interrupted")
        return {"answer": None, "error": {"kind": "interrupted", "message": reason}}
    return {"answer": content, "error": None} if content else None


def _answered_before_failure(marker: dict, content: Any) -> bool:
    from app.api.broker_agent_policy import BUDGET_REFUSAL_CODES
    from app.chat.manager import TURN_FAILED_REASON

    return (
        marker.get("reason") == TURN_FAILED_REASON
        and bool(str(content or "").strip())
        and str(marker.get("error_kind") or "") not in BUDGET_REFUSAL_CODES
    )


async def _owned_elsewhere(manager, chat_id: str) -> bool:
    if any(entry.chat_id == chat_id for entry in manager.list_live()):
        return False
    owner = await asyncio.to_thread(routing.owner_of, chat_id)
    return owner is not None and owner != routing.this_gateway_id()


async def _observe_foreign_turn(
    manager, chat_id: str, timeout_s: float, expected_turn_id: str | None = None
) -> tuple[dict[str, Any] | None, float]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while True:
        result = await asyncio.to_thread(_latest_turn_result, manager, chat_id, expected_turn_id)
        if result is not None:
            return {"chat_id": chat_id, "timed_out": False, **result}, 0.0
        if not await _owned_elsewhere(manager, chat_id):
            return None, max(0.0, deadline - loop.time())
        remaining = deadline - loop.time()
        if remaining <= 0:
            return {"chat_id": chat_id, "answer": None, "timed_out": True, "error": None}, 0.0
        await asyncio.sleep(min(_OBSERVE_POLL_S, remaining))


async def await_completion(
    manager,
    *,
    chat_id: str,
    timeout_s: int,
    agent_id: Optional[str] = None,
    owner_user_id: Optional[str] = None,
    expected_turn_id: str | None = None,
) -> dict[str, Any]:
    """Resume waiting on an ALREADY-RUNNING (or paused) session — no
    ``send_user_message`` call, so the original prompt is never resent.

    Used by the ``agent_response`` job worker when a sync call's
    ``run_one_shot`` hit its wait timeout: the job re-``attach()``es a
    fresh ``HeadlessSink`` to the same ``chat_id`` (this reseats the sink
    on an ACTIVE session, or resumes a PAUSED one — see
    ``ChatManager.attach``) and waits again, this time with the job's own
    (typically much longer) timeout.

    Returns the same shape as :func:`run_one_shot` minus the answer having
    necessarily come from a prompt sent in THIS call.
    """
    from app.chat.manager import SessionRuntimeUnavailable

    sink = HeadlessSink(expected_turn_id=expected_turn_id)
    try:
        if await _owned_elsewhere(manager, chat_id):
            observed, remaining = await _observe_foreign_turn(manager, chat_id, timeout_s, expected_turn_id)
            if observed is not None:
                return observed
            timeout_s = max(1, int(remaining))
        await manager.attach(chat_id, sink, is_primary=False)
    except SessionRuntimeUnavailable as exc:
        return {
            "chat_id": chat_id,
            "answer": None,
            "timed_out": False,
            "error": {"kind": exc.code, "message": str(exc)},
        }

    live = next((entry for entry in manager.list_live() if entry.chat_id == chat_id), None)
    if _turn_already_ended(sink, live):
        answer = _answer_for_turn(manager, chat_id, expected_turn_id)
        error_kind = getattr(live, "turn_error_kind", None)
        if isinstance(error_kind, str) and error_kind and not answer:
            # The turn already ended on an error with no answer (or only an
            # empty assistant message persisted after a tool call): its
            # `done` went out before this sink attached, so waiting would
            # only run out the job timeout and report `wait_exhausted`, and
            # accepting the empty message would report a success.
            await manager.detach_sink(chat_id, sink)
            message = getattr(live, "turn_error_message", None) or error_kind
            return {
                "chat_id": chat_id,
                "answer": None,
                "timed_out": False,
                "error": {"kind": error_kind, "message": str(message)},
                **_unattended_fields(live),
            }
        if answer is not None:
            # The turn already finished before this sink attached (no "done"
            # frame is coming for it to see) — harvest here since
            # _wait_for_sink's own harvest hook is never reached on this
            # early-return path.
            await _harvest_after_turn(manager, chat_id, agent_id, owner_user_id)
            await manager.detach_sink(chat_id, sink)
            return {"chat_id": chat_id, "answer": answer, "timed_out": False, **_unattended_fields(live)}

    timed_out = await _wait_for_sink(
        manager,
        chat_id,
        sink,
        timeout_s,
        agent_id=agent_id,
        owner_user_id=owner_user_id,
    )
    if timed_out and not sink.answer:
        fallback = _answer_for_turn(manager, chat_id, expected_turn_id)
        if fallback:
            return {
                "chat_id": chat_id,
                "answer": fallback,
                "timed_out": False,
                "error": sink.error,
                **_unattended_fields(live),
            }
    return {
        "chat_id": chat_id,
        "answer": sink.answer,
        "timed_out": timed_out,
        "error": sink.error,
        "completion": sink.verified_completion(),
        **_unattended_fields(live),
    }


def _answer_for_turn(manager, chat_id: str, turn_id: str | None) -> str | None:
    if turn_id is None:
        return _last_assistant_message(manager, chat_id)
    repo = getattr(manager, "_repo", None)
    if repo is None:
        return None
    try:
        message = repo.assistant_message_for_turn(chat_id, turn_id)
    except Exception:
        logger.exception("headless: assistant message lookup for turn %s of %s failed", turn_id, chat_id)
        return None
    return (getattr(message, "content", None) or "") if message is not None else None
