from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

POLL_AGENT_SECONDS = 15
POLL_HUMAN_SECONDS = 60
BLOCKED_RECHECK_SECONDS = 60
SWITCH_OFF_RECHECK_SECONDS = 300
CLAIM_CONTENTION_SECONDS = 10
DEFAULT_PERSON_WAIT_MINUTES = 15
PERSON_WAIT_MINUTES_LIMIT = 60
PERSON_WAITS = ("human", "approval")


def person_wait_seconds() -> int:
    from app.instance_config import get_value

    try:
        minutes = int(get_value("workflows", "person_wait_recheck_minutes", default=DEFAULT_PERSON_WAIT_MINUTES))
    except (TypeError, ValueError):
        minutes = DEFAULT_PERSON_WAIT_MINUTES
    return min(max(minutes, 1), PERSON_WAIT_MINUTES_LIMIT) * 60


def deadline_after(start: datetime | None, minutes: Any) -> datetime | None:
    if not minutes or start is None:
        return None
    try:
        return start + timedelta(minutes=int(minutes))
    except OverflowError:
        return None


_RANK = {
    "cancel": 8,
    "failed": 7,
    "rejected": 6,
    "unknown": 5,
    "blocked": 4,
    "approval": 3,
    "wait": 2,
    "ended": 1,
    "done": 0,
}


@dataclass(frozen=True)
class Status:
    kind: str
    reason: str | None = None
    wake: datetime | None = None
    feedback: Any = None
    code: str | None = None

    @property
    def finished(self) -> bool:
        return self.kind in ("done", "ended")


DONE = Status("done")
ENDED = Status("ended")
CANCEL = Status("cancel", "cancel requested")


def failed(reason: str, code: str | None = None) -> Status:
    return Status("failed", reason, code=code)


def rejected(reason: str, feedback: Any = None) -> Status:
    return Status("rejected", reason, feedback=feedback)


def blocked(reason: str, wake: datetime | None = None, code: str | None = None) -> Status:
    return Status("blocked", reason, wake, code=code)


def unknown(reason: str) -> Status:
    return Status("unknown", reason)


def waiting(reason: str, wake: datetime | None, approval: bool = False) -> Status:
    return Status("approval" if approval else "wait", reason, wake)


def worst(a: Status, b: Status) -> Status:
    if _RANK[b.kind] > _RANK[a.kind]:
        return b
    if _RANK[b.kind] == _RANK[a.kind] and b.wake is not None and (a.wake is None or b.wake < a.wake):
        return replace(a, wake=b.wake)
    return a
