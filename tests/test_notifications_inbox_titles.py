from datetime import UTC, datetime

from app.api.notifications_inbox import _item


def _row(kind: str, title: str, target_type: str | None = None) -> dict:
    return {
        "id": "n1",
        "kind": kind,
        "title": title,
        "target_type": target_type,
        "created_at": datetime(2026, 10, 1, tzinfo=UTC),
    }


def test_store_submission_slug_reads_as_a_name():
    assert _item(_row("store_submission", "weekly-metrics-reviewer", "store_submission"), "u1").title == (
        "Weekly Metrics Reviewer"
    )


def test_store_queue_row_keeps_acronyms():
    assert _item(_row("admin_queue", "Campaign Roi Readout", "store_submissions"), "u1").title == (
        "Campaign ROI Readout"
    )


def test_other_titles_are_left_alone():
    assert _item(_row("admin_queue", "Roi review", "agent_share_requests"), "u1").title == "Roi review"


def test_store_submission_slug_keeps_acronyms():
    assert _item(_row("store_submission", "sql-reviewer", "store_submission"), "u1").title == "SQL Reviewer"
