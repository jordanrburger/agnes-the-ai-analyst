"""``notify_new_grantees`` — telling a new artifact grantee (spec §1
"Telling the person").

Unit-level: every collaborator (repos, senders) is a fake or a monkeypatched
function, so these tests never touch a database or a network.
"""

from __future__ import annotations

import pytest

from src.artifacts.grants import GrantDiff
from src.artifacts.share_notify import notify_new_grantees

ARTIFACT = {"id": "art1", "title": "Q3 <Plan>", "share_id": "sid1"}
SHARER = {"id": "owner1", "name": "Alice Owner", "email": "alice@test.com"}


class _FakeArtifactsRepo:
    def __init__(self, levels: dict[str, str]):
        self.levels = levels

    def user_level(self, artifact_id: str, user_id: str) -> str | None:
        assert artifact_id == ARTIFACT["id"]
        return self.levels.get(user_id)

    def get_version(self, artifact_id: str, number: int) -> dict | None:
        return {"summary": "November revenue forecast"} if number == 2 else None

    def user_grants_for(self, artifact_id: str) -> list[dict]:
        return [
            {"user_id": uid, "level": lvl, "assigned_at": f"2026-10-06T10:00:00+00:00#{uid}"}
            for uid, lvl in self.levels.items()
            if lvl
        ]


class _FakeUsersRepo:
    def __init__(self, users: dict[str, dict]):
        self.users = users

    def get_by_id(self, user_id: str) -> dict | None:
        return self.users.get(user_id)


class _FakeReaderService:
    def reader_urls(self, artifact: dict) -> dict:
        return {"url": f"https://reader.example.com/p/{artifact['share_id']}"}


@pytest.fixture(autouse=True)
def _wire(monkeypatch):
    """Default: two active grantees (bob, carol) both still at their diff
    level, a working reader-url service, and recording fake senders. SMTP is
    "configured" (send_user_email checks ``smtp_configured()`` before
    attempting a send) — the not-configured case gets its own test."""
    monkeypatch.setenv("SMTP_HOST", "smtp.test.invalid")
    levels = {"bob1": "read", "carol1": "manage"}
    users = {
        "bob1": {"id": "bob1", "email": "bob@test.com", "name": "Bob", "active": True},
        "carol1": {"id": "carol1", "email": "carol@test.com", "name": "Carol", "active": True},
    }
    monkeypatch.setattr("src.repositories.artifacts_repo", lambda: _FakeArtifactsRepo(levels))
    monkeypatch.setattr("src.repositories.users_repo", lambda: _FakeUsersRepo(users))
    monkeypatch.setattr("src.artifacts.service.service", lambda: _FakeReaderService())

    sent = {"emails": [], "telegram": [], "slack": []}

    def _smtp(to_email, subject, body_text, body_html=None):
        sent["emails"].append((to_email, subject, body_text, body_html))

    def _telegram(user_id, text):
        sent["telegram"].append((user_id, text))
        return True

    def _slack(user_id, text):
        sent["slack"].append((user_id, text))
        return True

    monkeypatch.setattr("app.auth._common.send_smtp_email", _smtp)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", _telegram)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", _slack)
    return sent, levels, users


def test_added_and_raised_notified_removed_and_lowered_not(_wire):
    sent, *_ = _wire
    diff = GrantDiff(
        added=[("bob1", "read")],
        raised=[("carol1", "manage")],
        lowered=[("dave1", "read")],
        removed=[("erin1", "read")],
    )
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)

    notified_emails = {e[0] for e in sent["emails"]}
    assert notified_emails == {"bob@test.com", "carol@test.com"}
    notified_telegram = {t[0] for t in sent["telegram"]}
    assert notified_telegram == {"bob1", "carol1"}


def test_revoked_before_send_skips(_wire):
    sent, levels, _users = _wire
    # bob's grant is revoked between commit and send.
    del levels["bob1"]
    diff = GrantDiff(added=[("bob1", "read")])
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)
    assert sent["emails"] == []
    assert sent["telegram"] == []


def test_deactivated_before_send_skips(_wire):
    sent, _levels, users = _wire
    users["bob1"]["active"] = False
    diff = GrantDiff(added=[("bob1", "read")])
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)
    assert sent["emails"] == []
    assert sent["telegram"] == []


def test_malicious_title_escaped_in_html(_wire):
    sent, *_ = _wire
    artifact = {**ARTIFACT, "title": "<script>alert(1)</script>"}
    diff = GrantDiff(added=[("bob1", "read")])
    notify_new_grantees(artifact, diff, sharer=SHARER)
    assert len(sent["emails"]) == 1
    _to, _subject, _text, html_body = sent["emails"][0]
    assert "<script>" not in html_body
    assert "&lt;script&gt;" in html_body


def test_no_smtp_still_sends_telegram(_wire, monkeypatch):
    sent, *_ = _wire

    def _raise(*_a, **_k):
        raise RuntimeError("SMTP_HOST is not configured")

    monkeypatch.setattr("app.auth._common.send_smtp_email", _raise)
    diff = GrantDiff(added=[("bob1", "read")])
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)
    assert sent["emails"] == []
    assert sent["telegram"] == [("bob1", sent["telegram"][0][1])]


def test_smtp_not_configured_skips_email_without_calling_send(_wire, monkeypatch):
    """SMTP simply not being set up is not attempted, let alone logged as a
    failure — distinct from ``test_no_smtp_still_sends_telegram`` above,
    which simulates a configured relay whose send call raises."""
    sent, *_ = _wire
    monkeypatch.delenv("SMTP_HOST", raising=False)

    def _fail_if_called(*_a, **_k):
        raise AssertionError("send_smtp_email must not be called when SMTP isn't configured")

    monkeypatch.setattr("app.auth._common.send_smtp_email", _fail_if_called)
    diff = GrantDiff(added=[("bob1", "read")])
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)
    assert sent["emails"] == []
    assert sent["telegram"] == [("bob1", sent["telegram"][0][1])]


def test_sender_exception_swallowed(_wire, monkeypatch):
    sent, *_ = _wire

    def _raise(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", _raise)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", _raise)
    diff = GrantDiff(added=[("bob1", "read")])
    # Must not raise.
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)
    assert len(sent["emails"]) == 1


def test_no_targets_is_a_noop(_wire):
    sent, *_ = _wire
    diff = GrantDiff(lowered=[("bob1", "read")], removed=[("carol1", "read")])
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)
    assert sent == {"emails": [], "telegram": [], "slack": []}


def test_none_diff_is_a_noop(_wire):
    sent, *_ = _wire
    notify_new_grantees(ARTIFACT, None, sharer=SHARER)
    assert sent == {"emails": [], "telegram": [], "slack": []}


def test_send_user_chat_failed_when_links_cannot_be_read(monkeypatch):
    """Devin 4113011463: a failed send whose link lookup then raises is
    ``failed`` — ``not_linked`` is only for a confirmed absence of links."""
    from src.artifacts import share_notify, watches

    def _boom(*_a, **_k):
        raise RuntimeError("db down")

    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", _boom)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", _boom)
    monkeypatch.setattr(watches, "telegram_chat_id", _boom)
    assert share_notify.send_user_chat("bob1", "hi") == "failed"


def test_send_user_chat_not_linked_when_no_link_exists(monkeypatch):
    from src.artifacts import share_notify, watches

    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", lambda *_a: False)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", lambda *_a: False)
    monkeypatch.setattr(watches, "telegram_chat_id", lambda _u: None)
    monkeypatch.setattr(watches, "slack_user_id", lambda _u: None)
    assert share_notify.send_user_chat("bob1", "hi") == "not_linked"


def test_each_new_grantee_gets_an_inbox_notice_without_document_content(_wire, monkeypatch):
    sent, levels, _ = _wire
    inapp: list[tuple[str, dict]] = []
    monkeypatch.setattr("app.notifications.publish_notification", lambda user, payload: inapp.append((user, payload)))
    levels["dave1"] = None
    diff = GrantDiff(added=[("bob1", "read")], raised=[("carol1", "manage")], lowered=[], removed=[("dave1", "read")])
    notify_new_grantees(ARTIFACT, diff, sharer=SHARER)

    assert sorted(u for u, _ in inapp) == ["bob1", "carol1"]
    bob = dict(inapp)["bob1"]
    assert bob["kind"] == "artifact_share"
    assert bob["title"] == "Q3 <Plan>"
    assert bob["body"].startswith("Shared with you · Alice Owner · ")
    assert "@" not in bob["body"]
    assert bob["url"] == "https://reader.example.com/p/sid1"
    assert bob["target_type"] == "artifact" and bob["target_id"] == "art1"
    assert bob["event_key"] == "artifact_share:art1:read:2026-10-06T10:00:00+00:00#bob1"


def test_an_inbox_failure_does_not_stop_the_email(_wire, monkeypatch):
    sent, *_ = _wire

    def boom(*a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr("app.notifications.publish_notification", boom)
    notify_new_grantees(ARTIFACT, GrantDiff(added=[("bob1", "read")], raised=[], lowered=[], removed=[]), sharer=SHARER)
    assert [e[0] for e in sent["emails"]] == ["bob@test.com"]


def test_email_opens_the_artifact_in_the_app_and_chat_keeps_the_reader_link(_wire, monkeypatch):
    sent, *_ = _wire
    monkeypatch.setattr("src.artifacts.access_request_notify.notify_base_url", lambda: "https://agnes.example.com")
    notify_new_grantees(ARTIFACT, GrantDiff(added=[("bob1", "read")]), sharer=SHARER)
    ((_, subject, text, body_html),) = sent["emails"]
    app_link = f"https://agnes.example.com/artifacts/{ARTIFACT['id']}"
    assert app_link in text and app_link in body_html
    assert "/p/" not in text and "/p/" not in body_html
    assert "reader.example.com/p/" in sent["telegram"][0][1]


def test_email_carries_the_current_version_summary(_wire):
    sent, *_ = _wire
    notify_new_grantees({**ARTIFACT, "head_version": 2}, GrantDiff(added=[("bob1", "read")]), sharer=SHARER)
    ((_, _, text, body_html),) = sent["emails"]
    assert "November revenue forecast" in text and "November revenue forecast" in body_html
