from __future__ import annotations

import pytest
import sqlalchemy as sa
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from tests.db_pg._stateful import STATEFUL_SETTINGS
from tests.db_pg.test_artifacts_api_pg import _auth, _skip_unless_pg

pytestmark = pytest.mark.pg_only

OWNER = "analyst1"
PEOPLE = (OWNER, "bob1", "carol1", "dave1")
LEVELS = (None, "read", "manage")


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    from tests.artifacts.fakes import FakeObjectStore

    store = FakeObjectStore()
    monkeypatch.setattr("src.artifacts.store.artifacts_object_store", lambda: store)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.agnes.example.com")
    monkeypatch.setenv("AGNES_ARTIFACTS_EXTERNAL_ACCESS", "allow")


def _token(user_id: str) -> dict:
    from app.auth.jwt import create_access_token

    return _auth(create_access_token(user_id, f"{user_id}@test.com"))


class MentionDelivery(RuleBasedStateMachine):
    client = None
    owner_headers = None
    engine = None
    recorder = None

    def __init__(self) -> None:
        super().__init__()
        made = self.client.post("/api/artifacts", json={"markdown": "# Doc\n\nBody."}, headers=self.owner_headers)
        assert made.status_code == 201, made.text
        self.artifact_id = made.json()["id"]
        self.levels: dict[str, str | None] = {"bob1": None, "carol1": None, "dave1": None}
        self.comments_visible = True
        self.authors: dict[str, str] = {}
        self.thread_ids: list[str] = []
        self.delivered: set[str] = set()
        self.mention_log: list[str] = []
        self.mention_meta: dict[str, dict] = {}
        self.emailed: set[str] = set()
        self.ok_emails: dict[str, int] = {}
        self.hints: dict[str, int] = {}
        self.recorder["ok"].clear()
        self.recorder["hints"].clear()
        self.recorder["current"] = None
        self.recorder["email_ok"] = True

    @staticmethod
    def _email(user_id: str) -> str:
        return "analyst@test.com" if user_id == OWNER else f"{user_id}@test.com"

    def _headers(self, user_id: str) -> dict:
        return self.owner_headers if user_id == OWNER else _token(user_id)

    def _level(self, user_id: str) -> str | None:
        return "manage" if user_id == OWNER else self.levels[user_id]

    def _can_read(self, user_id: str, thread_author: str) -> bool:
        level = self._level(user_id)
        if level is None:
            return False
        return level == "manage" or self.comments_visible or user_id == thread_author

    def _mention_rows(self) -> dict[str, dict]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    sa.text(
                        "SELECT m.id, m.target_id, m.mentioned_user_id, m.mentioned_by_user_id, m.thread_id, "
                        "m.delivered_at, m.email_sent_at, m.last_error FROM artifact_comment_mentions m "
                        "JOIN artifact_comment_threads t ON t.id = m.thread_id WHERE t.artifact_id = :a"
                    ),
                    {"a": self.artifact_id},
                )
                .mappings()
                .all()
            )
        return {r["id"]: dict(r) for r in rows}

    def _thread_count(self) -> int:
        with self.engine.connect() as conn:
            return conn.execute(
                sa.text("SELECT count(*) FROM artifact_comment_threads WHERE artifact_id = :a"),
                {"a": self.artifact_id},
            ).scalar_one()

    def _write(self, url: str, sender: str, targets: list[str], thread_author: str, by_email: bool) -> tuple:
        refs = [self._email(t) if by_email else t for t in targets]
        refused = self._level(sender) is None or any(
            t != sender and not self._can_read(t, thread_author) for t in targets
        )
        before = (self._thread_count(), self._mention_rows())
        response = self.client.post(url, json={"body": "ping", "mentions": refs}, headers=self._headers(sender))
        if refused:
            assert 400 <= response.status_code < 500, response.text
            assert (self._thread_count(), self._mention_rows()) == before
        else:
            assert response.status_code == 201, response.text
        return refused, response, before

    def _after_write(self, before_rows: dict, sender: str, targets: list[str]) -> None:
        after = self._mention_rows()
        fresh = [r for rid, r in after.items() if rid not in before_rows]
        expected = sorted({t for t in targets if t != sender})
        assert sorted(r["mentioned_user_id"] for r in fresh) == expected
        assert all(r["mentioned_by_user_id"] == sender for r in fresh)
        for row in sorted(fresh, key=lambda r: r["mentioned_user_id"]):
            self.mention_log.append(row["id"])
            self.mention_meta[row["id"]] = row

    @rule(
        sender=st.sampled_from(PEOPLE),
        named=st.lists(st.sampled_from(PEOPLE), max_size=3, unique=True),
        by_email=st.booleans(),
    )
    def comment(self, sender, named, by_email) -> None:
        targets = named
        refused, response, before = self._write(
            f"/api/artifacts/{self.artifact_id}/comments", sender, targets, sender, by_email
        )
        if not refused:
            self.authors[response.json()["id"]] = sender
            self.thread_ids.append(response.json()["id"])
            self._after_write(before[1], sender, targets)

    @rule(
        sender=st.sampled_from(PEOPLE),
        index=st.integers(0, 10_000),
        named=st.lists(st.sampled_from(PEOPLE), max_size=3, unique=True),
        by_email=st.booleans(),
    )
    def reply(self, sender, index, named, by_email) -> None:
        targets = named
        if not self.thread_ids:
            return
        thread_id = self.thread_ids[index % len(self.thread_ids)]
        author = self.authors[thread_id]
        can_see_thread = self._can_read(sender, author)
        refs = [self._email(t) if by_email else t for t in targets]
        refused = (
            not can_see_thread
            or self._level(sender) is None
            or any(t != sender and not self._can_read(t, author) for t in targets)
        )
        before = self._mention_rows()
        response = self.client.post(
            f"/api/artifacts/{self.artifact_id}/comments/{thread_id}/replies",
            json={"body": "ping", "mentions": refs},
            headers=self._headers(sender),
        )
        if refused:
            assert 400 <= response.status_code < 500, response.text
            assert self._mention_rows() == before
        else:
            assert response.status_code == 201, response.text
            self._after_write(before, sender, targets)

    @initialize(
        bob=st.sampled_from(("read", "manage")),
        carol=st.sampled_from(("read", "manage")),
        dave=st.sampled_from(LEVELS),
    )
    def share_initially(self, bob, carol, dave) -> None:
        for user, level in (("bob1", bob), ("carol1", carol), ("dave1", dave)):
            self.levels[user] = level
        self._push_sharing()

    def _push_sharing(self) -> None:
        users = [{"email": f"{u}@test.com", "level": lv} for u, lv in self.levels.items() if lv]
        response = self.client.put(
            f"/api/sharing/artifact/{self.artifact_id}", json={"users": users}, headers=self.owner_headers
        )
        assert response.status_code == 200, response.text

    @rule(user=st.sampled_from(("bob1", "carol1", "dave1")), level=st.sampled_from(LEVELS))
    def set_access(self, user, level) -> None:
        self.levels[user] = level
        self._push_sharing()

    @rule(visible=st.booleans())
    def set_comments_visible(self, visible) -> None:
        response = self.client.patch(
            f"/api/artifacts/{self.artifact_id}", json={"comments_visible": visible}, headers=self.owner_headers
        )
        assert response.status_code == 200, response.text
        self.comments_visible = visible

    def _mentionable_holders(self) -> list[str]:
        return sorted(user for user, level in self.levels.items() if level and self._can_read(user, OWNER))

    @precondition(lambda self: bool(self._mentionable_holders()))
    @rule(index=st.integers(0, 10_000))
    def mention_then_revoke(self, index) -> None:
        holders = self._mentionable_holders()
        user = holders[index % len(holders)]
        refused, response, before = self._write(
            f"/api/artifacts/{self.artifact_id}/comments", OWNER, [user], OWNER, False
        )
        assert not refused
        self.authors[response.json()["id"]] = OWNER
        self.thread_ids.append(response.json()["id"])
        self._after_write(before[1], OWNER, [user])
        self.set_access(user, None)

    def _orphaned_pending(self) -> list[str]:
        return [
            mention_id
            for mention_id, row in self.mention_meta.items()
            if mention_id not in self.delivered
            and not self._can_read(row["mentioned_user_id"], self.authors[row["thread_id"]])
        ]

    @precondition(lambda self: bool(self._orphaned_pending()))
    @rule(index=st.integers(0, 10_000), email_ok=st.booleans())
    def deliver_after_access_was_lost(self, index, email_ok) -> None:
        pending = self._orphaned_pending()
        target = pending[index % len(pending)]
        try:
            self._deliver(self.mention_log.index(target), email_ok)
        finally:
            self.recorder["current"] = None

    @rule(index=st.integers(0, 10_000), email_ok=st.booleans())
    def deliver(self, index, email_ok) -> None:
        try:
            self._deliver(index, email_ok)
        finally:
            self.recorder["current"] = None

    def _deliver(self, index, email_ok) -> None:
        from app.worker.kinds_artifact_mentions import run_mention_delivery

        if not self.mention_log:
            return
        mention_id = self.mention_log[index % len(self.mention_log)]
        row = self.mention_meta[mention_id]
        recipient = row["mentioned_user_id"]
        author = self.authors[row["thread_id"]]
        self.recorder["current"] = mention_id
        self.recorder["email_ok"] = email_ok
        emails_before = len(self.recorder["ok"])
        hints_before = len(self.recorder["hints"])
        if mention_id in self.delivered:
            run_mention_delivery({"mention_id": mention_id})
            assert len(self.recorder["ok"]) == emails_before and len(self.recorder["hints"]) == hints_before
            return
        if not self._can_read(recipient, author):
            run_mention_delivery({"mention_id": mention_id})
            assert len(self.recorder["ok"]) == emails_before and len(self.recorder["hints"]) == hints_before
            self.delivered.add(mention_id)
            return
        if mention_id not in self.emailed and not email_ok:
            with pytest.raises(RuntimeError):
                run_mention_delivery({"mention_id": mention_id})
            assert len(self.recorder["ok"]) == emails_before and len(self.recorder["hints"]) == hints_before
            return
        run_mention_delivery({"mention_id": mention_id})
        if mention_id not in self.emailed:
            self.emailed.add(mention_id)
            assert len(self.recorder["ok"]) == emails_before + 1
        else:
            assert len(self.recorder["ok"]) == emails_before
        assert len(self.recorder["hints"]) == hints_before + 1
        self.delivered.add(mention_id)

    @invariant()
    def delivery_guarantees_hold(self) -> None:
        rows = self._mention_rows()
        for row in rows.values():
            assert row["mentioned_user_id"] != row["mentioned_by_user_id"]
            assert (row["delivered_at"] is not None) == (row["id"] in self.delivered)
            assert (row["email_sent_at"] is not None) == (row["id"] in self.emailed)
        per_mention: dict[str, int] = {}
        for mention_id, recipient in self.recorder["ok"]:
            per_mention[mention_id] = per_mention.get(mention_id, 0) + 1
            assert recipient == rows[mention_id]["mentioned_user_id"]
            assert recipient != rows[mention_id]["mentioned_by_user_id"]
        assert all(count == 1 for count in per_mention.values())
        hinted: dict[str, int] = {}
        for mention_id, _recipient in self.recorder["hints"]:
            hinted[mention_id] = hinted.get(mention_id, 0) + 1
        assert all(count == 1 for count in hinted.values())
        assert set(hinted) <= self.delivered


def test_mention_delivery_holds_its_invariants(state_backend, seeded_app_both, pg_engine, monkeypatch):
    _skip_unless_pg(state_backend)
    from src.repositories import users_repo

    for uid, name in (("bob1", "Bob Reader"), ("carol1", "Carol Editor"), ("dave1", "Dave Outsider")):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=name)

    recorder: dict = {"ok": [], "hints": [], "current": None, "email_ok": True}

    def fake_email(user, subject, text, html_body):
        if recorder["current"] is None:
            return True
        if recorder["email_ok"]:
            recorder["ok"].append((recorder["current"], user["id"]))
        return recorder["email_ok"]

    def fake_publish(user, payload):
        if payload.get("kind") != "artifact_mention":
            return
        recorder["hints"].append((recorder["current"], user))

    monkeypatch.setattr("app.auth._common.smtp_configured", lambda: True)
    monkeypatch.setattr("src.artifacts.share_notify.send_user_email", fake_email)
    monkeypatch.setattr("app.notifications.publish_notification", fake_publish)

    machine = type(
        "BoundMentionDelivery",
        (MentionDelivery,),
        {
            "client": seeded_app_both["client"],
            "owner_headers": _auth(seeded_app_both["analyst_token"]),
            "engine": pg_engine,
            "recorder": recorder,
        },
    )
    run_state_machine_as_test(machine, settings=STATEFUL_SETTINGS)
