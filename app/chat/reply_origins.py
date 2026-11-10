from __future__ import annotations

import importlib
import logging
from typing import Any

logger = logging.getLogger(__name__)

REPLY_ORIGIN_FACTORIES: dict[str, str] = {
    "teams": "services.teams_bot.sink:sink_for_origin",
}


def origin_kind(origin: Any) -> str | None:
    if not isinstance(origin, dict):
        return None
    kind = origin.get("kind")
    return kind if isinstance(kind, str) and kind in REPLY_ORIGIN_FACTORIES else None


def build_sink(origin: Any, *, chat_id: str, owner_email: str) -> Any | None:
    kind = origin_kind(origin)
    if kind is None:
        logger.warning("reply origin with an unregistered kind ignored for %s", chat_id)
        return None
    module_path, _, attr = REPLY_ORIGIN_FACTORIES[kind].partition(":")
    try:
        factory = getattr(importlib.import_module(module_path), attr)
        return factory(origin, chat_id=chat_id, owner_email=owner_email)
    except Exception:
        logger.warning("reply sink for origin kind %s could not be built for %s", kind, chat_id, exc_info=True)
        return None
