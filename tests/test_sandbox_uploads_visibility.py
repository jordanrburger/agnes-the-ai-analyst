"""Per-chat upload visibility scoping (TEAG-212).

The bug: every user has ONE flat ``uploads/`` directory
(``app/chat/workdir.py::user_uploads_dir``), and delivery used to pull from
the WHOLE directory into every chat's sandbox — a file uploaded in one
conversation leaked into another, including a running one. These tests pin
the scoping gate in ``app/chat/sandbox_uploads.py``: ``list_uploads`` and
everything built on it (``selected_archive_uploads``, ``pending_turn_
uploads``) only ever return files named in ``visible_names``, and
``visible_upload_names`` fails CLOSED (never wide open) when it cannot
resolve the visibility table.
"""

from __future__ import annotations

import pytest

from app.chat.sandbox_uploads import (
    list_uploads,
    pending_turn_uploads,
    selected_archive_uploads,
    visible_upload_names,
)


@pytest.fixture
def uploads(tmp_path):
    d = tmp_path / "uploads"
    d.mkdir()
    (d / "chat_a_file.csv").write_bytes(b"a,b\n1,2\n")
    (d / "chat_b_file.csv").write_bytes(b"x,y\n3,4\n")
    return d


class TestListUploadsScoping:
    def test_only_visible_names_are_returned(self, uploads):
        entries = list_uploads(uploads, visible_names=frozenset({"chat_a_file.csv"}))
        assert [e.name for e in entries] == ["chat_a_file.csv"]

    def test_a_chat_with_no_visible_uploads_sees_nothing(self, uploads):
        assert list_uploads(uploads, visible_names=frozenset()) == []

    def test_none_visible_names_fails_closed_not_open(self, uploads):
        """``None`` used to mean "no filter" (pre-TEAG-212); it must now mean
        "no scoping known", which degrades to nothing delivered — never to
        the old wide-open directory scan."""
        assert list_uploads(uploads, visible_names=None) == []


class TestArchiveAndTurnScoping:
    def test_selected_archive_uploads_is_scoped(self, uploads):
        entries = selected_archive_uploads(uploads, visible_names=frozenset({"chat_b_file.csv"}))
        assert [e.name for e in entries] == ["chat_b_file.csv"]

    def test_pending_turn_uploads_is_scoped(self, uploads):
        ship, too_big = pending_turn_uploads(uploads, {}, visible_names=frozenset({"chat_a_file.csv"}))
        assert [e.name for e in ship] == ["chat_a_file.csv"]
        assert too_big == []


class TestVisibleUploadNamesFailsClosed:
    def test_missing_email_or_chat_id_is_empty(self):
        assert visible_upload_names("", "chat-1") == frozenset()
        assert visible_upload_names("a@x.com", "") == frozenset()

    def test_a_repository_error_degrades_to_empty_not_a_crash(self, monkeypatch):
        """RequiresPostgresBackend on a DuckDB-backed instance, or anything
        else that can go wrong resolving the visibility table, must never
        turn into a 500 — and must never fall back to "show everything",
        which would silently resurrect the leak this function exists to
        close."""

        def _boom():
            raise RuntimeError("backend unavailable")

        monkeypatch.setattr("src.repositories.chat_uploads_repo", _boom)
        assert visible_upload_names("a@x.com", "chat-1") == frozenset()
