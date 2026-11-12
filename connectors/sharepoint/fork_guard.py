from __future__ import annotations

import logging
import time
from typing import Any

logger = logging.getLogger(__name__)

FORK_GUARD_MARKER = "is unsafe while filelock"
FORK_GUARD_ATTEMPTS = 40
FORK_GUARD_BACKOFF_S = 0.02
FORK_GUARD_MAX_BACKOFF_S = 1.0


def start_process(proc: Any) -> None:
    for attempt in range(1, FORK_GUARD_ATTEMPTS + 1):
        try:
            proc.start()
            return
        except RuntimeError as exc:
            if FORK_GUARD_MARKER not in str(exc) or attempt == FORK_GUARD_ATTEMPTS:
                raise
            if attempt == 1:
                logger.warning(
                    "sharepoint crawl: a conversion worker start waits for another thread's file lock: %s", exc
                )
            time.sleep(min(FORK_GUARD_MAX_BACKOFF_S, FORK_GUARD_BACKOFF_S * 2 ** (attempt - 1)))
