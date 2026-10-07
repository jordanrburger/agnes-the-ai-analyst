from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

NIGHT_IN_NAME = re.compile(r"\bnight=(\d{4}-\d{2}-\d{2})\b")


def parse_time(text: str) -> datetime:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"{text!r} has no UTC offset")
    return moment


def night_at(moment: datetime, tz: ZoneInfo, offset_hours: int) -> date:
    return (moment.astimezone(UTC) + timedelta(hours=offset_hours)).astimezone(tz).date()


def night_start(night: date, tz: ZoneInfo, offset_hours: int) -> datetime:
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
    run: dict[str, Any],
    jobs: Sequence[dict[str, Any]],
    gate_jobs: Sequence[str],
    job: str | None = None,
    step: str | None = None,
) -> bool:
    if run.get("status") != "completed":
        return False
    if job is None:
        if step is not None:
            raise ValueError("a step is matched only inside a named job")
        if run.get("conclusion") != "success":
            return False
        return any(item.get("name") not in gate_jobs and item.get("conclusion") == "success" for item in jobs)
    for item in jobs:
        if item.get("name") != job:
            continue
        if step is None:
            if item.get("conclusion") == "success":
                return True
        elif any(
            entry.get("name") == step and entry.get("conclusion") == "success" for entry in item.get("steps") or []
        ):
            return True
    return False
