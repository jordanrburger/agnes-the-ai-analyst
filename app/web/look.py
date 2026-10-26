from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

LOOK_COOKIE = "agnes_look"
MODES = ("off", "preview", "on")


def look_mode() -> str:
    from app.switches import switch_value

    try:
        mode = str(switch_value("new_look"))
    except Exception:
        logger.warning("new_look: could not read the switch", exc_info=True)
        return "off"
    return mode if mode in MODES else "off"


def look_next(request: Any) -> bool:
    mode = look_mode()
    if mode == "off" or request is None:
        return False
    choice = request.query_params.get("look") or request.cookies.get(LOOK_COOKIE) or ""
    if mode == "on":
        return choice != "current"
    return choice == "next"
