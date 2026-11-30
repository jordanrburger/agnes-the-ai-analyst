from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from app.chat.types import Surface
from src.agent_messages import service
from src.agent_messages.service import MessageRefused, Target

logger = logging.getLogger(__name__)

JOB_KIND = "agent-message-deliver"
DELIVERY_ATTEMPTS = 3
TOOLS_RUNTIME_RETRY_S = 15
BUSY_RETRY_S = 60
MAX_WAIT = timedelta(hours=24)
SENT_NOTE = "The reply, if there is one, arrives later as a new message in this conversation."
_PAYLOAD_KEYS = frozenset(
    {
        "session_id",
        "owner_email",
        "agent_id",
        "text",
        "sender_agent_id",
        "sender_session_id",
        "client_msg_id",
        "enqueued_at",
    }
)


async def _open_session(manager: Any, session: Any, target: Target, child_private: bool) -> Any:
    from app.chat import tool_runtime
    from app.chat.manager import ConcurrencyCapHit
    from src.source_access.session_origin import AGENT_EXCHANGE_ORIGIN, inherited_origin

    origin = (
        AGENT_EXCHANGE_ORIGIN
        if target.kind == service.KIND_COLLEAGUE
        else await asyncio.to_thread(inherited_origin, session.id)
    )
    title = f"Message from {service.agent_label(await asyncio.to_thread(service.agent_by_id, session.agent_id))}"
    depth = int(getattr(session, "delegation_depth", 0) or 0) + 1
    surface = Surface.WEB if target.kind == service.KIND_COLLEAGUE else Surface.API
    try:
        in_process = await asyncio.to_thread(tool_runtime.in_process_agent, target.agent["id"])
        if in_process is not None:
            opened = await asyncio.to_thread(
                tool_runtime.open_session,
                user_email=target.owner_email,
                agent=in_process,
                origin=origin,
                delegation_depth=depth,
                delegated_from=session.id,
                private=child_private,
            )
            await asyncio.to_thread(_set_title, opened.id, title)
            return opened
        if manager is None:
            from src.voice.instructions import assert_email_may_use

            await asyncio.to_thread(assert_email_may_use, target.owner_email, target.agent["id"])
            return await asyncio.to_thread(
                _create_session,
                user_email=target.owner_email,
                surface=surface,
                agent_id=target.agent["id"],
                title=title,
                delegation_depth=depth,
                origin=origin,
                delegated_from=session.id,
                private=child_private,
            )
        return await manager.create_session(
            user_email=target.owner_email,
            surface=surface,
            agent_id=target.agent["id"],
            title=title,
            delegation_depth=depth,
            origin=origin,
            delegated_from=session.id,
            private=child_private,
        )
    except ConcurrencyCapHit as exc:
        raise MessageRefused(
            "recipient_busy",
            f"{service.agent_label(target.agent)} has too many conversations running right now. Try again shortly.",
            status=429,
        ) from exc


def _create_session(**kwargs: Any) -> Any:
    from src.repositories import chat_session_repo

    return chat_session_repo().create_session(**kwargs)


def _get_session(session_id: str) -> Any:
    from src.repositories import chat_session_repo

    return chat_session_repo().get_session(session_id)


def _find_receiving(parent_id: str, agent_id: str, owner_email: str) -> Any:
    from src.repositories import chat_session_repo

    return chat_session_repo().find_agent_message_session(parent_id, agent_id, owner_email)


def _enqueue(payload: dict) -> None:
    from src.repositories import jobs_repo

    jobs_repo().enqueue(JOB_KIND, payload, max_attempts=DELIVERY_ATTEMPTS, idempotency_key=payload["client_msg_id"])


def _set_title(session_id: str, title: str) -> None:
    from src.repositories import chat_session_repo

    chat_session_repo().set_title_if_unset(session_id, title)


async def send(manager: Any, *, session_id: str, caller_user_id: str, caller_email: str, to: str, message: str) -> dict:
    from app.instance_config import chat_message_max_chars

    text = str(message or "")
    if not text.strip():
        raise MessageRefused("message_empty", "Write the message to send.", status=422)
    if len(text) > service.MESSAGE_MAX_CHARS:
        raise MessageRefused(
            "message_too_long", f"A message may be at most {service.MESSAGE_MAX_CHARS} characters.", status=422
        )
    session = await asyncio.to_thread(_get_session, session_id)
    if session is None or not session.agent_id:
        raise MessageRefused(
            "requires_agent_session", "Only an agent in a conversation can message another agent.", status=403
        )
    await asyncio.to_thread(service.check_session_kind, session)
    target = await asyncio.to_thread(service.resolve, session, caller_user_id, caller_email, to)
    await asyncio.to_thread(service.check_runnable, target)
    child_private = await asyncio.to_thread(service.check_audience, session, caller_user_id, caller_email, target)

    receiving = target.session
    if receiving is None:
        receiving = await asyncio.to_thread(_find_receiving, session.id, target.agent["id"], target.owner_email)
    if receiving is None:
        await asyncio.to_thread(service.check_depth, session)
    else:
        await asyncio.to_thread(service.check_rate, receiving.id)
    sender_agent = await asyncio.to_thread(service.agent_by_id, session.agent_id)
    if sender_agent is None:
        raise MessageRefused(
            "requires_agent_session", "Only an agent in a conversation can message another agent.", status=403
        )
    sender_person = await asyncio.to_thread(service.sender_person_label, caller_email)
    rules = str((target.policy or {}).get("rules") or "") if target.kind == service.KIND_COLLEAGUE else None
    framed = service.framed_text(sender_agent, sender_person, target.owner_email, caller_email, text, rules)
    max_chars = await asyncio.to_thread(chat_message_max_chars)
    if len(framed) > max_chars:
        raise MessageRefused(
            "message_too_long",
            f"With its framing the message may be at most {max_chars} characters. Shorten it.",
            status=422,
        )
    if receiving is None:
        receiving = await _open_session(manager, session, target, child_private)
    delivery_id = uuid.uuid4().hex
    payload = {
        "session_id": receiving.id,
        "owner_email": target.owner_email,
        "agent_id": str(target.agent["id"]),
        "text": framed,
        "sender_agent_id": str(sender_agent["id"]),
        "sender_session_id": session.id,
        "client_msg_id": f"agent-message:{delivery_id}",
        "enqueued_at": datetime.now(UTC).isoformat(),
    }
    await asyncio.to_thread(_enqueue, payload)
    return {
        "status": "sent",
        "to": service.agent_label(target.agent),
        "agent_id": str(target.agent["id"]),
        "conversation_id": receiving.id,
        "note": SENT_NOTE,
    }


def validate_payload(payload: dict) -> dict:
    if set(payload) != _PAYLOAD_KEYS or not all(
        isinstance(payload[key], str) and payload[key] for key in _PAYLOAD_KEYS
    ):
        raise ValueError("agent_message_payload_invalid")
    return payload


def _expired(payload: dict) -> bool:
    try:
        enqueued = datetime.fromisoformat(payload["enqueued_at"])
    except ValueError:
        return False
    return datetime.now(UTC) - enqueued > MAX_WAIT


def _recheck(payload: dict) -> str | None:
    try:
        service.check_rate(payload["session_id"])
    except MessageRefused as refused:
        return refused.code
    return None


def _load_target(payload: dict) -> tuple[Any, dict | None, bool]:
    from app.chat import tool_runtime

    session = _get_session(payload["session_id"])
    in_process = tool_runtime.in_process_agent(payload["agent_id"])
    running = in_process is not None and payload["session_id"] in tool_runtime.running_session_ids(
        payload["owner_email"]
    )
    return session, in_process, running


async def deliver(manager: Any, payload: dict, timeout_s: int) -> Any:
    from app.worker.registry import Deferred

    session, in_process, running = await asyncio.to_thread(_load_target, payload)
    if session is None or session.archived:
        return {"status": "dropped", "reason": "conversation_gone"}
    if _expired(payload):
        logger.warning("agent message: %s dropped, the conversation stayed busy too long", payload["client_msg_id"])
        return {"status": "dropped", "reason": "recipient_busy_too_long"}
    reason = await asyncio.to_thread(_recheck, payload)
    if reason is not None:
        logger.warning("agent message: %s dropped at delivery (%s)", payload["client_msg_id"], reason)
        return {"status": "dropped", "reason": reason}
    if in_process is not None:
        if running:
            return Deferred(datetime.now(UTC) + timedelta(seconds=TOOLS_RUNTIME_RETRY_S))
        return await _deliver_in_process(in_process, payload, timeout_s)
    return await _deliver_sandbox(manager, payload, timeout_s)


def _already_recorded(session_id: str, client_msg_id: str) -> bool:
    from src.repositories import chat_message_repo

    return chat_message_repo().get_message_by_client_msg_id(session_id, client_msg_id) is not None


async def _deliver_in_process(agent: dict, payload: dict, timeout_s: int) -> Any:
    from app.chat import tool_runtime
    from app.chat.types import DuplicateClientMessage

    owner = payload["owner_email"]
    if await asyncio.to_thread(_already_recorded, payload["session_id"], payload["client_msg_id"]):
        return {"status": "duplicate", "runtime": tool_runtime.RUNTIME_TOOLS}
    turn_id = str(uuid.uuid4())
    release = await asyncio.to_thread(tool_runtime.admit, owner, payload["session_id"], payload["text"])
    try:
        turn = await asyncio.to_thread(
            tool_runtime.tool_turn, agent, payload["session_id"], turn_id, payload["text"], owner
        )
        await asyncio.to_thread(
            tool_runtime.record_prompt,
            turn,
            sender_agent_id=payload["sender_agent_id"],
            sender_session_id=payload["sender_session_id"],
            client_msg_id=payload["client_msg_id"],
        )
    except DuplicateClientMessage:
        release()
        return {"status": "duplicate", "runtime": tool_runtime.RUNTIME_TOOLS}
    except BaseException:
        release()
        raise
    task = asyncio.wrap_future(tool_runtime._runs.submit(tool_runtime._run_released, turn, release))
    done, _ = await asyncio.wait({task}, timeout=timeout_s)
    return {"status": "delivered", "runtime": tool_runtime.RUNTIME_TOOLS, "turn_ended": bool(done)}


def _busy_deferral() -> Any:
    from app.worker.registry import Deferred

    return Deferred(datetime.now(UTC) + timedelta(seconds=BUSY_RETRY_S))


async def _deliver_sandbox(manager: Any, payload: dict, timeout_s: int) -> Any:
    from app.chat.agent_job_turns import JobSessionBusy, refuse_if_job_session_busy
    from app.chat.headless import HeadlessSink, _harvest_after_turn, _owned_elsewhere
    from app.chat.manager import UserMessagePersistedButUndelivered

    chat_id = payload["session_id"]
    try:
        await refuse_if_job_session_busy(chat_id, None)
    except JobSessionBusy:
        return _busy_deferral()
    send_args = {
        "sender_email": payload["owner_email"],
        "client_msg_id": payload["client_msg_id"],
        "sender_agent_id": payload["sender_agent_id"],
        "sender_session_id": payload["sender_session_id"],
    }
    if await _owned_elsewhere(manager, chat_id):
        try:
            await manager.send_user_message(chat_id, payload["text"], **send_args)
        except JobSessionBusy:
            return _busy_deferral()
        except UserMessagePersistedButUndelivered:
            logger.warning("agent message: %s persisted in %s but not delivered", payload["client_msg_id"], chat_id)
            return {"status": "undelivered", "runtime": "sandbox"}
        return {"status": "forwarded", "runtime": "sandbox"}
    live = next((entry for entry in manager.list_live() if entry.chat_id == chat_id), None)
    sink = HeadlessSink()
    await manager.attach(chat_id, sink, is_primary=live is None or not live.sinks)
    try:
        try:
            message_id = await manager.send_user_message(chat_id, payload["text"], **send_args)
        except JobSessionBusy:
            return _busy_deferral()
        except UserMessagePersistedButUndelivered:
            logger.warning("agent message: %s persisted in %s but not delivered", payload["client_msg_id"], chat_id)
            return {"status": "undelivered", "runtime": "sandbox"}
        if not message_id:
            return {"status": "duplicate", "runtime": "sandbox"}
        await manager.announce_user_message(
            chat_id,
            text=payload["text"],
            sender_email=payload["owner_email"],
            message_id=message_id,
            client_msg_id=payload["client_msg_id"],
            sender_agent=await asyncio.to_thread(service.sender_agent_view, payload["sender_agent_id"]),
        )
        timed_out = await _wait_until_idle(manager, chat_id, sink, timeout_s)
        if not timed_out:
            await _harvest_after_turn(manager, chat_id, payload["agent_id"], None)
    finally:
        try:
            await manager.detach_sink(chat_id, sink)
        except Exception:
            logger.exception("agent message: detach_sink failed for %s", chat_id)
    return {"status": "delivered", "runtime": "sandbox", "timed_out": timed_out}


async def _wait_until_idle(manager: Any, chat_id: str, sink: Any, timeout_s: int) -> bool:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return True
        try:
            await asyncio.wait_for(sink.done_event.wait(), timeout=remaining)
        except TimeoutError:
            return True
        sink.done_event.clear()
        live = next((entry for entry in manager.list_live() if entry.chat_id == chat_id), None)
        if live is None or not live.turn_in_flight:
            return False
