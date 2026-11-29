from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


def mirror_safely(conn: Any, what: str, action: Callable[[], None]) -> None:
    try:
        with conn.begin_nested():
            action()
    except Exception:
        logger.exception("the search index mirror of %s could not be updated", what)
