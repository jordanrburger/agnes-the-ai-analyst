"""``scripts/backfill_chat_upload_visibility.py`` (TEAG-212), on Postgres.

Reconstructs legacy chat-upload visibility from ``chat_messages.content`` --
the composer's own "[Attached file: uploads/<name> ...]" line, permanently
retained in message history. Postgres-only table (chat_uploads), so this runs
against the real schema via Alembic rather than a fake.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def engine(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)
    return pg_engine


def _insert_session(engine, session_id: str, user_email: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                INSERT INTO chat_sessions (id, user_email, surface, started_at, message_count, archived)
                VALUES (:id, :email, 'web', current_timestamp, 0, false)
                """
            ),
            {"id": session_id, "email": user_email},
        )


def _insert_message(engine, session_id: str, content: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                """
                INSERT INTO chat_messages (id, session_id, role, content, created_at)
                VALUES (:id, :session_id, 'user', :content, current_timestamp)
                """
            ),
            {"id": f"msg_{uuid.uuid4().hex[:12]}", "session_id": session_id, "content": content},
        )


def _write_upload(monkeypatch, tmp_path: Path, user_email: str, filename: str, content: bytes = b"x") -> None:
    """A physical file backing a message reference — backfill now drops any
    reference to a file that is no longer on disk (#2869),
    so a test asserting a reconstructed row must have one."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    from app.chat.workdir import user_uploads_dir

    uploads_dir = user_uploads_dir(user_email)
    uploads_dir.mkdir(parents=True, exist_ok=True)
    (uploads_dir / filename).write_bytes(content)


class TestBackfill:
    def test_reconstructs_visibility_from_message_history(self, engine, tmp_path, monkeypatch):
        from scripts.backfill_chat_upload_visibility import backfill

        _write_upload(monkeypatch, tmp_path, "a@x.com", "report.csv")
        _insert_session(engine, "chat-1", "a@x.com")
        _insert_session(engine, "chat-2", "a@x.com")
        _insert_message(engine, "chat-1", "please read this\n\n[Attached file: uploads/report.csv — read it.]")
        _insert_message(engine, "chat-2", "[Attached file: uploads/report.csv — read it.]")

        written = backfill(engine)
        assert written == 1

        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        repo = ChatUploadsPgRepository(engine)
        assert repo.visible_filenames("a@x.com", "chat-1") == {"report.csv"}
        assert repo.visible_filenames("a@x.com", "chat-2") == {"report.csv"}
        # Never leaked to a chat that never referenced it.
        assert repo.visible_filenames("a@x.com", "chat-3") == set()

    def test_handles_attached_image_lines_too(self, engine, tmp_path, monkeypatch):
        from scripts.backfill_chat_upload_visibility import backfill

        _write_upload(monkeypatch, tmp_path, "a@x.com", "shot.png")
        _insert_session(engine, "chat-1", "a@x.com")
        _insert_message(engine, "chat-1", "[Attached image: uploads/shot.png — open it.]")

        backfill(engine)

        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        repo = ChatUploadsPgRepository(engine)
        assert repo.visible_filenames("a@x.com", "chat-1") == {"shot.png"}

    def test_dry_run_writes_nothing(self, engine, tmp_path, monkeypatch):
        from scripts.backfill_chat_upload_visibility import backfill

        _write_upload(monkeypatch, tmp_path, "a@x.com", "report.csv")
        _insert_session(engine, "chat-1", "a@x.com")
        _insert_message(engine, "chat-1", "[Attached file: uploads/report.csv — read it.]")

        written = backfill(engine, dry_run=True)
        assert written == 1

        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        repo = ChatUploadsPgRepository(engine)
        assert repo.get_by_filename("a@x.com", "report.csv") is None

    def test_is_idempotent(self, engine, tmp_path, monkeypatch):
        from scripts.backfill_chat_upload_visibility import backfill

        _write_upload(monkeypatch, tmp_path, "a@x.com", "report.csv")
        _insert_session(engine, "chat-1", "a@x.com")
        _insert_message(engine, "chat-1", "[Attached file: uploads/report.csv — read it.]")

        first = backfill(engine)
        second = backfill(engine)
        assert first == 1
        assert second == 0  # already correct, nothing new to write

    def test_never_touches_another_users_upload_of_the_same_name(self, engine):
        from scripts.backfill_chat_upload_visibility import backfill

        _insert_session(engine, "chat-1", "a@x.com")
        _insert_session(engine, "chat-2", "b@x.com")
        _insert_message(engine, "chat-1", "[Attached file: uploads/report.csv — read it.]")
        _insert_message(engine, "chat-2", "[Attached file: uploads/report.csv — read it.]")

        backfill(engine)

        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        repo = ChatUploadsPgRepository(engine)
        assert repo.visible_filenames("a@x.com", "chat-2") == set()
        assert repo.visible_filenames("b@x.com", "chat-1") == set()

    def test_never_overwrites_a_live_row_even_if_history_disagrees(self, engine):
        """A filename reused across a re-upload: the LIVE row `record_upload`
        wrote for the file that occupies that name now must never be
        replaced by a reconstruction from history, which only ever describes
        the past (#2869 — the original ON CONFLICT DO
        UPDATE handed the new file's chats to whatever old chats the reused
        filename's history happened to mention)."""
        from scripts.backfill_chat_upload_visibility import backfill
        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        _insert_session(engine, "chat-old", "a@x.com")
        _insert_message(engine, "chat-old", "[Attached file: uploads/report.csv — read it.]")

        repo = ChatUploadsPgRepository(engine)
        repo.record_upload(owner_email="a@x.com", chat_id="chat-new", filename="report.csv")

        written = backfill(engine)
        assert written == 0  # a row already exists — refused, not overwritten

        assert repo.visible_filenames("a@x.com", "chat-new") == {"report.csv"}
        assert repo.visible_filenames("a@x.com", "chat-old") == set()

    def test_an_upload_never_sent_in_any_message_still_gets_a_row(self, engine, tmp_path, monkeypatch):
        """A file uploaded through a dialog but never sent has no message
        reference at all, so the history scan alone never finds it — it must
        still get a row (empty visibility), or the picker can never list or
        attach it again (#2869)."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from scripts.backfill_chat_upload_visibility import backfill
        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        with engine.begin() as conn:
            conn.execute(
                sa.text("INSERT INTO users (id, email, name) VALUES (:id, :email, :name)"),
                {"id": str(uuid.uuid4()), "email": "a@x.com", "name": "A"},
            )

        from app.chat.workdir import user_uploads_dir

        uploads_dir = user_uploads_dir("a@x.com")
        uploads_dir.mkdir(parents=True, exist_ok=True)
        (uploads_dir / "draft.csv").write_text("a,b\n1,2\n")

        written = backfill(engine)
        assert written == 1

        repo = ChatUploadsPgRepository(engine)
        row = repo.get_by_filename("a@x.com", "draft.csv")
        assert row is not None
        assert row["visible_chat_ids"] == []

    def test_a_reference_to_a_deleted_file_is_not_backfilled(self, engine, tmp_path, monkeypatch):
        """A message can outlive the file it names — workspace cleanup, a
        manual delete. Backfilling a row for it offers the picker a file
        neither delivery channel can send (#2869)."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from scripts.backfill_chat_upload_visibility import backfill
        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        _insert_session(engine, "chat-1", "a@x.com")
        _insert_message(engine, "chat-1", "[Attached file: uploads/old.csv — read it.]")
        # Deliberately no file written to disk — "old.csv" was removed.

        written = backfill(engine)
        assert written == 0

        repo = ChatUploadsPgRepository(engine)
        assert repo.get_by_filename("a@x.com", "old.csv") is None

    def test_an_unsent_upload_still_gets_a_row_even_when_another_user_sent_the_same_name(
        self, engine, tmp_path, monkeypatch
    ):
        """The "already referenced" check must be scoped per-owner: user B
        sending "f.csv" must not make user A's own, never-sent "f.csv" look
        referenced and get skipped (#2869, round 4)."""
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from scripts.backfill_chat_upload_visibility import backfill
        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        with engine.begin() as conn:
            for email in ("a@x.com", "b@x.com"):
                conn.execute(
                    sa.text("INSERT INTO users (id, email, name) VALUES (:id, :email, :name)"),
                    {"id": str(uuid.uuid4()), "email": email, "name": email},
                )

        _insert_session(engine, "chat-b", "b@x.com")
        _insert_message(engine, "chat-b", "[Attached file: uploads/f.csv — see attached.]")

        _write_upload(monkeypatch, tmp_path, "b@x.com", "f.csv")
        _write_upload(monkeypatch, tmp_path, "a@x.com", "f.csv")

        written = backfill(engine)
        assert written == 2

        repo = ChatUploadsPgRepository(engine)
        b_row = repo.get_by_filename("b@x.com", "f.csv")
        a_row = repo.get_by_filename("a@x.com", "f.csv")
        assert b_row is not None and b_row["visible_chat_ids"] == ["chat-b"]
        assert a_row is not None and a_row["visible_chat_ids"] == []
