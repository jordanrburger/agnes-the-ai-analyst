"""Which night a moment or a workflow run belongs to, and whether a run did its step's work.

The one definition the nightly RC chain's clock steps share. A night is named by the date of
its morning: the night of a moment is the date, in the chain's time zone, of that moment plus
the offset (Prague, 3 h: everything from 21:00 on 1 October to 20:59 on 2 October is night
2026-10-02). A run that carries `night=YYYY-MM-DD` in its run name belongs to that night
whatever its clock time, so a run dispatched late, or by hand, still counts for the night it
was started for.

A run did its step's work when it concluded success and a job other than the clock gate
concluded success: a clock-gated run that found the step already done, or the clock outside
its window, also succeeds, but skips every job after the gate.

Standard library only, so the clock gate can run on the runner's system Python before
anything is installed. scripts/rc/runs.py (the semaphore's and the watchdog's run lookup)
carries the same rules and can import them from here.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

NIGHT_IN_NAME = re.compile(r"\bnight=(\d{4}-\d{2}-\d{2})\b")


def parse_time(text: str) -> datetime:
    """A GitHub timestamp (`2026-10-01T22:33:05Z`) as an aware datetime."""
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"{text!r} has no UTC offset")
    return moment


def night_at(moment: datetime, tz: ZoneInfo, offset_hours: int) -> date:
    return (moment.astimezone(UTC) + timedelta(hours=offset_hours)).astimezone(tz).date()


def night_start(night: date, tz: ZoneInfo, offset_hours: int) -> datetime:
    """The first moment of a night, in UTC: midnight of its date minus the offset."""
    return datetime.combine(night, time(0, 0), tzinfo=tz).astimezone(UTC) - timedelta(hours=offset_hours)


def night_of_run(run: dict[str, Any], tz: ZoneInfo, offset_hours: int) -> date:
    match = NIGHT_IN_NAME.search(str(run.get("display_title") or ""))
    if match:
        try:
            return date.fromisoformat(match.group(1))
        except ValueError:
            pass
    return night_at(parse_time(str(run["created_at"])), tz, offset_hours)


def did_work(
    run: dict[str, Any], jobs: Sequence[dict[str, Any]], gate_jobs: Sequence[str], job: str | None = None
) -> bool:
    """Whether a run concluded success with its work job (or any non-gate job) successful."""
    if run.get("status") != "completed" or run.get("conclusion") != "success":
        return False
    if job is not None:
        return any(item.get("name") == job and item.get("conclusion") == "success" for item in jobs)
    return any(item.get("name") not in gate_jobs and item.get("conclusion") == "success" for item in jobs)
