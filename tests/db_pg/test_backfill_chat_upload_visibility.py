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

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def engine(pg_engine):
    from alembic import command
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    command.upgrade(cfg, "head")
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


class TestBackfill:
    def test_reconstructs_visibility_from_message_history(self, engine):
        from scripts.backfill_chat_upload_visibility import backfill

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

    def test_handles_attached_image_lines_too(self, engine):
        from scripts.backfill_chat_upload_visibility import backfill

        _insert_session(engine, "chat-1", "a@x.com")
        _insert_message(engine, "chat-1", "[Attached image: uploads/shot.png — open it.]")

        backfill(engine)

        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        repo = ChatUploadsPgRepository(engine)
        assert repo.visible_filenames("a@x.com", "chat-1") == {"shot.png"}

    def test_dry_run_writes_nothing(self, engine):
        from scripts.backfill_chat_upload_visibility import backfill

        _insert_session(engine, "chat-1", "a@x.com")
        _insert_message(engine, "chat-1", "[Attached file: uploads/report.csv — read it.]")

        written = backfill(engine, dry_run=True)
        assert written == 1

        from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

        repo = ChatUploadsPgRepository(engine)
        assert repo.get_by_filename("a@x.com", "report.csv") is None

    def test_is_idempotent(self, engine):
        from scripts.backfill_chat_upload_visibility import backfill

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
