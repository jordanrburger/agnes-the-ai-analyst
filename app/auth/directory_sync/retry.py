from __future__ import annotations

import random
import time
from collections.abc import Callable
from typing import TypeVar

T = TypeVar("T")

RETRY_CODES = frozenset({"rate_limited", "server_error", "network"})
MAX_ATTEMPTS = 6
BACKOFF_CAP_SECONDS = 60.0
WAIT_CAP_SECONDS = 120.0


class OutOfTime(Exception):
    def __init__(self, cause: Exception) -> None:
        super().__init__(str(cause))
        self.cause = cause


def wait_seconds(error: Exception, attempt: int, jitter: Callable[[], float]) -> float:
    advised = getattr(error, "retry_after", None)
    if advised is not None:
        return float(advised)
    return min(2.0**attempt, BACKOFF_CAP_SECONDS) + jitter()


def check_deadline(deadline: float, cause: Exception, clock: Callable[[], float] = time.monotonic) -> None:
    if clock() >= deadline:
        raise OutOfTime(cause)


def call(
    fn: Callable[[], T],
    *,
    deadline: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    jitter: Callable[[], float] = random.random,
) -> T:
    attempt = 0
    refreshed = False
    while True:
        try:
            return fn()
        except Exception as exc:
            code = getattr(exc, "code", None)
            if code == "unauthorized" and not refreshed:
                refreshed = True
                continue
            if code not in RETRY_CODES or attempt + 1 >= MAX_ATTEMPTS:
                raise
            delay = wait_seconds(exc, attempt, jitter)
            if delay > WAIT_CAP_SECONDS or clock() + delay > deadline:
                raise OutOfTime(exc) from exc
            sleep(delay)
            attempt += 1
