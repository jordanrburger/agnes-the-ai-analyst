from __future__ import annotations

import logging
import threading
import time
from functools import partial
from typing import Any

logger = logging.getLogger(__name__)

DRAIN_JOB_KIND = "push-inbox-drain"
DRAIN_DELAY_S = 2.0
PENDING = "pending"
CLOSED = "closed"

_lock = threading.Lock()
_waiting: set[str] = set()


def request_drain(mode: str = PENDING) -> None:
    try:
        from src.push.config import apns_enabled

        if not apns_enabled():
            return
        with _lock:
            if mode in _waiting:
                return
            _waiting.add(mode)
        try:
            _start_timer(mode)
        except Exception:
            with _lock:
                _waiting.discard(mode)
            raise
    except Exception:
        logger.warning("inbox push drain could not be requested", exc_info=True)


def request_drain_on_commit(conn: Any, mode: str = PENDING) -> None:
    from sqlalchemy import event

    try:
        event.listen(conn, "commit", partial(_committed, mode), once=True)
    except Exception:
        logger.warning("inbox push drain could not follow a commit", exc_info=True)


def _committed(mode: str, _conn: Any) -> None:
    request_drain(mode)


def _start_timer(mode: str) -> None:
    timer = threading.Timer(DRAIN_DELAY_S, _fire, (mode,))
    timer.daemon = True
    timer.start()


def _fire(mode: str) -> None:
    with _lock:
        _waiting.discard(mode)
    try:
        enqueue_drain(mode)
    except Exception:
        logger.warning("inbox push drain could not be queued", exc_info=True)


def enqueue_drain(mode: str = PENDING) -> None:
    from src.repositories import jobs_repo

    bucket = int(time.time() // DRAIN_DELAY_S)
    jobs_repo().enqueue(DRAIN_JOB_KIND, {"only": mode}, idempotency_key=f"{DRAIN_JOB_KIND}:{mode}:{bucket}")
