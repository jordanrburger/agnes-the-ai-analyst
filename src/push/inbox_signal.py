from __future__ import annotations

import logging
import threading
import time

logger = logging.getLogger(__name__)

DRAIN_JOB_KIND = "push-inbox-drain"
DRAIN_DELAY_S = 2.0

_lock = threading.Lock()
_waiting = False


def request_drain() -> None:
    global _waiting
    try:
        from src.push.config import apns_enabled

        if not apns_enabled():
            return
        with _lock:
            if _waiting:
                return
            _waiting = True
        try:
            _start_timer()
        except Exception:
            with _lock:
                _waiting = False
            raise
    except Exception:
        logger.warning("inbox push drain could not be requested", exc_info=True)


def _start_timer() -> None:
    timer = threading.Timer(DRAIN_DELAY_S, _fire)
    timer.daemon = True
    timer.start()


def _fire() -> None:
    global _waiting
    with _lock:
        _waiting = False
    try:
        enqueue_drain()
    except Exception:
        logger.warning("inbox push drain could not be queued", exc_info=True)


def enqueue_drain() -> None:
    from src.repositories import jobs_repo

    bucket = int(time.time() // DRAIN_DELAY_S)
    jobs_repo().enqueue(DRAIN_JOB_KIND, {}, idempotency_key=f"{DRAIN_JOB_KIND}:{bucket}")
