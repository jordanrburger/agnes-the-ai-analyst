"""Walk server-emitted usage events across a whole window (spec 2026-09-16).

``UsageRepository.list_server_events`` returns one page, oldest first. A
caller that reads one page of a larger window silently drops the NEWEST
activity — the accepts that decide whether a follow-up is popular this week.
This helper pages with the ``(occurred_at, id)`` keyset cursor the repos
expose, so the telemetry read and the mining job see every event in the
window, or say when they stopped.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import Any

PAGE_SIZE = 5000


def iter_server_events(repo: Any, event_type: str, since: datetime, *, page_size: int = PAGE_SIZE) -> Iterator[dict]:
    """Every server event of ``event_type`` since ``since``, oldest first."""
    after: tuple[datetime, str] | None = None
    while True:
        page = repo.list_server_events(event_type, since, limit=page_size, after=after)
        yield from page
        if len(page) < page_size:
            return
        last = page[-1]
        after = (last["occurred_at"], last["id"])


def collect_server_events(
    repo: Any, event_type: str, since: datetime, *, max_events: int, page_size: int = PAGE_SIZE
) -> tuple[list[dict], bool]:
    """``(events, truncated)`` — up to ``max_events``, and whether more existed."""
    out: list[dict] = []
    for ev in iter_server_events(repo, event_type, since, page_size=page_size):
        if len(out) >= max_events:
            return out, True
        out.append(ev)
    return out, False
