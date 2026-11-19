from __future__ import annotations

from connectors.sharepoint import crawler, failure_class

TIMED_OUT = (
    "ingest_file rejected Book.md: ingest_error: (psycopg.errors.QueryCanceled) "
    "canceling statement due to statement timeout\n[SQL: INSERT INTO corpus_chunks ...]"
)
REJECTED = "ingest_file rejected Book.md: ingest_error: (psycopg.errors.DataError) invalid byte sequence"


def test_an_ingest_rejected_by_a_cancelled_statement_is_a_temporary_failure_not_a_bad_document():
    assert failure_class.ingest_error_class(RuntimeError(TIMED_OUT)) == "other"
    assert failure_class.ingest_error_class(RuntimeError(REJECTED)) == "ingest_error"


def test_a_recorded_cancelled_statement_failure_is_retried_but_a_recorded_bad_document_is_still_skipped():
    item = {"id": "1", "cTag": "c1"}

    def skipped(last_error: str):
        entry = {"error_class": "ingest_error", "attempts": 5, "last_error": last_error, "item": item}
        return crawler._doomed_skip_reason(
            {"failed_items": {"graph:1": entry}}, "graph:1", item=item, force_reprocess=False
        )

    assert skipped(TIMED_OUT) is None
    assert skipped(REJECTED) is not None
