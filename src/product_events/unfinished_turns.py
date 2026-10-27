from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from src.product_events import emit
from src.product_events.backfill import chat_answers

UNFINISHED_AFTER = timedelta(minutes=30)
LOOKBACK = timedelta(hours=24)


def run(now: datetime | None = None) -> dict[str, Any]:
    from src.repositories import product_events_repo

    if not emit.enabled():
        return {"skipped": "disabled"}
    repo = product_events_repo()
    live_since = repo.state().get("live_since")
    if live_since is None:
        return {"skipped": "not_live_yet"}
    moment = now or datetime.now(UTC)
    end = moment - UNFINISHED_AFTER
    start = max(moment - LOOKBACK, live_since)
    written = 0
    with repo.engine.connect() as conn:
        for event in chat_answers(conn, start, end):
            if event["attrs"]["outcome"] != "completed" and emit.record(**event) is not None:
                written += 1
    return {"written": written}
