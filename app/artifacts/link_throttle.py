"""The slowdown shared by ``GET /a/{words}`` and ``GET /api/artifacts/by-code/{words}``.

A token bucket of :data:`CAPACITY` opens refilled by one every
:data:`REFILL_S` seconds, kept for the signed-in account and for the client
address (``trusted_client_ip``); a request needs a token from both, and a miss
costs one like a hit. With a bucket empty the request waits for the next
token, at most :data:`MAX_WAIT_S`, with one waiting request per key and
:data:`MAX_WAITERS` in this process; anything else is refused. The buckets
live on the coordination backend, which is the same storage selection the
auth limiter uses (process memory, or Redis where configured), and honour its
``enabled`` switch.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

logger = logging.getLogger(__name__)

CAPACITY = 100
REFILL_S = 2.0
MAX_WAIT_S = 2.0
MAX_WAITERS = 200
IDLE_TTL_S = 600
RETRY_AFTER_S = 2
_GRACE_S = 0.25

_waiting: set[str] = set()


def _keys(request: Request, user: dict[str, Any] | None) -> list[str]:
    from app.auth.rate_limit import _client_ip_key

    keys = []
    if user and user.get("id"):
        keys.append(f"artifact-link:user:{user['id']}")
    keys.append(f"artifact-link:ip:{_client_ip_key(request)}")
    return keys


def _take_now(key: str) -> float:
    from app.coordination.base import CoordinationUnavailable
    from app.coordination.factory import coordination

    try:
        return coordination().bucket_take(key, capacity=CAPACITY, refill_s=REFILL_S, ttl_s=IDLE_TTL_S)
    except CoordinationUnavailable:
        logger.warning("artifact-link throttle: coordination backend unavailable, letting the request through")
        return 0.0


async def _take(key: str, deadline: float) -> bool:
    loop = asyncio.get_running_loop()
    wait = await run_in_threadpool(_take_now, key)
    if wait <= 0:
        return True
    if loop.time() + wait > deadline or key in _waiting or len(_waiting) >= MAX_WAITERS:
        return False
    _waiting.add(key)
    try:
        await asyncio.sleep(wait)
        return await run_in_threadpool(_take_now, key) <= 0
    finally:
        _waiting.discard(key)


async def admit(request: Request, user: dict[str, Any] | None) -> bool:
    """Whether this lookup may run now; it may have waited up to two seconds."""
    from app.auth.rate_limit import limiter

    if not limiter.enabled:
        return True
    deadline = asyncio.get_running_loop().time() + MAX_WAIT_S + _GRACE_S
    for key in _keys(request, user):
        if not await _take(key, deadline):
            logger.info("artifact-link throttle: refused a lookup")
            return False
    return True


__all__ = ["CAPACITY", "MAX_WAITERS", "MAX_WAIT_S", "REFILL_S", "RETRY_AFTER_S", "admit"]
