"""Comment and agent-sharing emails render in the shared email layout."""

import pytest

from app.services.agent_share_notify import _decision_email
from app.worker.kinds_artifact_mentions import _email as mention_email
from app.worker.kinds_artifact_replies import _email as reply_email


@pytest.fixture(autouse=True)
def named_instance(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_instance_name", lambda: "Acme Analyst")


def test_mention_email_quotes_the_comment_and_links_it():
    subject, text, body = mention_email("Petra Novak", "Q4 <plan>", "Can you check <this>?", "https://r.example/c")
    assert subject == "Petra Novak mentioned you in “Q4 <plan>”"
    assert "Petra Novak:\nCan you check <this>?" in text
    assert "&lt;this&gt;" in body and ">Open comment</a>" in body


def test_reply_email_points_to_the_notification_setting():
    subject, text, _ = reply_email("A guest", "Q4 plan", "Fixed it.", None)
    assert subject == "A guest replied in “Q4 plan”"
    assert "under Notifications" in text


ROW = {"status": "rejected", "note": ""}


def test_auto_closed_request_does_not_read_as_declined():
    row = {**ROW, "note": "Closed automatically: the request no longer applied when access was granted"}
    subject, text, _ = _decision_email(
        row,
        kind="Agent",
        name="Digest",
        group="Sales",
        decider="An admin",
        url="https://a.example/x",
        open_label="Open",
    )
    assert subject == "“Digest” already works for Sales"
    assert "declined" not in text.lower()


def test_declined_request_quotes_the_reason():
    row = {**ROW, "note": "Reads finance tables"}
    subject, text, _ = _decision_email(
        row, kind="Agent", name="Digest", group="Sales", decider="Petra", url="https://a.example/x", open_label="Open"
    )
    assert subject == "Petra declined sharing “Digest” with Sales"
    assert "Petra:\nReads finance tables" in text


def test_approved_for_everyone():
    subject, text, _ = _decision_email(
        {"status": "approved"},
        kind="Agent template",
        name="Churn",
        group="everyone",
        decider="Petra",
        url="https://a.example/x",
        open_label="Open template",
    )
    assert subject == "“Churn” is now shared with everyone"
    assert "Everyone can use it now" in text
