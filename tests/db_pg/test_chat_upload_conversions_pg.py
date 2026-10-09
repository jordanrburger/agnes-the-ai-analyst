from __future__ import annotations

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


def test_enter_pending_moves_only_the_expected_status_back_to_pending(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.finish("cup_a", "unavailable", error_class="soffice_missing")

    assert repo.enter_pending("cup_a", owner_email="a@x.com", expected_status="unavailable", max_pending=3) is True

    row = repo.get("cup_a")
    assert row["status"] == "pending" and row["error_class"] is None


def test_enter_pending_never_revives_a_row_in_another_status(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.finish("cup_a", "failed", error_class="timeout")

    assert repo.enter_pending("cup_a", owner_email="a@x.com", expected_status="unavailable", max_pending=3) is False

    assert repo.get("cup_a")["status"] == "failed"


def test_enter_pending_respects_the_per_user_cap(repo):
    for index in range(3):
        repo.start(upload_id=f"cup_p{index}", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_u", owner_email="a@x.com", chat_id="chat-1")
    repo.finish("cup_u", "unavailable", error_class="soffice_missing")

    assert repo.enter_pending("cup_u", owner_email="a@x.com", expected_status="unavailable", max_pending=3) is False

    assert repo.get("cup_u")["status"] == "unavailable"


def test_enter_pending_ignores_a_row_of_another_owner(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.finish("cup_a", "unavailable", error_class="soffice_missing")

    assert repo.enter_pending("cup_a", owner_email="b@x.com", expected_status="unavailable", max_pending=3) is False


def test_try_start_does_not_report_a_started_conversion_for_a_finished_row(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.finish("cup_a", "failed", error_class="timeout")

    assert repo.try_start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1", max_pending=3) is False


def test_try_start_reports_true_for_a_row_that_is_already_pending(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")

    assert repo.try_start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1", max_pending=3) is True


def test_statuses_are_scoped_to_the_owner(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_b", owner_email="b@x.com", chat_id="chat-1")

    assert repo.statuses("a@x.com", ["cup_a", "cup_b"]) == {"cup_a": "pending"}
    assert repo.statuses("a@x.com", []) == {}


def test_pending_rows_are_scoped_to_one_owner_and_to_pending_status(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_b", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_c", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_d", owner_email="b@x.com", chat_id="chat-1")
    repo.finish("cup_c", "ready", derived_name="c.pdf")

    assert {r["upload_id"] for r in repo.pending_rows("a@x.com")} == {"cup_a", "cup_b"}


def test_try_start_refuses_beyond_the_cap_however_old_the_pending_rows_are(repo):
    assert repo.try_start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1", max_pending=2)
    assert repo.try_start(upload_id="cup_b", owner_email="a@x.com", chat_id="chat-1", max_pending=2)

    assert not repo.try_start(upload_id="cup_c", owner_email="a@x.com", chat_id="chat-1", max_pending=2)
    assert repo.get("cup_c") is None
    assert repo.try_start(upload_id="cup_d", owner_email="b@x.com", chat_id="chat-1", max_pending=2)


def test_fail_if_pending_only_changes_a_pending_row(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.start(upload_id="cup_b", owner_email="a@x.com", chat_id="chat-1")
    repo.finish("cup_b", "ready", derived_name="b.pdf")

    assert repo.fail_if_pending("cup_a", "job_lost") is True
    assert repo.fail_if_pending("cup_b", "job_lost") is False
    assert repo.get("cup_a")["status"] == "failed"
    assert repo.get("cup_b")["status"] == "ready"
    assert repo.get("cup_b")["derived_name"] == "b.pdf"


def test_finish_only_applies_to_a_pending_row(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")
    repo.fail_if_pending("cup_a", "job_lost")

    assert repo.finish("cup_a", "ready", derived_name="a.pdf") is False
    assert repo.get("cup_a")["status"] == "failed"
    assert repo.get("cup_a")["derived_name"] is None


def test_delete_removes_the_row(repo):
    repo.start(upload_id="cup_a", owner_email="a@x.com", chat_id="chat-1")

    repo.delete("cup_a")

    assert repo.get("cup_a") is None
