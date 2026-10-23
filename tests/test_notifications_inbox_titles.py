from datetime import UTC, datetime

from app.api.notifications_inbox import _item


def _title(kind: str, title: str, target_type: str) -> str:
    row = {
        "id": "n1",
        "kind": kind,
        "title": title,
        "target_type": target_type,
        "created_at": datetime(2026, 10, 1, tzinfo=UTC),
    }
    return _item(row, "u1").title


def test_store_titles_read_as_names_and_keep_acronyms():
    assert _title("store_submission", "sql-reviewer", "store_submission") == "SQL Reviewer"
    assert _title("admin_queue", "Campaign Roi Readout", "store_submissions") == "Campaign ROI Readout"
    assert _title("admin_queue", "Roi review", "agent_share_requests") == "Roi review"
