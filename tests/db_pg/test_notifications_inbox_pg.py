from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    with pg_engine.begin() as conn:
        for uid in ("u1", "u2"):
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:id, :email, :name)"),
                {"id": uid, "email": f"{uid}@test.com", "name": uid.upper()},
            )

    from src.repositories.notifications_inbox_pg import NotificationsInboxPgRepository

    return NotificationsInboxPgRepository(pg_engine)


def _add(repo, user_id="u1", key="k1", **kw):
    return repo.add(
        user_id=user_id, kind=kw.pop("kind", "artifact_mention"), title=kw.pop("title", "T"), event_key=key, **kw
    )


def _set_created(pg_engine, notification_id, when):
    with pg_engine.begin() as conn:
        conn.execute(
            sa.text("UPDATE notifications SET created_at = :t WHERE id = :id"), {"t": when, "id": notification_id}
        )


def test_add_stores_the_envelope_and_lists_it(repo):
    assert _add(repo, body="B", url="/artifacts/a1", target_type="artifact", target_id="a1") is True
    [row] = repo.list_for_user("u1")
    assert row["kind"] == "artifact_mention"
    assert row["title"] == "T" and row["body"] == "B" and row["url"] == "/artifacts/a1"
    assert row["target_type"] == "artifact" and row["target_id"] == "a1"
    assert row["read_at"] is None and row["created_at"] is not None


def test_add_for_an_unknown_user_stores_nothing(repo):
    assert _add(repo, user_id="telegram_username") is False
    assert repo.list_for_user("telegram_username") == []


def test_a_duplicate_event_key_keeps_the_first_row_and_its_read_state(repo):
    _add(repo, title="first")
    [row] = repo.list_for_user("u1")
    assert repo.mark_read("u1", row["id"]) is True
    assert _add(repo, title="second") is False
    [again] = repo.list_for_user("u1")
    assert again["id"] == row["id"] and again["title"] == "first"
    assert again["read_at"] is not None


def test_the_same_event_key_for_two_users_is_two_rows(repo):
    _add(repo, user_id="u1")
    _add(repo, user_id="u2")
    assert len(repo.list_for_user("u1")) == 1
    assert len(repo.list_for_user("u2")) == 1


def test_list_is_newest_first_and_paginates_by_cursor(repo, pg_engine):
    base = datetime(2026, 10, 1, tzinfo=UTC)
    for i in range(5):
        _add(repo, key=f"k{i}")
    ids = [r["id"] for r in repo.list_for_user("u1", limit=10)]
    for offset, nid in enumerate(sorted(ids)):
        _set_created(pg_engine, nid, base + timedelta(minutes=offset // 2))
    full = repo.list_for_user("u1", limit=10)
    assert [(r["created_at"], r["id"]) for r in full] == sorted(
        [(r["created_at"], r["id"]) for r in full], reverse=True
    )
    first = repo.list_for_user("u1", limit=2)
    last = first[-1]
    second = repo.list_for_user("u1", limit=2, before=(last["created_at"], last["id"]))
    third_last = second[-1]
    third = repo.list_for_user("u1", limit=2, before=(third_last["created_at"], third_last["id"]))
    assert [r["id"] for r in first + second + third] == [r["id"] for r in full]


def test_unread_only_and_count(repo):
    _add(repo, key="a")
    _add(repo, key="b")
    _add(repo, user_id="u2", key="c")
    rows = repo.list_for_user("u1")
    repo.mark_read("u1", rows[0]["id"])
    assert repo.unread_count("u1") == 1
    assert [r["id"] for r in repo.list_for_user("u1", unread_only=True)] == [rows[1]["id"]]
    assert repo.unread_count("u2") == 1


def test_mark_read_is_idempotent_and_keeps_the_first_read_time(repo):
    _add(repo)
    [row] = repo.list_for_user("u1")
    assert repo.mark_read("u1", row["id"]) is True
    first = repo.list_for_user("u1")[0]["read_at"]
    assert repo.mark_read("u1", row["id"]) is True
    assert repo.list_for_user("u1")[0]["read_at"] == first


def test_mark_read_never_touches_another_users_row(repo):
    _add(repo, user_id="u2")
    [row] = repo.list_for_user("u2")
    assert repo.mark_read("u1", row["id"]) is False
    assert repo.list_for_user("u2")[0]["read_at"] is None
    assert repo.mark_read("u1", "missing") is False


def test_mark_all_read_only_marks_items_created_at_or_before_the_cutoff(repo, pg_engine):
    cutoff = datetime.now(UTC)
    _add(repo, key="old")
    _add(repo, key="new")
    _add(repo, user_id="u2", key="other")
    old_id, new_id = sorted(r["id"] for r in repo.list_for_user("u1"))
    _set_created(pg_engine, old_id, cutoff - timedelta(seconds=5))
    _set_created(pg_engine, new_id, cutoff + timedelta(seconds=5))
    assert repo.mark_all_read("u1", cutoff=cutoff) == 1
    state = {r["id"]: r["read_at"] for r in repo.list_for_user("u1")}
    assert state[old_id] is not None and state[new_id] is None
    assert repo.unread_count("u2") == 1


def test_prune_deletes_rows_older_than_the_window(repo, pg_engine):
    _add(repo, key="old")
    _add(repo, key="fresh")
    old_id = next(r["id"] for r in repo.list_for_user("u1"))
    _set_created(pg_engine, old_id, datetime.now(UTC) - timedelta(days=91))
    assert repo.prune_older_than(90) == 1
    assert old_id not in [r["id"] for r in repo.list_for_user("u1")]
    assert len(repo.list_for_user("u1")) == 1


def test_deleting_the_user_removes_their_notifications(repo, pg_engine):
    _add(repo)
    with pg_engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM users WHERE id = 'u1'"))
        assert conn.execute(sa.text("SELECT count(*) FROM notifications")).scalar() == 0
