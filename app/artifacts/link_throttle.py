"""The slowdown shared by ``GET /a/{words}`` and ``GET /api/artifacts/by-code/{words}``.

A token bucket of ``burst`` opens refilled by one every ``refill_seconds``,
kept for the signed-in account and for the client address
(``trusted_client_ip``); a request needs a token from both, and a miss costs
one like a hit. With a bucket empty the request waits for the next token, at
most ``max_wait_seconds``, with one waiting request per key and
``max_waiters`` in this process; anything else is refused. The limits are the
``artifacts.readable_link`` group of instance.yaml, read on every call. The
buckets live on the coordination backend, the same storage selection the auth
limiter uses (process memory, or Redis where configured), and honour its
``enabled`` switch. A backend that cannot answer refuses the request: an
unanswered bucket is never a token.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

logger = logging.getLogger(__name__)

DEFAULTS: dict[str, int] = {
    "burst": 100,
    "refill_seconds": 2,
    "max_wait_seconds": 2,
    "max_waiters": 200,
    "idle_ttl_seconds": 600,
}
RETRY_AFTER_S = 2
_GRACE_S = 0.25

_waiting: set[str] = set()
_clock = time.monotonic
_sleep = asyncio.sleep


def _positive(raw: Any, default: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return value if value >= 1 else default


def limits() -> dict[str, int]:
    """``artifacts.readable_link`` from instance.yaml, each a positive integer or its default."""
    from app.instance_config import get_value

    return {
        "burst": _positive(get_value("artifacts", "readable_link", "burst", default=None), DEFAULTS["burst"]),
        "refill_seconds": _positive(
            get_value("artifacts", "readable_link", "refill_seconds", default=None), DEFAULTS["refill_seconds"]
        ),
        "max_wait_seconds": _positive(
            get_value("artifacts", "readable_link", "max_wait_seconds", default=None), DEFAULTS["max_wait_seconds"]
        ),
        "max_waiters": _positive(
            get_value("artifacts", "readable_link", "max_waiters", default=None), DEFAULTS["max_waiters"]
        ),
        "idle_ttl_seconds": _positive(
            get_value("artifacts", "readable_link", "idle_ttl_seconds", default=None), DEFAULTS["idle_ttl_seconds"]
        ),
    }


def _keys(request: Request, user: Any) -> list[str]:
    from app.artifacts.access import human_id
    from app.auth.rate_limit import _client_ip_key

    keys = []
    if user is not None:
        keys.append(f"artifact-link:user:{human_id(user)}")
    keys.append(f"artifact-link:ip:{_client_ip_key(request)}")
    return keys


def _take_now(key: str, config: dict[str, int]) -> float | None:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        return coordination().bucket_take(
            key,
            capacity=config["burst"],
            refill_s=float(config["refill_seconds"]),
            ttl_s=max(config["idle_ttl_seconds"], math.ceil(config["burst"] * config["refill_seconds"])),
        )
    except CoordinationUnavailable:
        logger.warning("artifact-link throttle: coordination backend unavailable, refusing the lookup")
        return None


async def _take(key: str, deadline: float, config: dict[str, int]) -> bool:
    wait = await run_in_threadpool(_take_now, key, config)
    if wait is None:
        return False
    if wait <= 0:
        return True
    if _clock() + wait > deadline or key in _waiting or len(_waiting) >= config["max_waiters"]:
        return False
    _waiting.add(key)
    try:
        await _sleep(wait)
        again = await run_in_threadpool(_take_now, key, config)
        return again is not None and again <= 0
    finally:
        _waiting.discard(key)


async def admit(request: Request, user: Any) -> bool:
    """Whether this lookup may run now; it may have waited for a token first."""
    from app.auth.rate_limit import limiter

    if not limiter.enabled:
        return True
    config = limits()
    deadline = _clock() + config["max_wait_seconds"] + _GRACE_S
    for key in _keys(request, user):
        if not await _take(key, deadline, config):
            logger.info("artifact-link throttle: refused a lookup")
            return False
    return True


__all__ = ["DEFAULTS", "RETRY_AFTER_S", "admit", "limits"]
