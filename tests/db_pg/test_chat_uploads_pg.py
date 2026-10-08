"""Per-chat upload visibility — repository, on Postgres (TEAG-212).

PG-only table (A3 PG-first ratchet — ``CLAUDE.md`` -> "Dual-backend
discipline"), so this follows the PG-only shape (``test_semantic_health_
mutes_pg.py``) rather than the cross-engine contract shape.
"""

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

    from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

    return ChatUploadsPgRepository(pg_engine)


class TestScoping:
    def test_upload_is_visible_only_in_its_owning_chat(self, repo):
        repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="secret.pdf")

        assert repo.visible_filenames("a@x.com", "chat-1") == {"secret.pdf"}
        assert repo.visible_filenames("a@x.com", "chat-2") == set()

    def test_another_users_upload_never_leaks(self, repo):
        repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        repo.record_upload(owner_email="b@x.com", chat_id="chat-1", filename="f.csv")

        # Same chat id, different owners — each user's own filter only ever
        # sees their own row.
        assert repo.visible_filenames("a@x.com", "chat-1") == {"f.csv"}
        assert repo.visible_filenames("b@x.com", "chat-1") == {"f.csv"}

    def test_reupload_into_the_same_chat_resets_visibility_to_that_chat(self, repo):
        row = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        repo.attach(owner_email="a@x.com", upload_id=row["id"], chat_id="chat-2")
        assert repo.visible_filenames("a@x.com", "chat-2") == {"f.csv"}

        repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        assert repo.visible_filenames("a@x.com", "chat-2") == set()
        assert repo.visible_filenames("a@x.com", "chat-1") == {"f.csv"}
        assert len(repo.list_for_user("a@x.com")) == 1

    def test_reupload_rotates_the_id_so_a_stale_picker_cannot_attach_the_new_file(self, repo):
        first = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        second = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")

        assert second["id"] != first["id"]
        assert repo.attach(owner_email="a@x.com", upload_id=first["id"], chat_id="chat-9") is None
        assert repo.get(second["id"]) is not None

    def test_reupload_reports_the_row_it_superseded(self, repo):
        first = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv", storage="by_id")
        assert first["superseded"] is None

        second = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv", storage="by_id")
        assert second["superseded"]["id"] == first["id"]
        assert second["superseded"]["storage"] == "by_id"
        assert second["superseded"]["filename"] == "f.csv"


class TestSameNameAcrossChats:
    def test_the_same_name_in_another_chat_is_a_separate_upload(self, repo):
        first = repo.record_upload(owner_email="a@x.com", chat_id="chat-A", filename="data.csv")
        second = repo.record_upload(owner_email="a@x.com", chat_id="chat-B", filename="data.csv")

        assert first["id"] != second["id"]
        assert second["superseded"] is None
        assert len(repo.list_for_user("a@x.com")) == 2

    def test_the_first_chat_keeps_its_row_and_visibility(self, repo):
        first = repo.record_upload(owner_email="a@x.com", chat_id="chat-A", filename="data.csv")
        repo.attach(owner_email="a@x.com", upload_id=first["id"], chat_id="chat-C")
        before = repo.get(first["id"])

        repo.record_upload(owner_email="a@x.com", chat_id="chat-B", filename="data.csv")

        after = repo.get(first["id"])
        assert after == before
        assert set(after["visible_chat_ids"]) == {"chat-A", "chat-C"}
        assert [r["id"] for r in repo.visible_uploads("a@x.com", "chat-A")] == [first["id"]]
        assert [r["id"] for r in repo.visible_uploads("a@x.com", "chat-B")] != [first["id"]]

    def test_each_chat_sees_only_its_own_file_of_that_name(self, repo):
        a = repo.record_upload(owner_email="a@x.com", chat_id="chat-A", filename="data.csv")
        b = repo.record_upload(owner_email="a@x.com", chat_id="chat-B", filename="data.csv")

        assert [r["id"] for r in repo.visible_uploads("a@x.com", "chat-A")] == [a["id"]]
        assert [r["id"] for r in repo.visible_uploads("a@x.com", "chat-B")] == [b["id"]]

    def test_the_same_name_for_another_user_is_untouched(self, repo):
        mine = repo.record_upload(owner_email="a@x.com", chat_id="chat-A", filename="data.csv")
        repo.record_upload(owner_email="b@x.com", chat_id="chat-A", filename="data.csv")

        assert repo.get(mine["id"])["owner_email"] == "a@x.com"
        assert len(repo.list_for_user("a@x.com")) == 1


class TestStorage:
    def test_storage_defaults_to_the_legacy_flat_layout(self, repo):
        row = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        assert row["storage"] == "flat"

    def test_a_caller_chosen_id_and_layout_are_kept(self, repo):
        row = repo.record_upload(
            owner_email="a@x.com",
            chat_id="chat-1",
            filename="f.csv",
            upload_id="cup_0123456789abcdef",
            storage="by_id",
        )
        assert row["id"] == "cup_0123456789abcdef"
        assert repo.get("cup_0123456789abcdef")["storage"] == "by_id"

    def test_visible_uploads_lists_the_newest_first(self, repo):
        old = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        other = repo.record_upload(owner_email="a@x.com", chat_id="chat-2", filename="f.csv")
        repo.attach(owner_email="a@x.com", upload_id=old["id"], chat_id="chat-2")

        assert [r["id"] for r in repo.visible_uploads("a@x.com", "chat-2")] == [other["id"], old["id"]]

    def test_delete_removes_only_that_upload_and_only_for_its_owner(self, repo):
        a = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        b = repo.record_upload(owner_email="a@x.com", chat_id="chat-2", filename="f.csv")

        repo.delete(owner_email="b@x.com", upload_id=a["id"])
        assert repo.get(a["id"]) is not None

        repo.delete(owner_email="a@x.com", upload_id=a["id"])
        assert repo.get(a["id"]) is None
        assert repo.get(b["id"]) is not None


class TestAttach:
    def test_attach_adds_visibility_without_a_new_row(self, repo):
        row = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        updated = repo.attach(owner_email="a@x.com", upload_id=row["id"], chat_id="chat-2")

        assert updated is not None
        assert set(updated["visible_chat_ids"]) == {"chat-1", "chat-2"}
        assert repo.visible_filenames("a@x.com", "chat-1") == {"f.csv"}
        assert repo.visible_filenames("a@x.com", "chat-2") == {"f.csv"}
        # Still exactly one row for this filename — no physical/file-row copy.
        assert len(repo.list_for_user("a@x.com")) == 1

    def test_attach_is_idempotent(self, repo):
        row = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        repo.attach(owner_email="a@x.com", upload_id=row["id"], chat_id="chat-2")
        again = repo.attach(owner_email="a@x.com", upload_id=row["id"], chat_id="chat-2")
        assert set(again["visible_chat_ids"]) == {"chat-1", "chat-2"}

    def test_attach_refuses_another_users_upload(self, repo):
        row = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        result = repo.attach(owner_email="b@x.com", upload_id=row["id"], chat_id="chat-9")
        assert result is None
        # Nothing widened.
        assert repo.visible_filenames("a@x.com", "chat-9") == set()

    def test_attach_unknown_upload_id_returns_none(self, repo):
        assert repo.attach(owner_email="a@x.com", upload_id="cup_doesnotexist", chat_id="chat-1") is None

    def test_concurrent_attaches_to_different_chats_both_survive(self, repo):
        """Two attaches racing on the same upload used to both read the same
        starting array and each write a full replacement — the second
        writer's array silently dropped the first's addition, though both
        calls reported success (#2869). The fix is an
        atomic JSONB append, not a read-modify-write, so Postgres's own row
        lock serializes them instead of Python racing on a stale read."""
        import threading

        row = repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="f.csv")
        barrier = threading.Barrier(2)

        def _attach(chat_id: str) -> None:
            barrier.wait(timeout=5)
            repo.attach(owner_email="a@x.com", upload_id=row["id"], chat_id=chat_id)

        threads = [threading.Thread(target=_attach, args=(cid,)) for cid in ("chat-2", "chat-3")]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        final = repo.get(row["id"])
        assert set(final["visible_chat_ids"]) == {"chat-1", "chat-2", "chat-3"}


class TestListForUser:
    def test_lists_only_the_caller_own_uploads(self, repo):
        repo.record_upload(owner_email="a@x.com", chat_id="chat-1", filename="one.csv")
        repo.record_upload(owner_email="a@x.com", chat_id="chat-2", filename="two.csv")
        repo.record_upload(owner_email="b@x.com", chat_id="chat-1", filename="other.csv")

        names = {r["filename"] for r in repo.list_for_user("a@x.com")}
        assert names == {"one.csv", "two.csv"}


class TestBackfill:
    def test_backfill_records_reconstructed_visibility(self, repo):
        row = repo.backfill_visibility(owner_email="a@x.com", filename="legacy.csv", chat_ids=["chat-1", "chat-2"])
        assert set(row["visible_chat_ids"]) == {"chat-1", "chat-2"}
        assert repo.visible_filenames("a@x.com", "chat-1") == {"legacy.csv"}
        assert repo.visible_filenames("a@x.com", "chat-2") == {"legacy.csv"}

    def test_backfill_with_no_references_is_visible_nowhere_but_not_dropped(self, repo):
        row = repo.backfill_visibility(owner_email="a@x.com", filename="orphan.csv", chat_ids=[])
        assert row["visible_chat_ids"] == []
        assert repo.visible_filenames("a@x.com", "chat-1") == set()
        assert repo.get_by_filename("a@x.com", "orphan.csv") is not None


def test_two_first_uploads_of_one_name_serialize_so_the_displaced_one_is_reported(repo):
    import threading

    ids = ["cup_" + "1" * 16, "cup_" + "2" * 16]
    results: list[dict] = []
    lock = threading.Lock()

    def upload(upload_id: str) -> None:
        row = repo.record_upload(
            owner_email="race@x.com", chat_id="chat-R", filename="data.csv", upload_id=upload_id, storage="by_id"
        )
        with lock:
            results.append(row)

    threads = [threading.Thread(target=upload, args=(upload_id,)) for upload_id in ids]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    rows = repo.list_for_user("race@x.com")
    assert len(rows) == 1
    winner = rows[0]["id"]
    superseded = [r["superseded"]["id"] for r in results if r["superseded"]]
    assert superseded == [upload_id for upload_id in ids if upload_id != winner]
