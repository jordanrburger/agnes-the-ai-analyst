from __future__ import annotations

import asyncio
import html
import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, replace
from typing import Any

from services.teams_bot import binding, sender
from services.teams_bot.config import teams_settings
from services.teams_bot.sink import AWAITING_TURN_TYPING_SECONDS, TYPING_INTERVAL_SECONDS, TeamsSinkBridge

logger = logging.getLogger(__name__)

TEAMS_CHANNEL_ID = "msteams"
_NAME_LIMIT = 256
_TAGS = re.compile(r"<[^>]*>")
_BREAKS = re.compile(r"(?i)<br\s*/?>|</(?:p|div|li|h[1-6]|tr|blockquote|pre)\s*>")
_BLANK_RUNS = re.compile(r"\n{3,}")
NEW_COMMAND_TTL_SECONDS = 86400
CREATE_LOCK_TTL_SECONDS = 30
CREATE_LOCK_WAIT_SECONDS = 10.0
PREPARING_TYPING_MAX_SECONDS = 60.0
NEW_COMMANDS = frozenset({"new", "/new"})
_background_tasks: set[asyncio.Task[None]] = set()


@dataclass(frozen=True)
class TeamsActivity:
    type: str
    service_url: str
    conversation_id: str
    tenant_id: str
    aad_object_id: str
    member_id: str
    display_name: str
    bot_added: bool
    text: str = ""
    activity_id: str = ""


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def message_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = html.unescape(_TAGS.sub("", _BREAKS.sub("\n", value)))
    return _BLANK_RUNS.sub("\n\n", text).strip()


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_activity(payload: dict[str, Any]) -> TeamsActivity | None:
    if _text(payload.get("channelId")) != TEAMS_CHANNEL_ID:
        return None
    conversation = _dict(payload.get("conversation"))
    if _text(conversation.get("conversationType")) != "personal":
        return None
    account = _dict(payload.get("from"))
    tenant = _dict(_dict(payload.get("channelData")).get("tenant"))
    bot_id = _text(_dict(payload.get("recipient")).get("id"))
    members = payload.get("membersAdded")
    activity = TeamsActivity(
        type=_text(payload.get("type")),
        service_url=_text(payload.get("serviceUrl")),
        conversation_id=_text(conversation.get("id")),
        tenant_id=_text(tenant.get("id")) or _text(conversation.get("tenantId")),
        aad_object_id=_text(account.get("aadObjectId")),
        member_id=_text(account.get("id")),
        display_name=_text(account.get("name"))[:_NAME_LIMIT],
        bot_added=bool(bot_id)
        and isinstance(members, list)
        and any(_text(_dict(member).get("id")) == bot_id for member in members),
        text=message_text(payload.get("text")),
        activity_id=_text(payload.get("id")),
    )
    if not (activity.service_url and activity.conversation_id and activity.tenant_id and activity.aad_object_id):
        return None
    return activity


def _tenant_allowed(tenant_id: str) -> bool:
    settings = teams_settings()
    if settings.app_type == "MultiTenant":
        return True
    return bool(settings.tenant_id) and tenant_id.lower() == settings.tenant_id.lower()


def linked_message(brand: str) -> str:
    return f"You're linked to {brand}. Send me a message to chat."


def no_access_message(brand: str) -> str:
    return f"You don't have access to {brand} chat yet. Ask an admin to grant your group access."


def chat_unavailable_message() -> str:
    return "Chat is not available right now. Try again in a few minutes."


def starting_message(brand: str) -> str:
    return f"{brand} is still starting up. Please resend your message in a few seconds."


def reset_failed_message() -> str:
    return "I couldn't start a new conversation, so your current one stays open. Send new again in a minute."


def new_conversation_message() -> str:
    return "Your next message starts a new conversation."


def at_capacity_message() -> str:
    return "You have too many conversations running right now. Please try again in a few minutes."


SENDER_LIMIT_MESSAGES = {
    "message_too_long": "This message is too long. Upload longer documents as files.",
    "message_empty": "Type a message to get an answer.",
    "daily_budget_exhausted": "Your daily spend cap is reached. Try again tomorrow.",
    "max_session_tokens_exhausted": "This conversation has reached its token budget. Send new to start a new one.",
    "rate_limit_exceeded": "You are sending too many messages right now. Try again in a few minutes.",
}


def throttled_message() -> str:
    return "You asked for several links in a short time. Use the newest link I sent, or message me again in 10 minutes."


def lookup_failed_message() -> str:
    return "I couldn't read your Teams profile just now. Send me any message and I'll send you a link."


def unnamed_message(brand: str) -> str:
    return f"Your Teams account has no display name, so it can't be linked to {brand}. Ask your Teams admin."


async def _reply(activity: TeamsActivity, text: str) -> None:
    await sender.send_text(activity.service_url, activity.conversation_id, text)


async def _with_display_name(activity: TeamsActivity) -> TeamsActivity | None:
    if activity.display_name:
        return activity
    name = await sender.member_name(activity.service_url, activity.conversation_id, activity.member_id)
    if name is None:
        return None
    return replace(activity, display_name=name[:_NAME_LIMIT])


async def _send_bind_prompt(activity: TeamsActivity, public_url: str, brand: str) -> None:
    named = await _with_display_name(activity)
    if named is None:
        await _reply(activity, lookup_failed_message())
        return
    activity = named
    account = binding.TeamsAccount(
        tenant_id=activity.tenant_id,
        aad_object_id=activity.aad_object_id,
        display_name=activity.display_name,
    )
    try:
        code = await asyncio.to_thread(binding.issue_code, account)
    except binding.TeamsBindingThrottled:
        await _reply(activity, throttled_message())
        return
    except ValueError:
        await _reply(activity, unnamed_message(brand))
        return
    await _reply(activity, binding.bind_prompt(public_url, code, brand))


def handles(activity: TeamsActivity) -> bool:
    if activity.type == "conversationUpdate":
        wanted = activity.bot_added
    else:
        wanted = activity.type == "message"
    if not wanted:
        return False
    if not _tenant_allowed(activity.tenant_id):
        logger.info("Teams activity from a tenant this bot does not serve was ignored")
        return False
    return True


def _origin_of(activity: TeamsActivity) -> dict[str, str]:
    return {"kind": "teams", "service_url": activity.service_url, "conversation_id": activity.conversation_id}


def _client_msg_id(activity: TeamsActivity) -> str | None:
    if not activity.activity_id:
        return None
    return f"teams:{activity.conversation_id}:{activity.activity_id}"


def _conversation_sink(mgr: Any, chat_id: str, conversation_id: str) -> TeamsSinkBridge | None:
    return next((s for s in _teams_sinks(mgr, chat_id) if s.conversation_id == conversation_id), None)


def _teams_sinks(mgr: Any, chat_id: str) -> list[TeamsSinkBridge]:
    sinks: list[TeamsSinkBridge] = []
    for live in mgr.list_live():
        if getattr(live, "chat_id", None) != chat_id:
            continue
        for entry in getattr(live, "sinks", []):
            sink = getattr(entry, "sink", None)
            if isinstance(sink, TeamsSinkBridge):
                sinks.append(sink)
    return sinks


async def _drop_other_conversations(mgr: Any, chat_id: str, conversation_id: str) -> None:
    for sink in _teams_sinks(mgr, chat_id):
        if sink.conversation_id == conversation_id:
            continue
        await mgr.detach_sink(chat_id, sink)
        await sink.close()


async def _lease(name: str, holder: str, ttl_s: int) -> bool:
    from app.coordination.factory import coordination

    try:
        return await asyncio.to_thread(coordination().lease_acquire, name, holder, ttl_s=ttl_s)
    except Exception:
        logger.warning("Teams lease %s could not be checked; going ahead", name.split(":", 2)[1], exc_info=True)
        return True


async def _release(name: str, holder: str) -> None:
    from app.coordination.factory import coordination

    try:
        await asyncio.to_thread(coordination().lease_release, name, holder)
    except Exception:
        logger.warning("Teams lease could not be released; it expires on its own", exc_info=True)


async def _create_dm_session(mgr: Any, email: str) -> Any:
    from app.chat.types import Surface

    name = f"teams:dm-create:{email.lower()}"
    holder = uuid.uuid4().hex
    deadline = time.monotonic() + CREATE_LOCK_WAIT_SECONDS
    held = await _lease(name, holder, CREATE_LOCK_TTL_SECONDS)
    while not held and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
        held = await _lease(name, holder, CREATE_LOCK_TTL_SECONDS)
    try:
        return await mgr.create_session(user_email=email, surface=Surface.TEAMS_DM)
    finally:
        if held:
            await _release(name, holder)


async def _owned_by_other_gateway(chat_id: str) -> bool:
    from app.chat import routing

    this_gw = routing.this_gateway_id()
    owner = await asyncio.to_thread(routing.owner_of, chat_id)
    return owner is not None and owner != this_gw


def _audit_message(user_id: str, activity: TeamsActivity) -> None:
    import hashlib

    from src.audit_helpers import log_safe

    log_safe(
        user_id=user_id,
        action="teams.message",
        resource="teams:conversation:" + hashlib.sha256(activity.conversation_id.encode()).hexdigest()[:16],
        params={"surface": "dm"},
        client_kind="teams",
    )


async def _send_or_explain(app: Any, activity: TeamsActivity, make_send: Callable[[], Awaitable[Any]]) -> bool:
    from app.chat.claim_retry import send_retrying_claim_busy
    from app.chat.manager import ConcurrencyCapHit, SessionRuntimeUnavailable

    try:
        await send_retrying_claim_busy(app, make_send)
        return True
    except ConcurrencyCapHit:
        await _reply(activity, at_capacity_message())
        return False
    except SessionRuntimeUnavailable as exc:
        await _reply(activity, str(exc))
        return False
    except RuntimeError as exc:
        message = SENDER_LIMIT_MESSAGES.get(str(exc))
        if message is None:
            raise
        await _reply(activity, message)
        return False


async def _start_new_conversation(app: Any, mgr: Any, activity: TeamsActivity, email: str) -> None:
    receipt = f"teams:new:{activity.conversation_id}:{activity.activity_id}"
    holder = uuid.uuid4().hex
    if activity.activity_id and not await _lease(receipt, holder, NEW_COMMAND_TTL_SECONDS):
        return
    repo = app.state.chat_repo
    existing = await asyncio.to_thread(repo.get_teams_dm_session, email)
    if existing is not None:
        try:
            await mgr.kill(existing.id, reason="teams_new")
        except Exception:
            logger.exception("kill failed for %s during a Teams new conversation", existing.id)
            if activity.activity_id:
                await _release(receipt, holder)
            await _reply(activity, reset_failed_message())
            return
        try:
            await asyncio.to_thread(repo.archive_session, existing.id)
        except Exception:
            logger.exception("archive failed for %s during a Teams new conversation", existing.id)
            if activity.activity_id:
                await _release(receipt, holder)
            await _reply(activity, reset_failed_message())
            return
    await _reply(activity, new_conversation_message())


async def _attach_sink(mgr: Any, activity: TeamsActivity, session: Any, email: str) -> bool:
    from app.instance_config import get_instance_brand, get_public_url

    sink = TeamsSinkBridge(
        service_url=activity.service_url,
        conversation_id=activity.conversation_id,
        chat_id=session.id,
        owner=email,
        web_base=get_public_url() or "",
        brand=get_instance_brand(),
    )
    schedule(mgr.attach(session.id, sink))
    if not await mgr.wait_until_live(session.id):
        await _reply(activity, starting_message(get_instance_brand()))
        return False
    return True


async def _handle_message(app: Any, activity: TeamsActivity, user_id: str) -> None:
    from app.auth.access import can_access
    from app.chat.manager import is_blank_message
    from app.instance_config import chat_message_max_chars, get_instance_brand
    from app.resource_types import ResourceType
    from src.repositories import users_repo

    user = await asyncio.to_thread(users_repo().get_by_id, user_id)
    email = (user or {}).get("email")
    if not email:
        await _reply(activity, no_access_message(get_instance_brand()))
        return
    allowed = await asyncio.to_thread(can_access, user_id, ResourceType.CHAT.value, "chat")
    if not allowed:
        await _reply(activity, no_access_message(get_instance_brand()))
        return
    await asyncio.to_thread(_audit_message, user_id, activity)
    text = activity.text
    if is_blank_message(text):
        await _reply(activity, SENDER_LIMIT_MESSAGES["message_empty"])
        return
    if len(text) > chat_message_max_chars():
        await _reply(activity, SENDER_LIMIT_MESSAGES["message_too_long"])
        return
    mgr = getattr(app.state, "chat_manager", None)
    if mgr is None:
        logger.warning("Teams message could not be answered: this process runs no chat manager")
        await _reply(activity, chat_unavailable_message())
        return
    if text.strip().lower() in NEW_COMMANDS:
        await _start_new_conversation(app, mgr, activity, email)
        return
    stop = asyncio.Event()
    typing = asyncio.create_task(_keep_typing(activity, stop))
    try:
        await _deliver(app, mgr, activity, email, text)
    finally:
        stop.set()
        await asyncio.gather(typing, return_exceptions=True)


async def _keep_typing(activity: TeamsActivity, stop: asyncio.Event) -> None:
    deadline = time.monotonic() + PREPARING_TYPING_MAX_SECONDS
    while not stop.is_set() and time.monotonic() < deadline:
        await sender.send_typing(activity.service_url, activity.conversation_id)
        try:
            await asyncio.wait_for(stop.wait(), timeout=TYPING_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def _deliver(app: Any, mgr: Any, activity: TeamsActivity, email: str, text: str) -> None:
    from app.chat.manager import ConcurrencyCapHit

    try:
        session = await _create_dm_session(mgr, email)
    except ConcurrencyCapHit:
        await _reply(activity, at_capacity_message())
        return
    client_msg_id = _client_msg_id(activity)
    if await _owned_by_other_gateway(session.id):
        await _send_or_explain(
            app,
            activity,
            lambda: mgr.send_user_message(
                session.id, text, reply_origin=_origin_of(activity), client_msg_id=client_msg_id
            ),
        )
        return
    attached = any(s.conversation_id == activity.conversation_id for s in _teams_sinks(mgr, session.id))
    if not attached and not await _attach_sink(mgr, activity, session, email):
        return
    await _drop_other_conversations(mgr, session.id, activity.conversation_id)
    sink = _conversation_sink(mgr, session.id, activity.conversation_id)
    if sink is not None:
        sink.start_typing(for_seconds=AWAITING_TURN_TYPING_SECONDS)
    sent = False
    try:
        sent = await _send_or_explain(
            app, activity, lambda: mgr.send_user_message(session.id, text, client_msg_id=client_msg_id)
        )
    finally:
        if not sent and sink is not None:
            await sink.stop_typing()


async def dispatch_activity(activity: TeamsActivity, app: Any) -> None:
    from app.instance_config import get_instance_brand, get_public_url

    if not handles(activity):
        return
    brand = get_instance_brand()
    user_id = await asyncio.to_thread(binding.user_id_for, activity.tenant_id, activity.aad_object_id)
    if user_id is None:
        await _send_bind_prompt(activity, get_public_url(), brand)
        return
    if activity.type == "message":
        await _handle_message(app, activity, user_id)
        return
    await _reply(activity, linked_message(brand))


async def _run_logged(coro: Coroutine[Any, Any, None]) -> None:
    try:
        await coro
    except Exception:
        logger.exception("Teams activity dispatch failed")


def schedule(coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
    task = asyncio.create_task(_run_logged(coro))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task
