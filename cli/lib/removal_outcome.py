from __future__ import annotations

from dataclasses import dataclass

import httpx

UNSUPPORTED = "unsupported"
FAILED = "failed"
TIMEOUT = "timeout"

TIMED_OUT = "timed out"
NOT_SUPPORTED = "this server cannot remove it yet"
REPORTED_FAILURE = "the server reported a failure"


@dataclass(frozen=True)
class Outcome:
    kind: str
    cause: str = ""


def request_failure(exc: Exception) -> Outcome:
    if isinstance(exc, httpx.TimeoutException) or isinstance(exc.__cause__, httpx.TimeoutException):
        return Outcome(TIMEOUT, TIMED_OUT)
    return Outcome(FAILED, f"request failed ({type(exc.__cause__ or exc).__name__})")


def refused(status_code: int) -> Outcome:
    return Outcome(FAILED, f"HTTP {status_code}")
