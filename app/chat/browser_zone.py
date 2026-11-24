from __future__ import annotations

import logging

from app.coordination.base import CoordinationUnavailable
from app.coordination.factory import coordination

logger = logging.getLogger(__name__)

BROWSER_ZONE_TTL_SECONDS = 24 * 3600


def _key(chat_id: str, email: str) -> str:
    return f"chat:browser_tz:{chat_id}:{email.strip().lower()}"


def browser_zone_enabled() -> bool:
    from app.switches import switch_value

    return bool(switch_value("chat_schedule_browser_timezone"))


def remember_browser_zone(chat_id: str, email: str, value: object) -> None:
    from src.personal_agent.settings import valid_timezone

    if not chat_id or not email or not valid_timezone(value) or not browser_zone_enabled():
        return
    try:
        coordination().kv_set(_key(chat_id, email), str(value).strip(), ttl_s=BROWSER_ZONE_TTL_SECONDS)
    except CoordinationUnavailable:
        logger.warning("chat %s: the browser time zone could not be kept", chat_id)


def browser_zone(chat_id: str | None, email: str | None) -> str | None:
    from src.personal_agent.settings import valid_timezone

    if not chat_id or not email or not browser_zone_enabled():
        return None
    try:
        value = coordination().kv_get(_key(chat_id, email))
    except CoordinationUnavailable:
        return None
    return str(value).strip() if valid_timezone(value) else None


def chat_schedule_zone(requested: str | None, owner_id: str, chat_id: str | None, email: str | None) -> str | None:
    from src.personal_agent.settings import user_timezone

    if requested is not None and requested.strip():
        return requested
    zone = browser_zone(chat_id, email)
    if zone is None:
        return requested
    try:
        own = user_timezone(owner_id)
    except Exception:
        logger.warning("chat %s: the time zone of %s could not be read", chat_id, owner_id, exc_info=True)
        return requested
    return requested if own else zone


def keeps_own_zone(zone_name: str, shown_name: str) -> bool:
    return browser_zone_enabled() and zone_name != shown_name
