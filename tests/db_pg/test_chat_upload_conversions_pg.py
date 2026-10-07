from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.chat_upload_conversions_pg import ChatUploadConversionsPgRepository

    return ChatUploadConversionsPgRepository(pg_engine)


def test_start_records_a_pending_row_and_is_idempotent(repo):
    first = repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    again = repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-2")

    assert first["status"] == "pending"
    assert again["chat_id"] == "chat-1"


def test_finish_stores_the_outcome(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")

    repo.finish("cup_a", "ready", derived_name="f.docx.pdf")

    row = repo.get("cup_a")
    assert row["status"] == "ready" and row["derived_name"] == "f.docx.pdf"
    assert row["updated_at"] >= row["created_at"]


def test_finish_rejects_an_unknown_status(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")

    with pytest.raises(ValueError):
        repo.finish("cup_a", "done")


def test_reset_returns_a_row_to_pending(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.finish("cup_a", "failed", error_class="timeout")

    repo.reset("cup_a")

    row = repo.get("cup_a")
    assert row["status"] == "pending" and row["error_class"] is None


def test_statuses_are_scoped_to_the_owner(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_b", owner_email="b@x.com", chat_id="chat-1")

    assert repo.statuses("a@x.com", ["cup_a", "cup_b"]) == {"cup_a": "pending"}
    assert repo.statuses("a@x.com", []) == {}


def test_pending_count_only_counts_recent_pending_rows_of_one_owner(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_b", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_c", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_d", owner_email="b@x.com", chat_id="chat-1")
    repo.finish("cup_c", "ready", derived_name="c.pdf")
    now = datetime.now(UTC)

    assert repo.pending_count("a@x.com", since=now - timedelta(minutes=5)) == 2
    assert repo.pending_count("a@x.com", since=now + timedelta(minutes=5)) == 0


def test_delete_removes_the_row(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")

    repo.delete("cup_a")

    assert repo.get("cup_a") is None
