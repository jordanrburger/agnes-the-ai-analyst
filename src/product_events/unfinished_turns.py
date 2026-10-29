from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from src.product_events import emit
from src.product_events.backfill import chat_answers

UNFINISHED_AFTER = timedelta(minutes=30)
LOOKBACK = timedelta(days=7)


def run(now: datetime | None = None) -> dict[str, Any]:
    from app.switches import switch_value
    from src.repositories import product_events_repo

    if not (emit.enabled() and switch_value("product_events_unfinished_turns")):
        return {"skipped": "disabled"}
    moment = now or datetime.now(UTC)
    written = 0
    with product_events_repo().engine.connect() as conn:
        for event in chat_answers(conn, moment - LOOKBACK, moment - UNFINISHED_AFTER, only_unrecorded=True):
            if emit.record(**event) is not None:
                written += 1
    return {"written": written}
