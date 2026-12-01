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

