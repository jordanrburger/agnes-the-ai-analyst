from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app.switches import switch_value

logger = logging.getLogger(__name__)


def mirror_enabled() -> bool:
    return bool(switch_value("search_index_mirror"))


def mirror_safely(conn: Any, what: str, action: Callable[[], None], *, removal: bool = False) -> None:
    if not removal and not mirror_enabled():
        return
    try:
        with conn.begin_nested():
            action()
    except Exception:
        logger.exception("the search index mirror of %s could not be updated", what)
