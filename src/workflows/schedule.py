from __future__ import annotations

import re
from dataclasses import dataclass

_INTERVAL = re.compile(r"^every (\d+)([mh])$")
_AFTER = re.compile(r"^after (\d+)([mh])$")
_CRON = re.compile(r"^cron ((?:\S+\s+){4}\S+)$")


@dataclass(frozen=True)
class Interval:
    minutes: int


@dataclass(frozen=True)
class After:
    minutes: int


@dataclass(frozen=True)
class Cron:
    expression: str


Schedule = Interval | After | Cron


def _minutes(match: re.Match[str]) -> int:
    return int(match.group(1)) * (60 if match.group(2) == "h" else 1)


def parse(text: str) -> Schedule | None:
    stripped = text.strip()
    interval = _INTERVAL.match(stripped)
    if interval is not None:
        return Interval(_minutes(interval))
    after = _AFTER.match(stripped)
    if after is not None:
        return After(_minutes(after))
    cron = _CRON.match(stripped)
    if cron is not None:
        return Cron(cron.group(1))
    return None


def is_after(text: object) -> bool:
    return isinstance(text, str) and isinstance(parse(text), After)
