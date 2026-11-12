from __future__ import annotations

import pytest

import app.notifications as notif
from app.coordination.base import CoordinationUnavailable


class _Repo:
    def __init__(self, fail: bool = False) -> None:
        self.rows: list[dict] = []
        self.fail = fail

    def add(self, **kw):
        if self.fail:
            raise RuntimeError("db down")
        self.rows.append(kw)
        return True


class _Coord:
    def __init__(self, fail: bool = False) -> None:
        self.published: list[tuple[str, str]] = []
        self.fail = fail

    def publish(self, channel, message):
        if self.fail:
            raise CoordinationUnavailable("down")
        self.published.append((channel, message))


@pytest.fixture
def wired(monkeypatch):
    repo = _Repo()
    coord = _Coord()
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: repo)
    monkeypatch.setattr(notif, "coordination", lambda: coord)
    return repo, coord


_ENVELOPE = {"kind": "artifact_mention", "title": "Jana mentioned you", "event_key": "mention:m1"}


def test_an_insert_failure_never_raises_and_still_publishes(monkeypatch):
    coord = _Coord()
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Repo(fail=True))
    monkeypatch.setattr(notif, "coordination", lambda: coord)
    notif.publish_notification("u1", _ENVELOPE)
    assert len(coord.published) == 1


def test_a_publish_failure_still_persists(monkeypatch):
    repo = _Repo()
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: repo)
    monkeypatch.setattr(notif, "coordination", lambda: _Coord(fail=True))
    notif.publish_notification("u1", _ENVELOPE)
    assert len(repo.rows) == 1


def test_title_and_body_are_bounded_and_single_line(wired):
    repo, _ = wired
    notif.publish_notification("u1", {**_ENVELOPE, "title": "a\nb " + "x" * 400, "body": "y" * 900})
    row = repo.rows[0]
    assert "\n" not in row["title"] and len(row["title"]) == notif.INBOX_TITLE_MAX
    assert len(row["body"]) == notif.INBOX_BODY_MAX


def test_an_unsafe_url_is_dropped_but_the_item_is_kept(wired):
    repo, _ = wired
    notif.publish_notification("u1", {**_ENVELOPE, "url": "javascript:alert(1)"})
    assert repo.rows[0]["url"] is None


@pytest.fixture
def origins(monkeypatch):
    monkeypatch.setattr(notif, "_agnes_origins", lambda: {"https://agnes.example.com", "https://hub.example.com", "http://hub.localhost:9100"})


@pytest.mark.parametrize(
    "url",
    [
        "/artifacts/a1#access-requests",
        "/agents/schedules?show=attention",
        "https://agnes.example.com/artifacts/a1",
        "https://hub.example.com/p/s1/review#rv-thread-t1",
        "https://AGNES.example.com/x",
        "https://Hub.Example.Com/p/s1",
        "http://hub.localhost:9100/p/s1",
    ],
)
def test_safe_urls_are_kept(origins, url):
    assert notif.safe_inbox_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "//evil.example.com/x",
        "/\\evil.example.com",
        "https://evil.example.com/x",
        "http://agnes.example.com/x",
        "https://user:pw@agnes.example.com/x",
        "https://user@agnes.example.com/x",
        "javascript:alert(1)",
        "data:text/html,hi",
        "/artifacts/a1\nSet-Cookie: x",
        "/artifacts/\x00a1",
        "artifacts/a1",
        "",
        None,
        42,
        "https://agnes.example.com.evil.com/x",
        "https://evil.com.agnes.example.com/x",
        "https://agnes.example.com@evil.com/x",
        "/artifacts/a1\tx",
        "https://agnes.example.com/x\ny",
        "//evil.com",
        "https://evil.com",
        "https://agnes.example.com:8443/x",
        "http://hub.example.com/p/s1",
        "https://hub.localhost:9100/p/s1",
        "http://hub.localhost/p/s1",
    ],
)
def test_unsafe_urls_are_dropped(origins, url):
    assert notif.safe_inbox_url(url) is None


def test_every_known_kind_has_a_reason_and_an_unknown_one_a_default():
    assert notif.inbox_reason("artifact_access_request") == "You own this artifact"
    assert notif.inbox_reason("artifact_mention") == "You were mentioned"
    assert notif.inbox_reason("artifact_watch") == "You watch this artifact"
    assert notif.inbox_reason("agent_schedule_attention") == "You own this schedule"
    assert notif.inbox_reason("issue_support_reply") == "You reported this issue"
    assert notif.inbox_reason("wallet.low_balance") == "You receive Agent Wallet notices"
    assert notif.inbox_reason("something_new") == "Agnes sent this to you"


def test_an_oversized_event_key_or_kind_drops_the_item_but_still_publishes(wired):
    repo, coord = wired
    notif.publish_notification("u1", {**_ENVELOPE, "event_key": "k" * 10_000})
    notif.publish_notification("u1", {**_ENVELOPE, "kind": "x" * 10_000})
    assert repo.rows == []
    assert len(coord.published) == 2


def test_oversized_target_fields_are_dropped_not_stored(wired):
    repo, _ = wired
    notif.publish_notification("u1", {**_ENVELOPE, "target_type": "t" * 10_000, "target_id": "i" * 10_000})
    assert repo.rows[0]["target_type"] is None and repo.rows[0]["target_id"] is None


def test_resolve_passes_who_handled_it_to_the_repo(monkeypatch):
    resolved: list[tuple] = []

    class _Resolving:
        def resolve(self, event_key, resolution, by_user_id=None):
            resolved.append((event_key, resolution, by_user_id))
            return 1

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Resolving())
    notif.resolve_notifications("access_request:r1:created", "Approved by Petr", by_user_id="u9")
    assert resolved == [("access_request:r1:created", "Approved by Petr", "u9")]


def test_reopen_updates_in_place_and_brings_back_only_handled_work(monkeypatch):
    calls: list[dict] = []

    class _Rolling:
        def upsert_rolling(self, **kw):
            calls.append(kw)
            return True

        def add(self, **kw):
            raise AssertionError("reopen must not insert a second row")

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Rolling())
    notif.record_in_inbox("u1", _ENVELOPE, reopen=True)
    assert len(calls) == 1 and calls[0]["user_id"] == "u1" and calls[0]["rearm"] is False


def test_a_repeat_event_key_is_not_published_live_again(wired, monkeypatch):
    repo, coord = wired
    monkeypatch.setattr(repo, "add", lambda **kw: False)  # inbox already holds this event_key
    notif.publish_notification("u1", dict(_ENVELOPE))
    assert coord.published == []
