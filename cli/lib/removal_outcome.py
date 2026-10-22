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
    from cli.client import AgnesMaintenanceError

    if isinstance(exc, httpx.ReadTimeout) or isinstance(exc.__cause__, httpx.ReadTimeout):
        return Outcome(TIMEOUT, TIMED_OUT)
    if isinstance(exc, AgnesMaintenanceError):
        return Outcome(FAILED, "the server is in maintenance")
    if isinstance(exc.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)):
        return Outcome(FAILED, "could not reach the server")
    return Outcome(FAILED, type(exc.__cause__ or exc).__name__)


def unsupported() -> Outcome:
    return Outcome(UNSUPPORTED, NOT_SUPPORTED)


def refused(status_code: int) -> Outcome:
    return Outcome(FAILED, f"HTTP {status_code}")
