from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta

from src.corporate_memory.explicit_capture import prepare_statement
from src.repositories.memory_signals_pg import ITEM_REPORT_SOURCE, ORIGIN_ITEM_REPORT, DirectCapReached

REPORT_SIGNAL_KIND = "user_corrected"
REPORTS_PER_DAY = 5
NOTE_MAX_CHARS = 2000


class ReportRefused(Exception):
    def __init__(self, status_code: int, code: str) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code


def report_item(
    item: Mapping, *, user_id: str, note: str, capture_id: str | None = None, source_ref: str | None = None
) -> dict:
    from app.worker.kinds_corporate_memory import enqueue_direct_improvement
    from src.repositories import memory_signals_repo

    prepared = prepare_statement(note)
    try:
        signal = memory_signals_repo().record_direct_capped(
            cap=REPORTS_PER_DAY,
            since=datetime.now(UTC) - timedelta(days=1),
            origin=ORIGIN_ITEM_REPORT,
            source=ITEM_REPORT_SOURCE,
            thread_id=str(item["id"]),
            user_id=user_id,
            subject=str(item.get("title") or "") or prepared.subject,
            statement=prepared.statement,
            pii_findings=prepared.pii_findings,
            confirmed_by_user=True,
            capture_id=capture_id or uuid.uuid4().hex,
            source_ref=source_ref,
            signal_kind=REPORT_SIGNAL_KIND,
        )
    except DirectCapReached as exc:
        raise ReportRefused(429, "report_limit") from exc
    if signal is None:
        raise ReportRefused(409, "report_not_recorded")
    enqueue_direct_improvement()
    return signal
