from __future__ import annotations

from connectors.sharepoint import crawler, failure_class
from src.ingest import runner

CANCELLED = "canceling statement due to statement timeout"
LEGACY_LAST_ERROR = f"ingest_file rejected Book.md: ingest_error: (psycopg.errors.QueryCanceled) {CANCELLED}"
REJECTED_LAST_ERROR = "ingest_file rejected Book.md: ingest_error: (psycopg.errors.DataError) invalid byte sequence"


class _Cancelled(Exception):
    sqlstate = "57014"


def test_an_ingest_rejected_by_a_cancelled_statement_is_a_temporary_failure_not_a_bad_document():
    cancelled = failure_class.ingest_rejected("Book.md", runner._ingest_error_detail(_Cancelled(CANCELLED)))
    rejected = failure_class.ingest_rejected("Book.md", runner._ingest_error_detail(ValueError("invalid byte")))
    spoofed = failure_class.ingest_rejected("canceling statement due to statement timeout.md", {"reason": "x"})

    assert failure_class.ingest_error_class(cancelled) == "other"
    assert failure_class.ingest_error_class(rejected) == "ingest_error"
    assert failure_class.ingest_error_class(spoofed) == "ingest_error"


def test_a_recorded_cancelled_statement_failure_is_retried_but_a_recorded_bad_document_is_still_skipped():
    item = {"id": "1", "cTag": "c1"}

    def state_with(last_error: str) -> dict:
        entry = {"error_class": "ingest_error", "attempts": 5, "last_error": last_error, "item": item}
        return {"failed_items": {"graph:1": entry}}

    for last_error, skipped, doomed in ((LEGACY_LAST_ERROR, False, 0), (REJECTED_LAST_ERROR, True, 1)):
        state = state_with(last_error)
        reason = crawler._doomed_skip_reason(state, "graph:1", item=item, force_reprocess=False)
        assert (reason is not None, crawler._retry_backlog_snapshot(state)["doomed"]) == (skipped, doomed)
