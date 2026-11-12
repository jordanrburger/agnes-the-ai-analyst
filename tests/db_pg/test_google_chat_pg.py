from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

REPO_ROOT = Path(__file__).resolve().parents[2]
PERSON = "gc-person"
EMAIL = "Person@Example.com"
SPACE = "spaces/AAAA1"


class FakeGoogle:
    def __init__(self) -> None:
        self.directory: dict = {"id": "111", "primaryEmail": "person@example.com", "emails": []}
        self.directory_status = 200
        self.dm_status = 200
        self.post_status = 200
        self.post_error: Exception | None = None
        self.calls: list[tuple[str, str]] = []
        self.posts: list[dict] = []
        self.key: dict = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append((request.method, request.url.host))
        if request.url.host == "admin.googleapis.com":
            return httpx.Response(self.directory_status, json=self.directory)
        if request.method == "GET":
            return httpx.Response(self.dm_status, json={"name": SPACE})
        if self.post_error is not None:
            raise self.post_error
        self.posts.append({"params": dict(request.url.params), "body": json.loads(request.content)})
        return httpx.Response(self.post_status, json={"name": f"{SPACE}/messages/1"})


@pytest.fixture
def google(state_backend, monkeypatch):
    from app import switches
    from src.google_chat import client, sender
    from src.google_chat.secrets import StoredKey
    from src.personal_agent import delivery
    from src.repositories import users_repo

    users_repo().create(id=PERSON, email=EMAIL, name="Person")
    fake = FakeGoogle()
    fake.key["current"] = StoredKey(info={"client_email": "sa@example.iam.gserviceaccount.com"}, fingerprint="f1")
    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "google_chat_notifications" else real(name)
    )
    monkeypatch.setattr(sender, "stored_key", lambda: fake.key["current"])
    monkeypatch.setattr(client, "access_token", lambda stored, scope: "token")
    monkeypatch.setattr(
        client, "http_client", lambda: httpx.Client(transport=httpx.MockTransport(fake.handle), follow_redirects=False)
    )
    monkeypatch.setattr(delivery, "own_hosts", lambda: frozenset())
    return fake


def _binding():
    from src.repositories import google_chat_bindings_repo

    return google_chat_bindings_repo().get(PERSON)


def test_sends_once_bound_with_the_request_id_and_neutralized_markup(google):
    from src.google_chat.sender import send_dm

    result = send_dm(PERSON, "Hi <users/all> see <https://evil.test|here>", request_id="agnes-pa-o1")

    assert (result.status, result.reason) == ("sent", "sent")
    assert google.posts[0]["params"] == {"requestId": "agnes-pa-o1"}
    sent = google.posts[0]["body"]["text"]
    assert "<" not in sent and ">" not in sent and "evil.test" not in sent
    assert _binding()["space"] == SPACE and _binding()["directory_id"] == "111"

    google.calls.clear()
    assert send_dm(PERSON, "again").sent
    assert google.calls == [("POST", "chat.googleapis.com")]


def test_a_changed_workspace_user_is_never_switched_silently(google):
    from src.google_chat.secrets import StoredKey
    from src.google_chat.sender import send_dm

    assert send_dm(PERSON, "first").sent
    google.key["current"] = StoredKey(info={"client_email": "sa@example.iam.gserviceaccount.com"}, fingerprint="f2")
    google.directory = {**google.directory, "id": "222"}

    result = send_dm(PERSON, "second")

    assert (result.status, result.reason) == ("failed", "identity_mismatch")
    assert _binding()["directory_id"] == "111"
    assert send_dm(PERSON, "third", rebind=True).sent
    assert _binding()["directory_id"] == "222"


def test_a_lookup_that_finishes_after_a_rebind_cannot_cache_its_space(google):
    from src.google_chat.sender import send_dm
    from src.repositories import google_chat_bindings_repo

    repo = google_chat_bindings_repo()
    assert send_dm(PERSON, "first").sent
    stale = _binding()
    repo.delete(PERSON)
    repo.upsert(PERSON, directory_id="222", email="person@example.com", key_fingerprint="f1")

    assert repo.set_space(stale, "spaces/OLD") is False
    assert repo.mark_dm_missing(stale, stale["verified_at"]) is False
    assert _binding()["space"] is None and _binding()["directory_id"] == "222"
    assert repo.upsert(PERSON, directory_id="333", email="person@example.com", key_fingerprint="f2") is None
    assert _binding()["directory_id"] == "222"


def test_a_negative_lookup_for_a_replaced_binding_is_a_failure_not_absence(google, monkeypatch):
    from src.google_chat import client, sender
    from src.repositories import google_chat_bindings_repo

    repo = google_chat_bindings_repo()
    google.dm_status = 404
    real_find = client.find_direct_message

    def find_then_rebind(token, directory_id):
        found = real_find(token, directory_id)
        repo.delete(PERSON)
        repo.upsert(PERSON, directory_id="222", email="person@example.com", key_fingerprint="f1")
        return found

    monkeypatch.setattr(client, "find_direct_message", find_then_rebind)

    result = sender.send_dm(PERSON, "x")

    assert (result.status, result.reason) == ("failed", "unavailable")
    assert _binding()["dm_missing_until"] is None


def test_an_unreadable_key_never_settles_a_personal_agent_row_as_skipped(google, monkeypatch):
    from src.google_chat import sender
    from src.google_chat.secrets import UnreadableServiceAccountKey
    from src.personal_agent import delivery

    def unreadable():
        raise UnreadableServiceAccountKey("cannot decrypt")

    monkeypatch.setattr(sender, "stored_key", unreadable)

    assert delivery._linked("google_chat", PERSON) is True
    assert (sender.send_dm(PERSON, "x").status, sender.send_dm(PERSON, "x").reason) == ("failed", "key_invalid")
    assert google.calls == []


def test_a_reassigned_email_is_caught_by_the_hourly_directory_check(google):
    import sqlalchemy as sa

    from src.google_chat.sender import send_dm
    from src.repositories import google_chat_bindings_repo

    assert send_dm(PERSON, "first").sent
    google.directory = {**google.directory, "id": "222"}
    google.calls.clear()
    assert send_dm(PERSON, "within the hour").sent
    assert google.calls == [("POST", "chat.googleapis.com")]

    with google_chat_bindings_repo()._engine.begin() as conn:
        conn.execute(sa.text("UPDATE google_chat_bindings SET verified_at = verified_at - interval '2 hours'"))
    posts = len(google.posts)

    result = send_dm(PERSON, "after the hour")

    assert (result.status, result.reason) == ("failed", "identity_mismatch")
    assert len(google.posts) == posts


def test_an_expired_missing_dm_window_no_longer_marks_the_person_unreachable(google):
    from datetime import UTC, datetime, timedelta

    from src.google_chat.sender import send_dm, status_for
    from src.repositories import google_chat_bindings_repo

    google.dm_status = 404
    assert send_dm(PERSON, "x").reason == "dm_not_found"
    assert status_for(PERSON) == "not_reachable"
    assert google_chat_bindings_repo().mark_dm_missing(_binding(), datetime.now(UTC) - timedelta(seconds=1))
    assert status_for(PERSON) == "ready"


def test_identity_must_carry_the_agnes_email(google):
    from src.google_chat.sender import send_dm

    google.directory = {"id": "111", "primaryEmail": "someone@example.com", "emails": [{"address": "other@x.test"}]}

    assert (send_dm(PERSON, "x").status, send_dm(PERSON, "x").reason) == ("failed", "identity_mismatch")
    google.directory["emails"].append({"address": "PERSON@example.com"})
    assert send_dm(PERSON, "x").sent


def test_missing_dm_is_not_linked_and_cached_for_five_minutes(google):
    from src.google_chat.sender import send_dm

    google.dm_status = 404
    assert (send_dm(PERSON, "x").status, _binding()["dm_missing_until"] is not None) == ("not_linked", True)

    google.calls.clear()
    google.dm_status = 200
    assert send_dm(PERSON, "x").reason == "dm_not_found"
    assert google.calls == []
    assert send_dm(PERSON, "x", rebind=True).sent


@pytest.mark.parametrize(
    ("setup", "expected"),
    [
        (lambda g: setattr(g, "directory_status", 404), ("not_linked", "not_in_directory")),
        (lambda g: g.directory.update(suspended=True), ("not_linked", "inactive_in_workspace")),
        (lambda g: setattr(g, "directory_status", 403), ("failed", "directory_forbidden")),
        (lambda g: setattr(g, "dm_status", 503), ("failed", "unavailable")),
        (lambda g: setattr(g, "post_status", 429), ("failed", "rate_limited")),
        (lambda g: setattr(g, "post_error", httpx.ReadTimeout("slow")), ("failed", "uncertain")),
        (lambda g: setattr(g, "post_error", httpx.ConnectError("down")), ("failed", "unavailable")),
    ],
)
def test_only_confirmed_absence_is_not_linked(google, setup, expected):
    from src.google_chat.sender import send_dm

    setup(google)
    result = send_dm(PERSON, "x")

    assert (result.status, result.reason) == expected


def test_a_stale_space_is_resolved_again_once(google):
    from src.google_chat.sender import send_dm

    assert send_dm(PERSON, "first").sent
    google.post_status = 404

    assert send_dm(PERSON, "second").reason == "chat_forbidden"
    assert [c for c in google.calls if c[0] == "POST"][-2:] == [("POST", "chat.googleapis.com")] * 2
    assert _binding()["space"] is None


def test_opt_out_and_switch_off_make_no_google_call(google, monkeypatch):
    from app import switches
    from src.google_chat.sender import send_dm
    from src.repositories import user_preferences_repo

    user_preferences_repo().set_google_chat_notifications(PERSON, False)
    assert (send_dm(PERSON, "x").status, send_dm(PERSON, "x").reason) == ("not_linked", "opted_out")
    user_preferences_repo().set_google_chat_notifications(PERSON, True)
    monkeypatch.setattr(switches, "switch_value", lambda name: False)
    assert send_dm(PERSON, "x").reason == "disabled"
    assert google.calls == []


def test_share_chat_counts_google_chat_as_linked_unless_confirmed_absent(google, monkeypatch):
    from app.artifacts import watch_delivery
    from src.artifacts import share_notify, watches

    monkeypatch.setattr(watch_delivery, "send_telegram", lambda user_id, text: False)
    monkeypatch.setattr(watch_delivery, "send_slack", lambda user_id, text, **kw: False)
    monkeypatch.setattr(watches, "telegram_chat_id", lambda user_id: None)
    monkeypatch.setattr(watches, "slack_user_id", lambda user_id: None)

    assert share_notify.send_user_chat(PERSON, "shared") == "sent"
    google.post_status = 500
    assert share_notify.send_user_chat(PERSON, "shared") == "failed"
    google.dm_status = 404
    google.post_status = 404
    assert share_notify.send_user_chat(PERSON, "shared") == "not_linked"


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def _outbox(conn, n: int) -> None:
    conn.execute(
        sa.text(
            "INSERT INTO personal_agent_digests (id, user_id, local_date, timezone, cutoff_at) "
            "VALUES (:d, 'u1', DATE '2026-11-01' + :n, 'UTC', now())"
        ),
        {"d": f"d{n}", "n": n},
    )
    conn.execute(
        sa.text("INSERT INTO personal_agent_outbox (id, user_id, digest_id, text) VALUES (:o, 'u1', :d, 't')"),
        {"o": f"o{n}", "d": f"d{n}"},
    )


def test_migration_skips_existing_outbox_rows_and_defaults_new_ones_to_pending(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, "0532_drop_required_identity")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO users (id, email, created_at) VALUES ('u1', 'u1@example.com', now())"))
        conn.execute(sa.text("INSERT INTO user_preferences (user_id, language) VALUES ('u1', 'en')"))
        _outbox(conn, 1)

    command.upgrade(cfg, "0534_google_chat")
    with pg_engine.begin() as conn:
        _outbox(conn, 2)
        states = dict(conn.execute(sa.text("SELECT id, google_chat_state FROM personal_agent_outbox")).all())
        opted = conn.execute(sa.text("SELECT google_chat_notifications FROM user_preferences")).scalar_one()

    assert states == {"o1": "skipped", "o2": "pending"}
    assert opted is True
    command.downgrade(cfg, "0532_drop_required_identity")
