from __future__ import annotations

from contextlib import contextmanager

import pytest

from src.artifacts import access_request_notify as n

ARTIFACT = {"id": "art1", "title": "Q3 <Plan>", "owner_user_id": "owner1"}
REQUEST = {
    "id": "rq1",
    "artifact_id": "art1",
    "requester_user_id": "req1",
    "status": "pending",
    "message": "<script>alert(1)</script> <@U123> @channel see https://evil.example.com/x or evil.example.org",
}


class _Engine:
    @contextmanager
    def begin(self):
        yield None


class _FakeArtifacts:
    engine = _Engine()

    def __init__(self):
        self.counts: dict[tuple, int] = {}

    def get(self, artifact_id):
        return dict(ARTIFACT)

    def bump_counter(self, conn, scope, key, bucket):
        k = (scope, key, bucket)
        self.counts[k] = self.counts.get(k, 0) + 1
        return self.counts[k]


class _FakeRequests:
    def __init__(self, rows):
        self.rows = rows

    def get(self, request_id):
        return self.rows.get(request_id)


class _FakeUsers:
    def __init__(self, users):
        self.users = users

    def get_by_id(self, user_id):
        return self.users.get(user_id)


@pytest.fixture
def wired(monkeypatch):
    users = {
        "owner1": {"id": "owner1", "email": "owner@test.com", "name": "Olivia Owner", "active": True},
        "req1": {"id": "req1", "email": "req1@test.com", "name": "Rob <b>Req</b>", "active": True},
    }
    requests = {"rq1": dict(REQUEST)}
    artifacts = _FakeArtifacts()
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: artifacts)
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsers(users))
    monkeypatch.setattr("src.repositories.artifact_access_requests_repo", lambda: _FakeRequests(requests))
    monkeypatch.setattr("app.auth.public_url.public_base_url", lambda **_: "https://agnes.example.com")
    monkeypatch.setenv("SMTP_HOST", "smtp.test.invalid")
    sent = {"emails": [], "telegram": [], "slack": [], "inapp": []}
    monkeypatch.setattr(
        "app.auth._common.send_smtp_email",
        lambda to, subject, text, body_html=None: sent["emails"].append((to, subject, text, body_html)),
    )
    monkeypatch.setattr(
        "app.artifacts.watch_delivery.send_telegram", lambda uid, text: sent["telegram"].append((uid, text)) or True
    )
    monkeypatch.setattr(
        "app.artifacts.watch_delivery.send_slack",
        lambda uid, text, *, unfurl=True: sent["slack"].append((uid, text, unfurl)) or True,
    )
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload: sent["inapp"].append((user, payload))
    )
    return sent, users, requests, artifacts


def test_message_is_neutralised_per_channel(wired):
    sent, *_ = wired
    n.notify_owner("rq1")
    to, _subject, _text, body_html = sent["emails"][0]
    assert to == "owner@test.com"
    assert "&lt;script&gt;" in body_html and "<script>" not in body_html
    assert "&lt;b&gt;Req&lt;/b&gt;" in body_html and "<b>" not in body_html
    assert "&lt;Plan&gt;" in body_html
    chat = sent["telegram"][0][1]
    assert "<@U123>" not in chat and "@channel" not in chat
    assert "https://evil" not in chat and "evil.example.org" not in chat
    assert "<script>alert(1)</script>" in chat and "&lt;" not in chat and "&amp;" not in chat
    assert "https://agnes.example.com/artifacts/art1#access-requests" in chat
    assert "https://agnes.example.com/artifacts/art1#access-requests" in body_html


def test_slack_payload_is_slack_escaped_and_telegram_is_plain(wired, monkeypatch):
    sent, *_ = wired
    n.notify_owner("rq1")
    telegram = sent["telegram"][0][1]
    assert "Rob <b>Req</b>" in telegram and "&lt;" not in telegram

    sent["telegram"].clear()
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", lambda uid, text: False)
    n.notify_owner("rq1")
    _uid, slack, unfurl = sent["slack"][0]
    assert unfurl is False
    assert "&lt;script&gt;" in slack and "<script>" not in slack
    assert "Rob &lt;b&gt;Req&lt;/b&gt;" in slack
    assert "<@U123>" not in slack and "@channel" not in slack


def test_slack_called_without_unfurl_when_telegram_missing(wired, monkeypatch):
    sent, *_ = wired
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", lambda uid, text: False)
    n.notify_owner("rq1")
    assert sent["slack"] and sent["slack"][0][2] is False


def test_excerpt_truncated_at_500(wired):
    sent, _, requests, _ = wired
    requests["rq1"]["message"] = "a" * 900
    n.notify_owner("rq1")
    chat = sent["telegram"][0][1]
    assert "a" * 500 + "…" in chat and "a" * 501 not in chat
    assert "a" * 500 in sent["emails"][0][2] and "a" * 501 not in sent["emails"][0][2]


def test_owner_cap_20_per_day(wired):
    sent, *_ = wired
    for _ in range(n.OWNER_DAILY_NOTIFY_CAP + 1):
        n.notify_owner("rq1")
    assert len(sent["emails"]) == n.OWNER_DAILY_NOTIFY_CAP
    assert len(sent["telegram"]) == n.OWNER_DAILY_NOTIFY_CAP
    assert len(sent["inapp"]) == n.OWNER_DAILY_NOTIFY_CAP + 1


def test_inactive_owner_no_send(wired):
    sent, users, *_ = wired
    users["owner1"]["active"] = False
    n.notify_owner("rq1")
    assert not any(sent.values())


def test_not_pending_no_send(wired):
    sent, _, requests, _ = wired
    requests["rq1"]["status"] = "approved"
    n.notify_owner("rq1")
    assert not any(sent.values())


def test_owner_reloaded_at_send_time(wired, monkeypatch):
    sent, users, *_ = wired
    users["owner2"] = {"id": "owner2", "email": "new@test.com", "name": "New", "active": True}
    monkeypatch.setattr(_FakeArtifacts, "get", lambda self, aid: {**ARTIFACT, "owner_user_id": "owner2"})
    n.notify_owner("rq1")
    assert sent["emails"][0][0] == "new@test.com"
    assert sent["inapp"][0][0] == "owner2"


def test_inapp_payload_has_no_message(wired):
    sent, *_ = wired
    n.notify_owner("rq1")
    _user, payload = sent["inapp"][0]
    assert payload == {
        "kind": "artifact_access_request",
        "artifact_id": "art1",
        "request_id": "rq1",
        "url": "/artifacts/art1#access-requests",
        "title": "Q3 <Plan>",
        "body": "Wants access · Rob <b>Req</b>",
        "event_key": "access_request:rq1:created",
        "target_type": "artifact_access_request",
        "target_id": "rq1",
    }


def test_a_person_without_a_name_is_shown_by_a_humanised_email_never_the_address(wired):
    _sent, users, *_ = wired
    users["req1"]["name"] = None
    users["req1"]["email"] = "marek.svoboda@test.com"
    n.notify_owner("rq1")
    _user, payload = wired[0]["inapp"][0]
    assert payload["body"] == "Wants access · Marek Svoboda"
    assert "@" not in payload["body"]


def test_the_request_message_never_reaches_the_inbox_row(wired):
    n.notify_owner("rq1")
    _user, payload = wired[0]["inapp"][0]
    assert "script" not in (payload["title"] + payload["body"])
    assert "evil" not in (payload["title"] + payload["body"])


def test_the_inbox_notice_survives_an_email_failure(wired, monkeypatch):
    sent, *_ = wired

    def boom(*a, **k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr("app.auth._common.send_smtp_email", boom)
    n.notify_owner("rq1")
    assert len(sent["inapp"]) == 1


def test_decline_writes_a_neutral_inbox_notice(wired):
    sent, *_ = wired
    n.notify_declined({**REQUEST, "status": "declined", "decided_by": "owner1"})
    user, payload = sent["inapp"][0]
    assert user == "req1"
    assert payload == {
        "kind": "artifact_access_request_declined",
        "title": "Access request",
        "body": "Declined",
        "event_key": "access_request:rq1:declined",
        "target_type": "artifact_access_request",
        "target_id": "rq1",
    }


def test_decline_notice_has_no_reviewer_or_title(wired):
    sent, *_ = wired
    n.notify_declined({**REQUEST, "status": "declined", "decided_by": "owner1"})
    to, subject, text, body_html = sent["emails"][0]
    assert to == "req1@test.com" and subject == "Your access request was declined"
    blob = " ".join([subject, text, body_html, sent["telegram"][0][1]])
    assert "Q3" not in blob and "Olivia" not in blob and "owner" not in blob.lower()


def test_decline_inactive_requester_no_send(wired):
    sent, users, *_ = wired
    users["req1"]["active"] = False
    n.notify_declined(dict(REQUEST))
    assert not any(sent.values())


def test_send_failure_never_raises(wired, monkeypatch, caplog):
    failed: list[str] = []

    def boom(*a, **k):
        failed.append(a[0] if a else "")
        raise RuntimeError("down")

    monkeypatch.setattr("app.auth._common.send_smtp_email", boom)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", boom)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", boom)
    monkeypatch.setattr("app.notifications.publish_notification", boom)
    caplog.set_level("WARNING", logger=n.logger.name)
    assert n.notify_owner("rq1") is None
    assert n.notify_declined(dict(REQUEST)) is None
    monkeypatch.setattr("src.repositories.users_repo", boom)
    assert n.notify_owner("rq1") is None
    assert failed[:2] == ["owner1", "req1"]
    assert [r.getMessage() for r in caplog.records if r.name == n.logger.name] == [
        "access-request: owner notification failed for rq1",
        "access-request: decline inbox notice failed for rq1",
        "access-request: owner notification failed for rq1",
    ]


def test_neutralise_chat_helpers():
    assert n.neutralise_chat("a<b>&c", slack=True) == "a&lt;b&gt;&amp;c"
    assert n.neutralise_chat("a<b>&c") == "a<b>&c"
    assert n.neutralise_chat("x" * 501).endswith("…")
    assert n.neutralise_chat("hi @here") == f"hi @{n.ZERO_WIDTH_SPACE}here"
    assert (
        n.neutralise_chat("http://a.example.com")
        == f"http:/{n.ZERO_WIDTH_SPACE}/a{n.ZERO_WIDTH_SPACE}.example{n.ZERO_WIDTH_SPACE}.com"
    )


def test_slack_transport_payload_disables_unfurl(monkeypatch):

    posted: list[dict] = []

    async def fake_open_im(uid):
        return "D1"

    async def fake_post(channel, text, *, unfurl_links=None, unfurl_media=None):
        posted.append({"channel": channel, "text": text, "unfurl_links": unfurl_links, "unfurl_media": unfurl_media})

    monkeypatch.setattr("services.slack_bot.sender.open_im", fake_open_im)
    monkeypatch.setattr("services.slack_bot.sender.post_channel_message", fake_post)
    monkeypatch.setattr("src.artifacts.watches.slack_user_id", lambda uid: "U1")
    monkeypatch.setattr("src.artifacts.watches.slack_token", lambda: "tok")
    from app.artifacts.watch_delivery import send_slack

    assert send_slack("u", "hello", unfurl=False) is True
    assert send_slack("u", "plain") is True
    assert posted[0]["unfurl_links"] is False and posted[0]["unfurl_media"] is False
    assert posted[1]["unfurl_links"] is None


def test_inactive_requester_no_send(wired):
    sent, users, *_ = wired
    users["req1"]["active"] = False
    n.notify_owner("rq1")
    assert not any(sent.values())
