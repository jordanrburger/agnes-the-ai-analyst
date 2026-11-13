from __future__ import annotations

import pytest

from app.api import admin_people


@pytest.mark.parametrize(
    ("field", "proposed", "sub_line"),
    [("manager", "ceo@example.com", "Manager: ceo@example.com"), ("title", "Staff Engineer", "Title: Staff Engineer")],
)
def test_the_reporter_notice_says_what_changed_not_a_bare_value(
    monkeypatch: pytest.MonkeyPatch, field: str, proposed: str, sub_line: str
) -> None:
    sent: list[dict] = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user_id, payload: sent.append(payload))
    row = {"id": "c1", "reporter_user_id": "u1", "about_email": "zoe@example.com", "field": field, "proposed": proposed}
    admin_people._notify_reporter(row, {"name": "Zoe"}, True)
    assert sent[0]["title"] == "Your correction about Zoe was applied"
    assert sent[0]["body"] == sub_line
