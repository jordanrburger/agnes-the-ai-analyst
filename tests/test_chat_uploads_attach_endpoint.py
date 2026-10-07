"""Tests for the chat-upload cross-chat attach surface (TEAG-212):

  GET  /api/chat/uploads                 -- the caller's own uploads
  POST /api/chat/uploads/{id}/attach     -- widen an upload's visibility

RBAC is the point of this file: a user may only attach their OWN upload into
one of their OWN chats. Uses a fake in-process repo/session store rather than
a real Postgres engine, so these run as a plain unit-style suite covering
endpoint wiring and the RBAC boundary; the repository's own semantics are
covered on Postgres in ``tests/db_pg/test_chat_uploads_pg.py``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

TEST_USER = {"id": "user_1", "email": "alice@test.com", "is_admin": False}
OTHER_USER = {"id": "user_2", "email": "bob@test.com", "is_admin": False}


@dataclass
class _Row:
    id: str
    owner_email: str
    owner_chat_id: str
    filename: str
    visible_chat_ids: list
    created_at: str = "2026-01-01T00:00:00Z"
    storage: str = "flat"

    def __getitem__(self, key):
        return getattr(self, key)

    def get(self, key, default=None):
        return getattr(self, key, default)


class _FakeChatUploadsRepo:
    """In-memory stand-in for ChatUploadsPgRepository — same contract, no DB."""

    def __init__(self):
        self._rows: dict[str, _Row] = {}
        self._counter = 0

    def record_upload(self, *, owner_email, chat_id, filename, upload_id=None, storage="flat"):
        self._counter += 1
        row = _Row(upload_id or f"cup_{self._counter}", owner_email, chat_id, filename, [chat_id], storage=storage)
        self._rows[row.id] = row
        return row

    def visible_uploads(self, owner_email, chat_id):
        return [r for r in self._rows.values() if r.owner_email == owner_email and chat_id in r.visible_chat_ids]

    def get(self, upload_id):
        return self._rows.get(upload_id)

    def list_for_user(self, owner_email):
        return [r for r in self._rows.values() if r.owner_email == owner_email]

    def attach(self, *, owner_email, upload_id, chat_id):
        row = self._rows.get(upload_id)
        if row is None or row.owner_email != owner_email:
            return None
        if chat_id not in row.visible_chat_ids:
            row.visible_chat_ids.append(chat_id)
        return row


class _FakeChatRepo:
    """Stand-in for ``request.app.state.chat_repo`` -- just ``get_session``."""

    def __init__(self, sessions: dict[str, str]):
        # chat_id -> owner_email
        self._sessions = sessions

    def get_session(self, chat_id):
        owner = self._sessions.get(chat_id)
        if owner is None:
            return None
        return SimpleNamespace(user_email=owner, archived=False)


def _make_app(*, data_dir: Path, repo: _FakeChatUploadsRepo, sessions: dict[str, str], user=None):
    os.environ["DATA_DIR"] = str(data_dir)
    from app.api.chat_uploads import require_chat_access
    from app.api.chat_uploads import router as chat_uploads_router

    app = FastAPI()
    app.include_router(chat_uploads_router)
    app.state.chat_repo = _FakeChatRepo(sessions)
    app.dependency_overrides[require_chat_access] = lambda: user or TEST_USER

    import src.repositories as repos_module

    def _fake_factory():
        return repo

    app.state._patched_factory = _fake_factory  # keep a ref (unused, just avoids GC weirdness)
    return app, repos_module


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture
def repo() -> _FakeChatUploadsRepo:
    return _FakeChatUploadsRepo()


def _write_upload(data_dir: Path, owner_email: str, filename: str, content: bytes = b"x") -> None:
    """Attach (and list) now require the physical file to still exist
    (#2869, round 5) — write it under the same tree ``user_uploads_dir``
    resolves, using ``DATA_DIR`` (set by ``_make_app``)."""
    os.environ["DATA_DIR"] = str(data_dir)
    from app.chat.workdir import user_uploads_dir

    d = user_uploads_dir(owner_email)
    d.mkdir(parents=True, exist_ok=True)
    (d / filename).write_bytes(content)


def _client(app, monkeypatch, repos_module, repo) -> TestClient:
    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: repo)
    # The endpoints import `from src.repositories import chat_uploads_repo`
    # locally, which re-resolves the attribute from the module each call, so
    # patching the module attribute is enough.
    return TestClient(app)


class TestListUploads:
    def test_lists_only_the_callers_own_uploads(self, data_dir, repo, monkeypatch):
        repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="mine.csv")
        repo.record_upload(owner_email=OTHER_USER["email"], chat_id="chat-9", filename="not-mine.csv")
        _write_upload(data_dir, TEST_USER["email"], "mine.csv")
        _write_upload(data_dir, OTHER_USER["email"], "not-mine.csv")

        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.get("/api/chat/uploads")
        assert resp.status_code == 200, resp.text
        names = {row["filename"] for row in resp.json()}
        assert names == {"mine.csv"}

    def test_a_row_whose_file_is_gone_is_not_listed(self, data_dir, repo, monkeypatch):
        """The metadata row can outlive the physical file (workspace cleanup,
        a manual delete) — offering it as a picker candidate would let the
        reader select a chip attach can never actually deliver (#2869, round
        5)."""
        repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="gone.csv")
        # Deliberately no file written to disk.

        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.get("/api/chat/uploads")
        assert resp.status_code == 200, resp.text
        assert resp.json() == []


class TestListConversionStatus:
    def test_a_row_carries_its_conversion_status(self, data_dir, repo, monkeypatch):
        converted = repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="old.doc")
        repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="plain.csv")
        _write_upload(data_dir, TEST_USER["email"], "old.doc")
        _write_upload(data_dir, TEST_USER["email"], "plain.csv")
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={})
        client = _client(app, monkeypatch, repos_module, repo)
        asked = []

        def _statuses(owner_email, upload_ids):
            asked.append(owner_email)
            return {converted.id: "pending"}

        monkeypatch.setattr(
            repos_module,
            "chat_upload_conversions_repo",
            lambda: SimpleNamespace(statuses=_statuses, pending_rows=lambda owner_email: []),
        )

        rows = {row["filename"]: row for row in client.get("/api/chat/uploads").json()}

        assert rows["old.doc"]["conversion"] == "pending"
        assert rows["plain.csv"]["conversion"] is None
        assert set(asked) == {TEST_USER["email"]}

    def test_an_unavailable_conversion_table_does_not_break_the_list(self, data_dir, repo, monkeypatch):
        repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="old.doc")
        _write_upload(data_dir, TEST_USER["email"], "old.doc")
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={})
        client = _client(app, monkeypatch, repos_module, repo)

        def _raise():
            raise RuntimeError("down")

        monkeypatch.setattr(repos_module, "chat_upload_conversions_repo", _raise)

        resp = client.get("/api/chat/uploads")

        assert resp.status_code == 200
        assert resp.json()[0]["conversion"] is None


class TestAttach:
    def test_attach_widens_visibility(self, data_dir, repo, monkeypatch):
        row = repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="deck.pptx")
        _write_upload(data_dir, TEST_USER["email"], "deck.pptx")
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={"chat-2": TEST_USER["email"]})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.post(f"/api/chat/uploads/{row.id}/attach", json={"chat_id": "chat-2"})
        assert resp.status_code == 200, resp.text
        assert set(resp.json()["visible_chat_ids"]) == {"chat-1", "chat-2"}
        assert resp.json()["delivery_warning"] is None

    def test_attaching_an_oversized_file_into_a_live_engine_chat_warns(self, data_dir, repo, monkeypatch):
        """A reused file rides neither an engine turn nor a fresh-sandbox
        tarball build — both only ever run for a NEW upload — so one too big
        for the per-turn cap has no delivery channel into an already-running
        engine sandbox at all, the same gap a fresh oversized upload already
        warns about (#2869, round 6)."""
        from app.chat import routing
        from app.chat.config import ChatConfig
        from app.chat.sandbox_uploads import MAX_TURN_UPLOAD_BYTES
        from app.coordination.factory import reset_coordination_for_tests

        reset_coordination_for_tests()
        row = repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="big.csv")
        _write_upload(data_dir, TEST_USER["email"], "big.csv", content=b"x" * (MAX_TURN_UPLOAD_BYTES + 1))
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={"chat-2": TEST_USER["email"]})
        app.state.chat_config = ChatConfig(provider="kai-agent")
        assert routing.claim_session("chat-2", "gw-test", ttl_s=60) is True
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.post(f"/api/chat/uploads/{row.id}/attach", json={"chat_id": "chat-2"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["delivery_warning"], f"expected a delivery_warning, got: {resp.json()}"
        reset_coordination_for_tests()

    def test_cannot_attach_another_users_upload(self, data_dir, repo, monkeypatch):
        row = repo.record_upload(owner_email=OTHER_USER["email"], chat_id="chat-1", filename="secret.pdf")
        _write_upload(data_dir, OTHER_USER["email"], "secret.pdf")
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={"chat-2": TEST_USER["email"]})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.post(f"/api/chat/uploads/{row.id}/attach", json={"chat_id": "chat-2"})
        assert resp.status_code == 404

    def test_cannot_attach_into_a_chat_you_do_not_own(self, data_dir, repo, monkeypatch):
        row = repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="deck.pptx")
        _write_upload(data_dir, TEST_USER["email"], "deck.pptx")
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={"chat-2": OTHER_USER["email"]})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.post(f"/api/chat/uploads/{row.id}/attach", json={"chat_id": "chat-2"})
        assert resp.status_code == 404
        # Nothing widened.
        assert repo.get(row.id).visible_chat_ids == ["chat-1"]

    def test_attaching_an_unknown_upload_is_404(self, data_dir, repo, monkeypatch):
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={"chat-2": TEST_USER["email"]})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.post("/api/chat/uploads/cup_nope/attach", json={"chat_id": "chat-2"})
        assert resp.status_code == 404

    def test_attaching_into_a_nonexistent_chat_is_404(self, data_dir, repo, monkeypatch):
        row = repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="deck.pptx")
        _write_upload(data_dir, TEST_USER["email"], "deck.pptx")
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.post(f"/api/chat/uploads/{row.id}/attach", json={"chat_id": "chat-ghost"})
        assert resp.status_code == 404

    def test_attaching_an_upload_whose_file_is_gone_is_404(self, data_dir, repo, monkeypatch):
        """A missing file must refuse before widening visibility, not after —
        an attach that "succeeds" on a metadata row alone hands the picker a
        ready chip no sandbox can read (#2869, round 5)."""
        row = repo.record_upload(owner_email=TEST_USER["email"], chat_id="chat-1", filename="gone.csv")
        # Deliberately no file written to disk.
        app, repos_module = _make_app(data_dir=data_dir, repo=repo, sessions={"chat-2": TEST_USER["email"]})
        client = _client(app, monkeypatch, repos_module, repo)

        resp = client.post(f"/api/chat/uploads/{row.id}/attach", json={"chat_id": "chat-2"})
        assert resp.status_code == 404
        # Nothing widened.
        assert repo.get(row.id).visible_chat_ids == ["chat-1"]
