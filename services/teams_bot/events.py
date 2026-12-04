from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from dataclasses import dataclass, replace
from typing import Any

from services.teams_bot import binding, sender
from services.teams_bot.cards import PROMPT_MARKER
from services.teams_bot.config import teams_settings
from services.teams_bot.sink import AWAITING_TURN_TYPING_SECONDS, TYPING_INTERVAL_SECONDS, TeamsSinkBridge

logger = logging.getLogger(__name__)

TEAMS_CHANNEL_ID = "msteams"
PERSONAL = "personal"
CHANNEL = "channel"
GROUP_CHAT = "groupChat"
CONVERSATION_TYPES = frozenset({PERSONAL, CHANNEL, GROUP_CHAT})
_NAME_LIMIT = 256
_TAGS = re.compile(r"<[^>]*>")
_BREAKS = re.compile(r"(?i)<br\s*/?>|</(?:p|div|li|h[1-6]|tr|blockquote|pre)\s*>")
_BLANK_RUNS = re.compile(r"\n{3,}")
NEW_COMMAND_TTL_SECONDS = 86400
CREATE_LOCK_TTL_SECONDS = 30
CREATE_LOCK_WAIT_SECONDS = 10.0
LIVE_WAIT_SECONDS = 120.0
PREPARING_TYPING_MAX_SECONDS = LIVE_WAIT_SECONDS
NEW_COMMANDS = frozenset({"new", "/new"})
STOP_COMMANDS = frozenset({"stop", "/stop"})
_background_tasks: set[asyncio.Task[None]] = set()
_sink_locks: dict[str, tuple[asyncio.Lock, list[int]]] = {}


@contextlib.asynccontextmanager
async def _sink_lock(chat_id: str) -> AsyncIterator[None]:
    lock, users = _sink_locks.setdefault(chat_id, (asyncio.Lock(), [0]))
    users[0] += 1
    try:
        async with lock:
            yield
    finally:
        users[0] -= 1
        if users[0] == 0:
            _sink_locks.pop(chat_id, None)


class _WorkingNote:
    def __init__(self, activity: TeamsActivity, brand: str, receipt: str, holder: str) -> None:
        self._activity = activity
        self._receipt = receipt
        self._holder = holder
        self._task = asyncio.get_running_loop().create_task(self._post(brand))
        self._adopted = False

    @classmethod
    async def start(cls, activity: TeamsActivity, brand: str) -> _WorkingNote | None:
        receipt = f"teams:ack:{activity.conversation_id}:{activity.activity_id}" if activity.activity_id else ""
        holder = uuid.uuid4().hex
        if receipt and not await _lease(receipt, holder, NEW_COMMAND_TTL_SECONDS):
            return None
        return cls(activity, brand, receipt, holder)

    async def _post(self, brand: str) -> str | None:
        activity = self._activity
        note = sender.text_activity(working_message(brand))
        working_id = await sender.post_activity(activity.service_url, activity.conversation_id, note)
        if working_id is None and self._receipt:
            await _release(self._receipt, self._holder)
        return working_id

    def hand_to(self, sink: TeamsSinkBridge) -> None:
        self._adopted = sink.adopt_working(self._task)

    async def withdraw(self) -> None:
        if self._adopted:
            return
        try:
            working_id = await self._task
        except Exception:
            logger.warning("Teams working note could not be posted", exc_info=True)
            return
        if working_id is not None:
            await sender.delete_activity(self._activity.service_url, self._activity.conversation_id, working_id)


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
    conversation_type: str = PERSONAL
    place_id: str = ""
    bot_id: str = ""
    addressed: bool = False
    prompt_chat_id: str = ""

    @property
    def shared(self) -> bool:
        return self.conversation_type != PERSONAL


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def message_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = html.unescape(_TAGS.sub("", _BREAKS.sub("\n", value)))
    return _BLANK_RUNS.sub("\n\n", text).strip()


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _bot_mentions(payload: dict[str, Any], bot_id: str) -> list[str]:
    entities = payload.get("entities")
    if not (bot_id and isinstance(entities, list)):
        return []
    return [
        _text(_dict(entity).get("text"))
        for entity in entities
        if _text(_dict(entity).get("type")) == "mention"
        and _text(_dict(_dict(entity).get("mentioned")).get("id")) == bot_id
    ]


def _without_mentions(value: Any, mentions: list[str]) -> Any:
    if not isinstance(value, str):
        return value
    for mention in mentions:
        if mention:
            value = value.replace(mention, " ")
    return value


def _place_id(conversation_type: str, conversation_id: str, channel_data: dict[str, Any]) -> str:
    if conversation_type == PERSONAL:
        return ""
    channel = _text(_dict(channel_data.get("channel")).get("id"))
    return channel or conversation_id.split(";", 1)[0]


def parse_activity(payload: dict[str, Any]) -> TeamsActivity | None:
    if _text(payload.get("channelId")) != TEAMS_CHANNEL_ID:
        return None
    conversation = _dict(payload.get("conversation"))
    conversation_type = _text(conversation.get("conversationType"))
    if conversation_type not in CONVERSATION_TYPES:
        return None
    account = _dict(payload.get("from"))
    channel_data = _dict(payload.get("channelData"))
    tenant = _dict(channel_data.get("tenant"))
    bot_id = _text(_dict(payload.get("recipient")).get("id"))
    members = payload.get("membersAdded")
    mentions = _bot_mentions(payload, bot_id)
    conversation_id = _text(conversation.get("id"))
    prompt_chat_id = _text(_dict(payload.get("value")).get(PROMPT_MARKER))
    activity = TeamsActivity(
        type=_text(payload.get("type")),
        service_url=_text(payload.get("serviceUrl")),
        conversation_id=conversation_id,
        tenant_id=_text(tenant.get("id")) or _text(conversation.get("tenantId")),
        aad_object_id=_text(account.get("aadObjectId")),
        member_id=_text(account.get("id")),
        display_name=_text(account.get("name"))[:_NAME_LIMIT],
        bot_added=bool(bot_id)
        and isinstance(members, list)
        and any(_text(_dict(member).get("id")) == bot_id for member in members),
        text=message_text(_without_mentions(payload.get("text"), mentions)),
        activity_id=_text(payload.get("id")),
        conversation_type=conversation_type,
        place_id=_place_id(conversation_type, conversation_id, channel_data),
        bot_id=bot_id,
        addressed=bool(mentions or prompt_chat_id),
        prompt_chat_id=prompt_chat_id,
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


def working_message(brand: str) -> str:
    return f"_{brand} is working on it…_"


def starting_message(brand: str) -> str:
    return f"{brand} is still starting up. Please resend your message in a few seconds."


def reset_failed_message() -> str:
    return "I couldn't start a new conversation, so your current one stays open. Send new again in a minute."


def new_conversation_message() -> str:
    return "Your next message starts a new conversation."


def at_capacity_message() -> str:
    return "You have too many conversations running right now. Please try again in a few minutes."


SENDER_LIMIT_MESSAGES = {
    "message_too_long": "This message is too long. Shorten it and send it again.",
    "message_empty": "Type a message to get an answer.",
    "daily_budget_exhausted": "Your daily spend cap is reached. Try again tomorrow.",
    "max_session_tokens_exhausted": "This conversation has reached its token budget. Send new to start a new one.",
    "rate_limit_exceeded": "You are sending too many messages right now. Try again in a few minutes.",
}


def sender_limit_message(kind: str, activity: TeamsActivity) -> str | None:
    if kind == "max_session_tokens_exhausted" and activity.conversation_type == CHANNEL:
        return "This conversation has reached its token budget. Mention me in a new post to start a new one."
    return SENDER_LIMIT_MESSAGES.get(kind)


def stale_prompt_message() -> str:
    return "These suggestions belong to another conversation, so I didn't send it. Ask your question directly instead."


def nothing_to_stop_message() -> str:
    return "Nothing is running right now."


def not_yours_to_stop_message() -> str:
    return "Only the person who started this conversation can stop it."


def throttled_message() -> str:
    return "You asked for several links in a short time. Use the newest link I sent, or message me again in 10 minutes."


def lookup_failed_message() -> str:
    return "I couldn't read your Teams profile just now. Send me any message and I'll send you a link."


def unnamed_message(brand: str) -> str:
    return f"Your Teams account has no display name, so it can't be linked to {brand}. Ask your Teams admin."


def not_enabled_message(brand: str, place_id: str) -> str:
    return f"{brand} isn't enabled here yet. Ask an admin to enable this channel or chat for {brand}: `{place_id}`"


def link_in_chat_message(brand: str) -> str:
    return (
        f"To use {brand}, open a chat with {brand} and send any message. I'll send you a link to connect your account."
    )


def thread_taken_message(brand: str) -> str:
    return (
        f"This thread is someone else's conversation with {brand}. Mention me in a new post to ask your own question."
    )


async def _reply(activity: TeamsActivity, text: str) -> None:
    await sender.send_text(activity.service_url, activity.conversation_id, text)


def direct_chat_needed_message(brand: str) -> str:
    return f"I couldn't send you a private reply. Open a chat with {brand} and send any message."


async def _tell(activity: TeamsActivity, text: str, *, public_text: str | None = None) -> None:
    from app.instance_config import get_instance_brand

    if not activity.shared:
        await _reply(activity, text)
        return
    personal = await sender.open_personal_chat(
        activity.service_url, activity.tenant_id, activity.bot_id, activity.member_id
    )
    if personal is not None and await sender.send_text(activity.service_url, personal, text):
        return
    await _reply(activity, direct_chat_needed_message(get_instance_brand()) if public_text is None else public_text)


async def _with_display_name(activity: TeamsActivity) -> TeamsActivity | None:
    if activity.display_name:
        return activity
    roster = activity.conversation_id.split(";", 1)[0]
    name = await sender.member_name(activity.service_url, roster, activity.member_id)
    if name is None:
        return None
    return replace(activity, display_name=name[:_NAME_LIMIT])


async def _send_bind_prompt(activity: TeamsActivity, public_url: str, brand: str) -> None:
    receipt = f"teams:bind:{activity.conversation_id}:{activity.activity_id}"
    if activity.activity_id and not await _lease(receipt, uuid.uuid4().hex, NEW_COMMAND_TTL_SECONDS):
        return
    named = await _with_display_name(activity)
    if named is None:
        await _tell(activity, lookup_failed_message())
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
        await _tell(activity, throttled_message())
        return
    except ValueError:
        await _tell(activity, unnamed_message(brand))
        return
    await _tell(activity, binding.bind_prompt(public_url, code, brand), public_text=link_in_chat_message(brand))


def handles(activity: TeamsActivity) -> bool:
    if activity.type == "conversationUpdate":
        wanted = activity.bot_added and not activity.shared
    else:
        wanted = activity.type == "message" and (activity.addressed or not activity.shared)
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
    return next((s for s in _teams_sinks(mgr, chat_id) if s.conversation_id == conversation_id and not s.closed), None)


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


async def _drop_other_sinks(mgr: Any, chat_id: str, keep: TeamsSinkBridge) -> None:
    for sink in _teams_sinks(mgr, chat_id):
        if sink is keep or (sink.conversation_id == keep.conversation_id and not sink.closed):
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


async def _lease_waiting(name: str, holder: str) -> bool:
    deadline = time.monotonic() + CREATE_LOCK_WAIT_SECONDS
    held = await _lease(name, holder, CREATE_LOCK_TTL_SECONDS)
    while not held and time.monotonic() < deadline:
        await asyncio.sleep(0.1)
        held = await _lease(name, holder, CREATE_LOCK_TTL_SECONDS)
    return held


async def _create_dm_session(mgr: Any, email: str) -> Any:
    from app.chat.types import Surface

    name = f"teams:dm-create:{email.lower()}"
    holder = uuid.uuid4().hex
    held = await _lease_waiting(name, holder)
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


_AUDIT_SURFACES = {PERSONAL: "dm", CHANNEL: "channel", GROUP_CHAT: "group_chat"}


def _audit_message(user_id: str, activity: TeamsActivity) -> None:
    import hashlib

    from src.audit_helpers import log_safe

    log_safe(
        user_id=user_id,
        action="teams.message",
        resource="teams:conversation:" + hashlib.sha256(activity.conversation_id.encode()).hexdigest()[:16],
        params={"surface": _AUDIT_SURFACES.get(activity.conversation_type, "dm")},
        client_kind="teams",
    )


async def _send_or_explain(app: Any, activity: TeamsActivity, make_send: Callable[[], Awaitable[Any]]) -> bool:
    from app.chat.claim_retry import send_retrying_claim_busy
    from app.chat.manager import ChatShuttingDown, ConcurrencyCapHit, SessionRuntimeUnavailable

    try:
        await send_retrying_claim_busy(app, make_send)
        return True
    except (ChatShuttingDown, ConcurrencyCapHit, SessionRuntimeUnavailable, RuntimeError) as exc:
        message = refusal_message(exc, activity)
        if message is None:
            raise
        await _tell(activity, message)
        return False


def refusal_message(exc: BaseException, activity: TeamsActivity) -> str | None:
    from app.chat.manager import ChatShuttingDown, ConcurrencyCapHit, SessionRuntimeUnavailable, channel_refusal_text

    if isinstance(exc, ChatShuttingDown):
        return chat_unavailable_message()
    if isinstance(exc, ConcurrencyCapHit):
        return at_capacity_message()
    if isinstance(exc, SessionRuntimeUnavailable):
        return channel_refusal_text(exc)
    if isinstance(exc, RuntimeError):
        return sender_limit_message(str(exc), activity)
    return None


def _thread_sessions(conversation_id: str) -> list[Any]:
    from src.repositories import teams_threads_repo

    return list(teams_threads_repo().open_sessions(conversation_id))


async def _current_session_id(app: Any, activity: TeamsActivity, email: str) -> str | None:
    if not activity.shared:
        existing = await asyncio.to_thread(app.state.chat_repo.get_teams_dm_session, email)
        return existing.id if existing is not None else None
    sessions = await asyncio.to_thread(_thread_sessions, activity.conversation_id)
    return next((s.chat_id for s in reversed(sessions) if s.user_email == email), None)


async def _stop_conversation(app: Any, mgr: Any, activity: TeamsActivity, email: str) -> None:
    from app.chat import inbound
    from app.chat.manager import CANCEL_NO_RUNNER, CANCEL_NOT_RUNNING

    chat_id = await _current_session_id(app, activity, email)
    if chat_id is None:
        taken = activity.shared and bool(await asyncio.to_thread(_thread_sessions, activity.conversation_id))
        await _tell(activity, not_yours_to_stop_message() if taken else nothing_to_stop_message())
        return
    try:
        outcome = await mgr.cancel(chat_id, running_only=True)
    except inbound.InboundPublishFailed:
        logger.warning("Teams stop for %s could not reach the gateway that runs it", chat_id)
        await _tell(activity, chat_unavailable_message())
        return
    if outcome in (CANCEL_NO_RUNNER, CANCEL_NOT_RUNNING):
        await _tell(activity, nothing_to_stop_message())


async def _start_new_conversation(app: Any, mgr: Any, activity: TeamsActivity, email: str) -> None:
    receipt = f"teams:new:{activity.conversation_id}:{activity.activity_id}"
    holder = uuid.uuid4().hex
    if activity.activity_id and not await _lease(receipt, holder, NEW_COMMAND_TTL_SECONDS):
        return
    existing_id = await _current_session_id(app, activity, email)
    if existing_id is not None:
        try:
            await mgr.kill(existing_id, reason="teams_new")
        except Exception:
            logger.exception("kill failed for %s during a Teams new conversation", existing_id)
            if activity.activity_id:
                await _release(receipt, holder)
            await _tell(activity, reset_failed_message())
            return
        try:
            await asyncio.to_thread(app.state.chat_repo.archive_session, existing_id)
        except Exception:
            logger.exception("archive failed for %s during a Teams new conversation", existing_id)
            if activity.activity_id:
                await _release(receipt, holder)
            await _tell(activity, reset_failed_message())
            return
    await _reply(activity, new_conversation_message())


async def _attach_sink(mgr: Any, activity: TeamsActivity, chat_id: str, email: str) -> TeamsSinkBridge | None:
    from app.instance_config import get_instance_brand, get_public_url

    sink = TeamsSinkBridge(
        service_url=activity.service_url,
        conversation_id=activity.conversation_id,
        chat_id=chat_id,
        owner=email,
        web_base=get_public_url() or "",
        brand=get_instance_brand(),
    )
    failures: list[BaseException] = []
    attach = schedule(_attach(mgr, chat_id, sink, failures))
    if not await _seated(mgr, chat_id, sink, attach):
        await sink.close()
        refusal = refusal_message(failures[0], activity) if failures else None
        await _tell(activity, refusal or starting_message(get_instance_brand()))
        return None
    return sink


async def _attach(mgr: Any, chat_id: str, sink: TeamsSinkBridge, failures: list[BaseException]) -> None:
    try:
        await mgr.attach(chat_id, sink)
    except Exception as exc:
        failures.append(exc)
        raise


async def _seated(mgr: Any, chat_id: str, sink: TeamsSinkBridge, attach: asyncio.Task[None]) -> bool:
    deadline = time.monotonic() + LIVE_WAIT_SECONDS
    while not any(s is sink for s in _teams_sinks(mgr, chat_id)):
        if attach.done() or time.monotonic() >= deadline:
            return False
        await asyncio.sleep(0.05)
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
        await _tell(activity, no_access_message(get_instance_brand()))
        return
    allowed = await asyncio.to_thread(can_access, user_id, ResourceType.CHAT.value, "chat")
    if not allowed:
        await _tell(activity, no_access_message(get_instance_brand()))
        return
    await asyncio.to_thread(_audit_message, user_id, activity)
    text = activity.text
    if is_blank_message(text):
        await _tell(activity, SENDER_LIMIT_MESSAGES["message_empty"])
        return
    if len(text) > chat_message_max_chars():
        await _tell(activity, SENDER_LIMIT_MESSAGES["message_too_long"])
        return
    mgr = getattr(app.state, "chat_manager", None)
    if mgr is None:
        logger.warning("Teams message could not be answered: this process runs no chat manager")
        await _tell(activity, chat_unavailable_message())
        return
    if activity.prompt_chat_id and activity.prompt_chat_id != await _current_session_id(app, activity, email):
        await _tell(activity, stale_prompt_message())
        return
    command = text.strip().lower()
    if command in STOP_COMMANDS:
        await _stop_conversation(app, mgr, activity, email)
        return
    if command in NEW_COMMANDS and activity.conversation_type != CHANNEL:
        await _start_new_conversation(app, mgr, activity, email)
        return
    note = None
    if activity.conversation_type == CHANNEL and await _thread_open_to(activity, email):
        note = await _WorkingNote.start(activity, get_instance_brand())
    stop = asyncio.Event()
    typing = asyncio.create_task(_keep_typing(activity, stop))
    try:
        await _deliver(app, mgr, activity, email, text, note)
    finally:
        stop.set()
        await asyncio.gather(typing, return_exceptions=True)
        if note is not None:
            await note.withdraw()


async def _thread_open_to(activity: TeamsActivity, email: str) -> bool:
    sessions = await asyncio.to_thread(_thread_sessions, activity.conversation_id)
    return not sessions or any(s.user_email == email for s in sessions)


async def _keep_typing(activity: TeamsActivity, stop: asyncio.Event) -> None:
    if activity.conversation_type == CHANNEL:
        return
    deadline = time.monotonic() + PREPARING_TYPING_MAX_SECONDS
    while not stop.is_set() and time.monotonic() < deadline:
        await sender.send_typing(activity.service_url, activity.conversation_id)
        try:
            await asyncio.wait_for(stop.wait(), timeout=TYPING_INTERVAL_SECONDS)
        except TimeoutError:
            continue


async def _thread_session_id(app: Any, mgr: Any, activity: TeamsActivity, email: str) -> str | None:
    from app.chat.types import Surface
    from app.instance_config import get_instance_brand
    from src.repositories import teams_threads_repo

    name = f"teams:thread-create:{activity.conversation_id}"
    holder = uuid.uuid4().hex
    held = await _lease_waiting(name, holder)
    try:
        sessions = await asyncio.to_thread(_thread_sessions, activity.conversation_id)
        mine = next((s.chat_id for s in reversed(sessions) if s.user_email == email), None)
        if mine is not None:
            return mine
        if activity.conversation_type == CHANNEL and sessions:
            taken = thread_taken_message(get_instance_brand())
            await _tell(activity, taken, public_text=taken)
            return None
        session = await mgr.create_session(user_email=email, surface=Surface.TEAMS_THREAD)
        try:
            await asyncio.to_thread(
                teams_threads_repo().record,
                chat_id=session.id,
                conversation_id=activity.conversation_id,
                user_email=email,
            )
        except Exception:
            with contextlib.suppress(Exception):
                await asyncio.to_thread(app.state.chat_repo.archive_session, session.id)
            raise
        return str(session.id)
    finally:
        if held:
            await _release(name, holder)


async def _session_id(app: Any, mgr: Any, activity: TeamsActivity, email: str) -> str | None:
    if activity.shared:
        return await _thread_session_id(app, mgr, activity, email)
    session = await _create_dm_session(mgr, email)
    return str(session.id)


async def _deliver(
    app: Any, mgr: Any, activity: TeamsActivity, email: str, text: str, note: _WorkingNote | None = None
) -> None:
    from app.chat.manager import ConcurrencyCapHit

    try:
        chat_id = await _session_id(app, mgr, activity, email)
    except ConcurrencyCapHit:
        await _tell(activity, at_capacity_message())
        return
    if chat_id is None:
        return
    client_msg_id = _client_msg_id(activity)
    if await _owned_by_other_gateway(chat_id):
        await _send_or_explain(
            app,
            activity,
            lambda: mgr.send_user_message(
                chat_id, text, reply_origin=_origin_of(activity), client_msg_id=client_msg_id
            ),
        )
        return
    async with _sink_lock(chat_id):
        sink = _conversation_sink(mgr, chat_id, activity.conversation_id)
        if sink is None:
            sink = await _attach_sink(mgr, activity, chat_id, email)
            if sink is None:
                return
        await _drop_other_sinks(mgr, chat_id, sink)
    if note is not None:
        note.hand_to(sink)
    sink.start_typing(for_seconds=AWAITING_TURN_TYPING_SECONDS)
    sent = False
    try:
        with sink.explaining_limits():
            sent = await _send_or_explain(
                app, activity, lambda: mgr.send_user_message(chat_id, text, client_msg_id=client_msg_id)
            )
    finally:
        if not sent:
            await sink.stop_typing()
            await sink.withdraw_working()


def _place_enabled(place_id: str) -> bool:
    from src.repositories import resource_grants_repo, user_groups_repo

    if not place_id:
        return False
    everyone = user_groups_repo().get_by_name("Everyone")
    if not everyone:
        return False
    return bool(resource_grants_repo().has_grant([everyone["id"]], "teams_channel", place_id))


async def dispatch_activity(activity: TeamsActivity, app: Any) -> None:
    from app.instance_config import get_instance_brand, get_public_url

    if not handles(activity):
        return
    brand = get_instance_brand()
    if activity.shared and not await asyncio.to_thread(_place_enabled, activity.place_id):
        not_enabled = not_enabled_message(brand, activity.place_id)
        await _tell(activity, not_enabled, public_text=not_enabled)
        return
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
