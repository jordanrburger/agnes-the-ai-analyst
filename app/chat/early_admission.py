from __future__ import annotations

import asyncio
import contextlib
import contextvars
import functools
import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import JsonValue

from app.auth.access import has_resource_access
from app.auth.run_identity import agent_run_block
from app.chat import agent_job_turns
from app.chat.audit import write_audit
from app.chat.config import ChatConfig, concurrency_cap_for
from app.chat.persistence import ChatRepository
from app.chat.types import ChatSession, Surface
from app.coordination.base import CoordinationUnavailable
from app.resource_types import ResourceType
from app.services.journey import mark_journey_by_email
from src.repositories import agents_repo, chat_turns_repo, users_repo
from src.repositories.chat_turns_pg import (
    ADMISSION_DISPATCH_KEYS,
    ADMISSION_MAX_BYTES,
    ADMISSION_MAX_PENDING,
    ADMISSION_START_SECONDS,
    Admission,
)
from src.source_access import session_audience

if TYPE_CHECKING:
    from app.chat.manager import LiveSession

logger = logging.getLogger(__name__)


class AdmissionTiming:
    def __init__(
        self,
        chat_id: str,
        client_msg_id: str | None = None,
        started_ns: int | None = None,
        *,
        surface: Surface = Surface.WEB,
    ) -> None:
        self.chat_id = chat_id
        self.surface = surface
        self.client_msg_id = client_msg_id
        self.started_ns = started_ns if started_ns is not None else time.monotonic_ns()
        self.points: list[tuple[str, int]] = []
        self.points_dropped = 0
        self.lock = threading.Lock()

    def mark(self, stage: str) -> None:
        point = (stage, time.monotonic_ns())
        with self.lock:
            if len(self.points) < 96:
                self.points.append(point)
            else:
                self.points_dropped += 1

    def emit(self, kind: str) -> None:
        ended_ns = time.monotonic_ns()
        if ended_ns - self.started_ns < 1_000_000_000 and not (
            kind == "admission" and any(stage == "policy_begin" for stage, _ in self.points)
        ):
            return
        with self.lock:
            points = list(self.points)
            points_dropped = self.points_dropped
        logger.info(
            "chat_timing_v1 %s",
            json.dumps(
                {
                    "kind": kind,
                    "chat_id": self.chat_id,
                    "surface": self.surface.value,
                    "client_msg_key": hashlib.sha256(self.client_msg_id.encode()).hexdigest()[:16]
                    if self.client_msg_id
                    else None,
                    "origin_ns": self.started_ns,
                    "elapsed_ms": round((ended_ns - self.started_ns) / 1_000_000, 3),
                    "points_dropped": points_dropped,
                    "points_ms": [(stage, round((at - self.started_ns) / 1_000_000, 3)) for stage, at in points],
                },
                separators=(",", ":"),
            ),
        )


_admission_timing: contextvars.ContextVar[AdmissionTiming | None] = contextvars.ContextVar(
    "chat_admission_timing", default=None
)
_startup_timing: contextvars.ContextVar[AdmissionTiming | None] = contextvars.ContextVar(
    "chat_startup_timing", default=None
)


def begin_admission_timing(
    chat_id: str, client_msg_id: str, started_ns: int | None
) -> contextvars.Token[AdmissionTiming | None]:
    trace = AdmissionTiming(chat_id, client_msg_id, started_ns) if enabled() else None
    token = _admission_timing.set(trace)
    if trace is not None:
        trace.points.append(("frame_received", trace.started_ns))
        trace.mark("admit_enter")
    return token


def mark_admission(stage: str) -> None:
    trace = _admission_timing.get()
    if trace is not None:
        trace.mark(stage)


def end_admission_timing(token: contextvars.Token[AdmissionTiming | None]) -> None:
    trace = _admission_timing.get()
    _admission_timing.reset(token)
    if trace is not None:
        with contextlib.suppress(Exception):
            trace.emit("admission")


def mark_startup(stage: str) -> None:
    trace = _startup_timing.get()
    if trace is not None:
        trace.mark(stage)


def observe_workspace_startup(
    function: Callable[[Any, ChatSession], Awaitable[LiveSession]],
) -> Callable[[Any, ChatSession], Awaitable[LiveSession]]:
    @functools.wraps(function)
    async def wrapped(self: Any, session: ChatSession) -> LiveSession:
        if not enabled() or session.surface not in (Surface.WEB, Surface.API):
            return await function(self, session)
        trace = AdmissionTiming(session.id, surface=session.surface)
        token = _startup_timing.set(trace)
        try:
            return await function(self, session)
        finally:
            _startup_timing.reset(token)
            with contextlib.suppress(Exception):
                trace.emit("cold_attach")

    return wrapped


class EarlyAdmissionRefused(RuntimeError):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class AdmissionInterrupted(asyncio.CancelledError):
    def __init__(self, completion: Future[Admission]) -> None:
        super().__init__()
        self.completion = completion


@dataclass(frozen=True)
class WebSubmitActor:
    user_id: str
    email: str
    session: ChatSession


def enabled(config: Any = None) -> bool:
    from app.chat.copilot_policy import copilot_enabled

    return copilot_enabled(config)


def request_digest(text: str, dispatch_options: Mapping[str, JsonValue]) -> str:
    if set(dispatch_options) - ADMISSION_DISPATCH_KEYS:
        raise EarlyAdmissionRefused("invalid_submit")
    try:
        encoded = json.dumps(
            {"text": text, "dispatch": dict(dispatch_options)},
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise EarlyAdmissionRefused("invalid_submit") from exc
    return hashlib.sha256(encoded).hexdigest()


def _actor(repo: ChatRepository, chat_id: str, sender_email: str) -> WebSubmitActor:
    user = users_repo().get_by_email_ci(sender_email)
    session = repo.get_session(chat_id)
    if (
        user is None
        or not user.get("active")
        or not isinstance(user.get("id"), str)
        or not isinstance(user.get("email"), str)
        or session is None
        or session.surface != Surface.WEB
        or session.channel_thread_id is not None
        or not has_resource_access(user, ResourceType.CHAT, "chat")
        or session_audience.hidden_under_view_as(session, user)
    ):
        raise EarlyAdmissionRefused("actor_access_revoked")
    email = str(user["email"])
    if session.user_email.casefold() != email.casefold():
        raise EarlyAdmissionRefused("actor_access_revoked")
    return WebSubmitActor(str(user["id"]), email, session)


def _check_context(repo: ChatRepository, actor: WebSubmitActor, dispatch_options: Mapping[str, JsonValue]) -> None:
    from app.chat.artifact_attachments import parse_refs, resolve_attachments
    from app.chat.artifact_selection import resolve_selection_target
    from app.chat.run_context import run_for_reply

    user = users_repo().get_by_id(actor.user_id)
    if user is None:
        raise EarlyAdmissionRefused("actor_access_revoked")
    artifacts = dispatch_options.get("artifacts")
    if artifacts is not None:
        resolve_attachments(user, parse_refs(artifacts))
    selection = dispatch_options.get("selection")
    if selection is not None:
        if not isinstance(selection, dict) or selection.keys() - {"target"}:
            raise EarlyAdmissionRefused("actor_access_revoked")
        resolve_selection_target(actor.session, user, selection.get("target"))
    reply = dispatch_options.get("reply_to")
    if reply is not None:
        from app.chat.reply_context import turn_allowed

        if not isinstance(reply, dict) or not turn_allowed(repo, actor.session.id, actor.email, reply.get("turn_id")):
            raise EarlyAdmissionRefused("actor_access_revoked")
    run_id = dispatch_options.get("reply_to_run_id")
    if run_id is not None and run_for_reply(repo, actor.session.id, actor.email, run_id) is None:
        raise EarlyAdmissionRefused("actor_access_revoked")


async def _execution_policy(
    repo: ChatRepository,
    config: ChatConfig,
    actor: WebSubmitActor,
    dispatch_options: Mapping[str, JsonValue],
) -> None:
    from app.chat.manager import enforce_profile_access, refuse_revoked_main_conversation

    if not config.enabled:
        raise EarlyAdmissionRefused("admission_disabled")
    chat_id = actor.session.id
    if actor.session.agent_id:
        agent = await asyncio.to_thread(agents_repo().get_by_id, actor.session.agent_id)
        if await asyncio.to_thread(agent_run_block, agent, actor.user_id):
            raise EarlyAdmissionRefused("agent_access_revoked")
    await refuse_revoked_main_conversation(repo, chat_id)
    await enforce_profile_access(repo, chat_id, actor.email, stage="turn")
    binding = await agent_job_turns.open_binding_for_chat(chat_id)
    if binding is not None:
        raise agent_job_turns.JobSessionBusy(chat_id, str(binding["job_id"]))
    await asyncio.to_thread(_check_context, repo, actor, dispatch_options)


async def _validate(
    repo: ChatRepository,
    config: ChatConfig,
    chat_id: str,
    sender_email: str,
    dispatch_options: Mapping[str, JsonValue],
) -> WebSubmitActor:
    actor = await asyncio.to_thread(_actor, repo, chat_id, sender_email)
    await _execution_policy(repo, config, actor, dispatch_options)
    return actor


async def pending_refusal_reason(
    repo: ChatRepository,
    config: ChatConfig,
    chat_id: str,
    *,
    sender_email: str,
    actor_user_id: str,
    dispatch_options: Mapping[str, JsonValue],
) -> str | None:
    from app.chat.artifact_attachments import AttachmentRefused
    from app.chat.artifact_companion import CompanionRefused
    from app.chat.artifact_selection import SelectionRefused
    from app.chat.manager import CompanionTurnRefused

    try:
        actor = await _validate(repo, config, chat_id, sender_email, dispatch_options)
        return None if actor.user_id == actor_user_id else "actor_access_revoked"
    except EarlyAdmissionRefused as exc:
        return exc.reason
    except (CompanionTurnRefused, CompanionRefused):
        return "companion_access_revoked"
    except (AttachmentRefused, SelectionRefused):
        return "actor_access_revoked"
    except agent_job_turns.JobSessionBusy:
        return "job_session_busy"
    except RuntimeError as exc:
        if str(exc) in {"agent_access_revoked", "topic_closed"}:
            return str(exc)
        raise


async def admit_user_message(
    repo: ChatRepository,
    config: ChatConfig,
    chat_id: str,
    text: str,
    *,
    sender_email: str,
    client_msg_id: str,
    request_digest: str,
    dispatch_options: dict[str, JsonValue],
    other_active_chat_ids: tuple[str, ...] = (),
    awaiting_answer_chat_ids: tuple[str, ...] = (),
) -> Admission:
    from app.chat.manager import (
        UserMessageClaimBusy,
        _record_message_sent,
        claim_user_message,
        emit_chat_message_event,
        enforce_sender_limits,
        release_user_message_claim,
    )

    if not isinstance(client_msg_id, str) or not 1 <= len(client_msg_id) <= 128 or not client_msg_id.strip():
        raise EarlyAdmissionRefused("invalid_submit")
    if (
        not isinstance(text, str)
        or not text
        or not isinstance(request_digest, str)
        or re.fullmatch(r"[0-9a-f]{64}", request_digest) is None
    ):
        raise EarlyAdmissionRefused("invalid_submit")
    if set(dispatch_options) - ADMISSION_DISPATCH_KEYS:
        raise EarlyAdmissionRefused("invalid_submit")
    try:
        size = len(json.dumps(dispatch_options, allow_nan=False).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise EarlyAdmissionRefused("invalid_submit") from exc
    if size > ADMISSION_MAX_BYTES - 1024:
        raise EarlyAdmissionRefused("invalid_submit")
    mark_admission("actor_begin")
    actor = await asyncio.to_thread(_actor, repo, chat_id, sender_email)
    mark_admission("actor_done")
    turns = chat_turns_repo()
    existing = await asyncio.to_thread(turns.get_admission_by_client_id, chat_id, client_msg_id, actor.email)
    legacy = await asyncio.to_thread(repo.get_message_by_client_msg_id, chat_id, client_msg_id)
    mark_admission("receipt_reads_done")
    claimed = False
    handed_off = False
    try:
        if existing is None and legacy is None:
            if not enabled(config):
                raise EarlyAdmissionRefused("early_admission_unavailable")
            mark_admission("policy_begin")
            await _execution_policy(repo, config, actor, dispatch_options)
            mark_admission("policy_done")
            claimed = await claim_user_message(chat_id, client_msg_id)
            mark_admission("claim_done")
            if not claimed:
                existing = await asyncio.to_thread(
                    turns.get_admission_by_client_id, chat_id, client_msg_id, actor.email
                )
                legacy = await asyncio.to_thread(repo.get_message_by_client_msg_id, chat_id, client_msg_id)
                if existing is None and legacy is None:
                    raise UserMessageClaimBusy(chat_id, client_msg_id)
            else:
                mark_admission("limits_begin")
                await enforce_sender_limits(repo, config, actor.email, chat_id, text=text)
                mark_admission("limits_done")

        def release_in_thread() -> None:
            if not claimed:
                return
            from app.chat.manager import _MSG_CLAIM_HOLDER, _msg_claim_key
            from app.coordination.factory import coordination

            try:
                coordination().lease_release(_msg_claim_key(chat_id, client_msg_id), _MSG_CLAIM_HOLDER)
            except CoordinationUnavailable:
                logger.warning("chat %s: admission claim release failed", chat_id)

        completion: Future[Admission] = Future()

        def persist() -> Admission:
            mark_admission("persist_worker_started")
            try:
                result = turns.admit_user_turn(
                    chat_id,
                    sender_email=actor.email,
                    actor_user_id=actor.user_id,
                    client_msg_id=client_msg_id,
                    content=text,
                    request_digest=request_digest,
                    admission_payload=dispatch_options,
                    start_deadline_at=datetime.now(UTC) + timedelta(seconds=ADMISSION_START_SECONDS),
                    max_pending=ADMISSION_MAX_PENDING,
                    concurrency_limit=concurrency_cap_for(config, actor.email),
                    other_active_chat_ids=other_active_chat_ids,
                    awaiting_answer_chat_ids=awaiting_answer_chat_ids,
                )
                mark_admission("transaction_returned_committed")
            except BaseException as exc:
                release_in_thread()
                completion.set_exception(exc)
                logger.exception("chat %s: admission persistence failed", chat_id)
                raise
            if result.status not in {"accepted", "duplicate"}:
                release_in_thread()
            completion.set_result(result)
            if result.status == "accepted":
                try:
                    write_audit(
                        user_email=actor.email,
                        action="chat.user_message",
                        details={"session_id": chat_id, "chars": len(text)},
                    )
                    mark_journey_by_email(actor.email, first_asked=True)
                    _record_message_sent(
                        chat_id, actor.session.surface, actor.email, result.message_id, len(text), result.turn_id
                    )
                    emit_chat_message_event(chat_id=chat_id, surface=Surface.WEB.value, sender=actor.email)
                except Exception:
                    logger.exception("chat %s: accepted user message telemetry failed", chat_id)
            mark_admission("post_commit_telemetry_done")
            return result

        def observe_result(future: asyncio.Future[Admission]) -> None:
            if not future.cancelled():
                error = future.exception()
                if error is not None:
                    logger.warning("chat %s: admission persistence failed (%s)", chat_id, type(error).__name__)

        copied = contextvars.copy_context()
        mark_admission("persist_worker_enqueued")
        future = asyncio.get_running_loop().run_in_executor(None, copied.run, persist)
        handed_off = True
        future.add_done_callback(observe_result)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            raise AdmissionInterrupted(completion) from None
    except BaseException:
        if claimed and not handed_off:
            await asyncio.shield(release_user_message_claim(chat_id, client_msg_id))
        raise
