from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only

HOST = "hub.agnes.example.com"
EVERYONE_TEXT = "access for everyone"


@pytest.fixture(autouse=True)
def _artifacts_env(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", HOST)
    monkeypatch.setenv("SMTP_HOST", "smtp.test.invalid")
    monkeypatch.setattr("app.artifacts.headers.main_origin", lambda: "https://agnes.example.com")


@pytest.fixture
def sent(monkeypatch):
    out = {"email": [], "telegram": [], "slack": [], "inbox": []}

    def _smtp(to, subject, text, html):
        out["email"].append({"to": to, "subject": subject, "text": text})

    def _telegram(user_id, text):
        out["telegram"].append((user_id, text))
        return True

    def _slack(user_id, text):
        out["slack"].append((user_id, text))
        return True

    monkeypatch.setattr("app.auth._common.send_smtp_email", _smtp)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_telegram", _telegram)
    monkeypatch.setattr("app.artifacts.watch_delivery.send_slack", _slack)
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **_k: out["inbox"].append((user, payload))
    )
    return out


@pytest.fixture
def world(state_backend, seeded_app_both):
    if state_backend != "pg":
        pytest.skip("artifact access ends are Postgres-only (A3 ratchet)")
    from src.repositories import artifacts_repo, users_repo

    for uid in ("own1", "own2", "target1"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid.title())
    engine = artifacts_repo().engine
    return engine


def _artifact(engine, artifact_id: str, owner: str = "own1", title: str = "Quarterly <plan>") -> str:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO artifacts (id, share_id, owner_user_id, title, status, created_at, updated_at) "
                "VALUES (:id, :sid, :o, :t, 'final', now(), now())"
            ),
            {"id": artifact_id, "sid": f"s-{artifact_id}", "o": owner, "t": title},
        )
    return artifact_id


def _end(artifact_id: str, kind: str, target_id: str = "", *, minutes: int):
    from src.repositories import artifact_access_ends_repo

    artifact_access_ends_repo().set(
        artifact_id, kind, target_id, datetime.now(UTC) + timedelta(minutes=minutes), set_by="own1"
    )


def _row(engine, artifact_id: str, kind: str, target_id: str = "") -> dict:
    with engine.connect() as conn:
        return dict(
            conn.execute(
                sa.text(
                    "SELECT * FROM artifact_access_ends WHERE artifact_id = :a AND target_kind = :k AND target_id = :t"
                ),
                {"a": artifact_id, "k": kind, "t": target_id},
            )
            .mappings()
            .one()
        )


def _audited(engine, artifact_id: str) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            sa.text("SELECT params FROM audit_log WHERE action = 'artifact.access.ended' AND resource = :r"),
            {"r": f"artifact:{artifact_id}"},
        ).scalars()
        return [p if isinstance(p, dict) else json.loads(p) for p in rows]


def _tick() -> dict:
    from app.worker.kinds_artifact_access_ends import run_access_ends

    return run_access_ends({})


def test_an_elapsed_end_is_audited_exactly_once_across_ticks(world, sent):
    _artifact(world, "a1")
    _end("a1", "public_link", minutes=-5)
    assert _tick()["ended"] == 1
    assert _tick()["ended"] == 0
    rows = _audited(world, "a1")
    assert len(rows) == 1 and rows[0]["target_kind"] == "public_link"
    assert _row(world, "a1", "public_link")["ended_recorded_at"] is not None


def test_a_replaced_end_is_audited_and_reminded_on_its_own(world, sent):
    _artifact(world, "a1")
    _end("a1", "everyone", minutes=-5)
    _tick()
    first = _row(world, "a1", "everyone")["schedule_id"]
    _end("a1", "everyone", minutes=60)
    row = _row(world, "a1", "everyone")
    assert row["schedule_id"] != first and row["ended_recorded_at"] is None
    assert _tick()["reminded"] == 1
    _end("a1", "everyone", minutes=-5)
    assert _tick()["ended"] == 1
    schedules = {r["schedule_id"] for r in _audited(world, "a1")}
    assert len(schedules) == 2


def test_the_reminder_goes_once_inside_the_window_with_title_target_and_date(world, sent):
    _artifact(world, "a1")
    _end("a1", "everyone", minutes=60)
    assert _tick()["reminded"] == 1
    assert _tick()["reminded"] == 0
    assert len(sent["email"]) == 1 and len(sent["telegram"]) == 1 and len(sent["inbox"]) == 1
    text = sent["email"][0]["text"]
    assert "Quarterly <plan>" in text and "Everyone loses access" in text and "UTC" in text
    assert "https://agnes.example.com/artifacts/a1#pd-access" in text
    assert sent["email"][0]["to"] == "own1@test.com"
    assert _row(world, "a1", "everyone")["reminded_at"] is not None
    body = sent["inbox"][0][1]["body"]
    assert EVERYONE_TEXT in body and re.search(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2} UTC", body)


def test_a_trashed_artifact_gets_no_reminder_until_it_is_restored(world, sent):
    _artifact(world, "a1")
    with world.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = 'a1'"))
    _end("a1", "everyone", minutes=60)
    assert _tick()["reminded"] == 0
    assert sent["email"] == [] and sent["telegram"] == [] and sent["inbox"] == []
    assert _row(world, "a1", "everyone")["reminded_at"] is None
    with world.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'draft' WHERE id = 'a1'"))
    assert _tick()["reminded"] == 1
    assert len(sent["email"]) == 1


def test_no_reminder_for_a_passed_end_or_one_outside_the_window_or_when_off(world, sent, monkeypatch):
    _artifact(world, "a1")
    _artifact(world, "a2")
    _end("a1", "public_link", minutes=-5)
    _end("a2", "public_link", minutes=60 * 24 * 30)
    _tick()
    assert sent["email"] == [] and sent["inbox"] == []
    _artifact(world, "a3")
    _end("a3", "public_link", minutes=60)
    monkeypatch.setattr("app.worker.kinds_artifact_access_ends._reminder_hours", lambda: 0)
    _tick()
    assert sent["email"] == []
    assert _row(world, "a3", "public_link")["reminded_at"] is None


def test_the_reminder_hours_default_to_72():
    from app.instance_config import artifacts_config

    assert artifacts_config()["access_end_reminder_hours"] == 72


def test_the_current_owner_after_a_transfer_gets_the_reminder_and_names_the_group(world, sent):
    from src.repositories import user_groups_repo

    group = user_groups_repo().create(name="Finance team")
    _artifact(world, "a1")
    _end("a1", "group", group["id"], minutes=60)
    with world.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET owner_user_id = 'own2' WHERE id = 'a1'"))
    assert _tick()["reminded"] == 1
    assert [m["to"] for m in sent["email"]] == ["own2@test.com"]
    assert "Finance team" in sent["email"][0]["text"]
    assert [u for u, _ in sent["telegram"]] == ["own2"]


def test_a_failing_channel_is_recorded_and_the_others_still_go(world, sent, monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("smtp down")

    monkeypatch.setattr("app.auth._common.send_smtp_email", _boom)
    _artifact(world, "a1")
    _end("a1", "user", "target1", minutes=60)
    result = _tick()
    assert result["failed"] == 1
    assert _row(world, "a1", "user", "target1")["last_error"] == "failed: email"
    assert sent["telegram"] and sent["inbox"]
    assert _tick()["reminded"] == 0


def test_a_failing_row_does_not_block_the_next_one_under_the_batch_cap(world, sent, monkeypatch):
    from src.repositories import artifact_access_ends_repo

    monkeypatch.setattr("app.worker.kinds_artifact_access_ends.BATCH", 2)
    for index, artifact_id in enumerate(("a1", "a2", "a3")):
        _artifact(world, artifact_id)
        _end(artifact_id, "public_link", minutes=-30 + index)
    repo = artifact_access_ends_repo()
    real = type(repo).record_ended

    def _record(self, artifact_id, kind, target_id=""):
        if artifact_id == "a1":
            raise RuntimeError("audit down")
        return real(self, artifact_id, kind, target_id)

    monkeypatch.setattr(type(repo), "record_ended", _record)
    _tick()
    _tick()
    assert len(_audited(world, "a2")) == 1 and len(_audited(world, "a3")) == 1
    assert _audited(world, "a1") == []
    assert _row(world, "a1", "public_link")["last_error"].startswith("audit_failed@")


def test_nothing_runs_while_artifacts_are_off(world, sent, monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "0")
    _artifact(world, "a1")
    _end("a1", "public_link", minutes=-5)
    _artifact(world, "a2")
    _end("a2", "public_link", minutes=60)
    assert _tick() == {"status": "skipped", "reason": "artifacts_disabled"}
    assert _audited(world, "a1") == [] and sent["email"] == []


def test_an_all_failed_backlog_larger_than_the_cap_rotates_fairly(world, sent, monkeypatch):
    from src.repositories import artifact_access_ends_repo

    monkeypatch.setattr("app.worker.kinds_artifact_access_ends.BATCH", 2)
    ids = [f"b{i}" for i in range(5)]
    for index, artifact_id in enumerate(ids):
        _artifact(world, artifact_id)
        _end(artifact_id, "public_link", minutes=-60 + index)
    repo = artifact_access_ends_repo()
    real = type(repo).record_ended
    attempted: list[str] = []

    def _record(self, artifact_id, kind, target_id=""):
        attempted.append(artifact_id)
        if artifact_id != "b4":
            raise RuntimeError("audit down")
        return real(self, artifact_id, kind, target_id)

    monkeypatch.setattr(type(repo), "record_ended", _record)
    for _ in range(3):
        _tick()
    assert set(attempted) == set(ids)
    assert len(_audited(world, "b4")) == 1


def test_an_inbox_write_that_fails_is_recorded(world, sent, monkeypatch):
    from src.repositories import notifications_inbox_repo

    def _boom(self, **_k):
        raise RuntimeError("inbox down")

    monkeypatch.setattr(type(notifications_inbox_repo()), "add", _boom)
    _artifact(world, "a1")
    _end("a1", "everyone", minutes=60)
    assert _tick()["failed"] == 1
    assert _row(world, "a1", "everyone")["last_error"] == "failed: inbox"
    assert sent["email"] and sent["telegram"]


def test_a_reminder_whose_end_passed_after_the_claim_is_not_sent(world, sent, monkeypatch):
    from src.repositories import artifact_access_ends_repo

    _artifact(world, "a1")
    _end("a1", "everyone", minutes=60)
    repo = artifact_access_ends_repo()
    real = type(repo).claim_reminder

    def _claim(self, *args):
        claimed = real(self, *args)
        with world.begin() as conn:
            conn.execute(sa.text("UPDATE artifact_access_ends SET ends_at = clock_timestamp() - interval '1 second'"))
        return claimed

    monkeypatch.setattr(type(repo), "claim_reminder", _claim)
    assert _tick()["reminded"] == 0
    assert sent["email"] == [] and sent["telegram"] == [] and sent["inbox"] == []


def test_an_artifact_trashed_after_the_claim_gets_its_reminder_back_on_restore(world, sent, monkeypatch):
    from src.repositories import artifact_access_ends_repo

    _artifact(world, "a1")
    _end("a1", "everyone", minutes=60)
    repo = artifact_access_ends_repo()
    real = type(repo).claim_reminder

    def _claim(self, *args):
        claimed = real(self, *args)
        with world.begin() as conn:
            conn.execute(sa.text("UPDATE artifacts SET status = 'trashed' WHERE id = 'a1'"))
        return claimed

    monkeypatch.setattr(type(repo), "claim_reminder", _claim)
    assert _tick()["reminded"] == 0
    assert sent["email"] == []
    assert _row(world, "a1", "everyone")["reminded_at"] is None
    monkeypatch.setattr(type(repo), "claim_reminder", real)
    with world.begin() as conn:
        conn.execute(sa.text("UPDATE artifacts SET status = 'draft' WHERE id = 'a1'"))
    assert _tick()["reminded"] == 1
    assert len(sent["email"]) == 1
