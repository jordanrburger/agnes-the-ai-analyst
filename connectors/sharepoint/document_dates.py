from __future__ import annotations

import re
from datetime import UTC, date, datetime

_FULL_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_. ]?(\d{2})[-_. ]?(\d{2})(?!\d)")
_YEAR_MONTH = re.compile(r"(?<!\d)((?:19|20)\d{2})[-_. ]?(0[1-9]|1[0-2])(?!\d)")


def _date_in(segment: str) -> date | None:
    masked = segment
    for match in _FULL_DATE.finditer(segment):
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            masked = masked[: match.start()] + " " * (match.end() - match.start()) + masked[match.end() :]
    match = _YEAR_MONTH.search(masked)
    if match:
        return date(int(match.group(1)), int(match.group(2)), 1)
    return None


def path_date(path: str | None, filename: str | None = None) -> date | None:
    segments = [s for s in (path or "").split("/") if s]
    if filename and (not segments or segments[-1] != filename):
        segments.append(filename)
    for segment in reversed(segments):
        found = _date_in(segment)
        if found is not None:
            return found
    return None


def document_date(path: str | None, filename: str | None, modified_at: datetime | date | None) -> str | None:
    found = path_date(path, filename)
    if found is not None:
        return found.isoformat()
    if isinstance(modified_at, datetime):
        return modified_at.date().isoformat()
    if isinstance(modified_at, date):
        return modified_at.isoformat()
    return None


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")
