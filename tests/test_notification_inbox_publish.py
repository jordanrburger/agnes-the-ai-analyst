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


def test_an_envelope_is_persisted_and_published(wired):
    repo, coord = wired
    notif.publish_notification(
        "u1", {**_ENVELOPE, "url": "/artifacts/a1", "target_type": "artifact", "target_id": "a1", "extra": 1}
    )
    assert repo.rows == [
        {
            "user_id": "u1",
            "kind": "artifact_mention",
            "title": "Jana mentioned you",
            "event_key": "mention:m1",
            "body": None,
            "url": "/artifacts/a1",
            "target_type": "artifact",
            "target_id": "a1",
        }
    ]
    assert len(coord.published) == 1 and coord.published[0][0] == "notify:u1"


@pytest.mark.parametrize("missing", ["kind", "title", "event_key"])
def test_a_payload_without_the_envelope_is_not_persisted(wired, missing):
    repo, coord = wired
    payload = {k: v for k, v in _ENVELOPE.items() if k != missing}
    notif.publish_notification("u1", payload)
    assert repo.rows == []
    assert len(coord.published) == 1


def test_inbox_false_skips_persistence(wired):
    repo, coord = wired
    notif.publish_notification("u1", _ENVELOPE, inbox=False)
    assert repo.rows == []
    assert len(coord.published) == 1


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


def test_the_duckdb_backend_skips_persistence_quietly(monkeypatch):
    from src.repositories import RequiresPostgresBackend

    def _raise():
        raise RequiresPostgresBackend("notifications_inbox")

    coord = _Coord()
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", _raise)
    monkeypatch.setattr(notif, "coordination", lambda: coord)
    notif.publish_notification("u1", _ENVELOPE)
    assert len(coord.published) == 1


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
    monkeypatch.setattr(notif, "_agnes_https_origins", lambda: {"https://agnes.example.com", "https://hub.example.com"})


@pytest.mark.parametrize(
    "url",
    [
        "/artifacts/a1#access-requests",
        "/agents/schedules?show=attention",
        "https://agnes.example.com/artifacts/a1",
        "https://hub.example.com/p/s1/review#rv-thread-t1",
        "https://AGNES.example.com/x",
        "https://Hub.Example.Com/p/s1",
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


def test_clipped_text_ends_with_an_ellipsis(wired):
    repo, _ = wired
    notif.publish_notification("u1", {**_ENVELOPE, "title": "t" * 300, "body": "b" * 900})
    row = repo.rows[0]
    assert row["title"].endswith("…") and row["body"].endswith("…")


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


def test_a_failed_inbox_write_increments_the_failure_metric(monkeypatch):
    from app.observability import metrics

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Repo(fail=True))
    monkeypatch.setattr(notif, "coordination", lambda: _Coord())
    counter = metrics.notification_inbox_write_failures_total.labels(
        kind="artifact_mention", role=metrics.role_label(), replica=metrics._REPLICA_ID
    )
    before = counter._value.get()
    notif.publish_notification("u1", _ENVELOPE)
    assert counter._value.get() == before + 1


def test_a_statement_timeout_from_the_repo_never_reaches_the_producer(monkeypatch):
    import sqlalchemy.exc

    class _Timeout:
        def add(self, **kw):
            raise sqlalchemy.exc.OperationalError(
                "INSERT", {}, Exception("canceling statement due to statement timeout")
            )

    coord = _Coord()
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Timeout())
    monkeypatch.setattr(notif, "coordination", lambda: coord)
    notif.publish_notification("u1", _ENVELOPE)
    assert len(coord.published) == 1


def test_an_unreachable_database_never_reaches_the_producer(monkeypatch):
    def _down():
        raise RuntimeError("could not connect to server")

    coord = _Coord()
    monkeypatch.setattr("src.repositories.notifications_inbox_repo", _down)
    monkeypatch.setattr(notif, "coordination", lambda: coord)
    notif.publish_notification("u1", _ENVELOPE)
    assert len(coord.published) == 1


def test_resolve_marks_the_event_handled_through_the_repo(monkeypatch):
    resolved: list[tuple] = []

    class _Resolving:
        def resolve(self, event_key, resolution, by_user_id=None):
            resolved.append((event_key, resolution, by_user_id))
            return 1

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Resolving())
    notif.resolve_notifications("access_request:r1:created", "Approved by Petr")
    assert resolved == [("access_request:r1:created", "Approved by Petr", None)]


def test_resolve_passes_who_handled_it_to_the_repo(monkeypatch):
    resolved: list[tuple] = []

    class _Resolving:
        def resolve(self, event_key, resolution, by_user_id=None):
            resolved.append((event_key, resolution, by_user_id))
            return 1

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Resolving())
    notif.resolve_notifications("access_request:r1:created", "Approved by Petr", by_user_id="u9")
    assert resolved == [("access_request:r1:created", "Approved by Petr", "u9")]


def test_resolve_on_the_duckdb_backend_does_nothing_quietly(monkeypatch):
    from src.repositories import RequiresPostgresBackend

    def _raise():
        raise RequiresPostgresBackend("notifications_inbox")

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", _raise)
    notif.resolve_notifications("access_request:r1:created")


def test_a_resolve_failure_never_reaches_the_caller(monkeypatch):
    class _Broken:
        def resolve(self, event_key):
            raise RuntimeError("db down")

    monkeypatch.setattr("src.repositories.notifications_inbox_repo", lambda: _Broken())
    notif.resolve_notifications("access_request:r1:created")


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
