from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from dataclasses import dataclass, replace
from typing import Any

from services.teams_bot import binding, sender
from services.teams_bot.config import teams_settings

logger = logging.getLogger(__name__)

TEAMS_CHANNEL_ID = "msteams"
_NAME_LIMIT = 256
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


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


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
    return f"Your Teams account is linked to {brand}. Chatting with {brand} here in Teams is not available yet."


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


async def dispatch_activity(activity: TeamsActivity) -> None:
    from app.instance_config import get_instance_brand, get_public_url

    if not handles(activity):
        return
    brand = get_instance_brand()
    user_id = await asyncio.to_thread(binding.user_id_for, activity.tenant_id, activity.aad_object_id)
    if user_id is None:
        await _send_bind_prompt(activity, get_public_url(), brand)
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
