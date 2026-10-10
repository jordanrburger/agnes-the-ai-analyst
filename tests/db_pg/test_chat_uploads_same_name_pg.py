"""Same-named uploads in different chats stay apart (#3229).

Drives ``POST /api/chat/uploads`` against the real Postgres repository, then
reads the files back through the same resolver every delivery path uses.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.db_pg._schema_replay import migrate_to_head

REPO_ROOT = Path(__file__).resolve().parents[2]
USER = {"id": "user_same_name", "email": "same-name@test.com", "is_admin": False}
CHATS = {"chat-A", "chat-B", "chat-C"}


class _ChatRepo:
    def get_session(self, chat_id):
        if chat_id not in CHATS:
            return None
        return SimpleNamespace(user_email=USER["email"], archived=False)


@pytest.fixture
def repo(pg_engine):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = str(pg_engine.url)
    migrate_to_head(cfg)

    from src.repositories.chat_uploads_pg import ChatUploadsPgRepository

    return ChatUploadsPgRepository(pg_engine)


@pytest.fixture
def client(tmp_path, monkeypatch, repo):
    import src.repositories as repos_module

    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(repos_module, "chat_uploads_repo", lambda: repo)

    from app.api.chat_uploads import require_chat_access
    from app.api.chat_uploads import router as chat_uploads_router

    app = FastAPI()
    app.include_router(chat_uploads_router)
    app.state.chat_repo = _ChatRepo()
    app.dependency_overrides[require_chat_access] = lambda: USER
    return TestClient(app)


def _upload(client, chat_id, content, name="data.csv", **extra):
    resp = client.post(
        "/api/chat/uploads",
        data={"kind": "data", "chat_id": chat_id, **extra},
        files={"file": (name, io.BytesIO(content), "text/csv")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _visible_bytes(chat_id, name="data.csv"):
    from app.chat.sandbox_uploads import visible_upload_paths

    path = visible_upload_paths(USER["email"], chat_id).get(name)
    return path.read_bytes() if path is not None else None


X = b"id,v\n1,x\n"
Y = b"id,v\n2,yy\n"
Z = b"id,v\n3,zzz\n"


def test_a_same_named_upload_in_another_chat_leaves_the_first_chat_alone(client):
    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)

    assert _visible_bytes("chat-A") == X
    assert _visible_bytes("chat-B") == Y


def test_both_chats_see_the_original_name_at_the_same_sandbox_path(client):
    a = _upload(client, "chat-A", X)
    b = _upload(client, "chat-B", Y)

    assert a["filename"] == b["filename"] == "data.csv"
    assert a["workspace_path"] == b["workspace_path"] == "uploads/data.csv"


def test_each_upload_lives_at_its_own_path_under_the_users_uploads(client, repo):
    from app.chat.workdir import user_uploads_dir

    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)

    rows = repo.list_for_user(USER["email"])
    assert len(rows) == 2
    uploads = user_uploads_dir(USER["email"]).resolve()
    paths = {(uploads / ".objects" / r["id"] / "data.csv") for r in rows}
    assert all(p.is_file() for p in paths)
    assert {p.read_bytes() for p in paths} == {X, Y}


def test_the_same_chat_replaces_its_own_file_in_place(client, repo):
    from app.chat.workdir import user_uploads_dir

    _upload(client, "chat-A", X)
    first = repo.list_for_user(USER["email"])[0]
    _upload(client, "chat-A", Z)

    assert _visible_bytes("chat-A") == Z
    rows = repo.list_for_user(USER["email"])
    assert len(rows) == 1
    assert rows[0]["id"] != first["id"]
    assert not (user_uploads_dir(USER["email"]) / ".objects" / first["id"]).exists()


def test_replacing_in_one_chat_never_touches_another_chats_file(client):
    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)
    _upload(client, "chat-A", Z)

    assert _visible_bytes("chat-A") == Z
    assert _visible_bytes("chat-B") == Y


def test_the_listing_offers_both_files_with_their_own_ids(client):
    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)

    items = client.get("/api/chat/uploads").json()
    assert [i["filename"] for i in items] == ["data.csv", "data.csv"]
    assert len({i["id"] for i in items}) == 2
    assert {i["owner_chat_id"] for i in items} == {"chat-A", "chat-B"}


def test_attaching_an_upload_into_a_chat_without_that_name_delivers_its_own_bytes(client, repo):
    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)
    a_row = next(r for r in repo.list_for_user(USER["email"]) if r["owner_chat_id"] == "chat-A")

    resp = client.post(f"/api/chat/uploads/{a_row['id']}/attach", json={"chat_id": "chat-C"})

    assert resp.status_code == 200, resp.text
    assert resp.json()["filename"] == "data.csv"
    assert _visible_bytes("chat-C") == X
    assert _visible_bytes("chat-B") == Y


def test_attaching_into_a_chat_that_already_has_that_name_is_refused(client, repo):
    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)
    a_row = next(r for r in repo.list_for_user(USER["email"]) if r["owner_chat_id"] == "chat-A")

    resp = client.post(f"/api/chat/uploads/{a_row['id']}/attach", json={"chat_id": "chat-B"})

    assert resp.status_code == 409
    assert "data.csv" in resp.json()["detail"]
    assert _visible_bytes("chat-B") == Y
    assert repo.get(a_row["id"])["visible_chat_ids"] == ["chat-A"]


def test_attaching_an_upload_a_chat_already_sees_is_still_idempotent(client, repo):
    _upload(client, "chat-A", X)
    a_row = repo.list_for_user(USER["email"])[0]

    resp = client.post(f"/api/chat/uploads/{a_row['id']}/attach", json={"chat_id": "chat-A"})

    assert resp.status_code == 200, resp.text


def test_a_newer_own_upload_wins_over_an_attached_file_of_the_same_name(client, repo):
    _upload(client, "chat-A", X)
    a_row = repo.list_for_user(USER["email"])[0]
    repo.attach(owner_email=USER["email"], upload_id=a_row["id"], chat_id="chat-B")

    _upload(client, "chat-B", Y)

    assert _visible_bytes("chat-B") == Y
    assert _visible_bytes("chat-A") == X


def test_register_as_table_reads_the_stored_file_and_names_the_original(client):
    from app.chat.workdir import user_uploads_dir
    from src.duckdb_conn import _open_duckdb

    body = _upload(client, "chat-A", X, register_as_table="true", table_name="chat_a_data")
    _upload(client, "chat-B", Y, register_as_table="true", table_name="chat_b_data")

    assert body["table_name"] == "chat_a_data"
    conn = _open_duckdb(str(user_uploads_dir(USER["email"]) / "extract.duckdb"), read_only=True)
    try:
        assert conn.execute("SELECT v FROM chat_a_data").fetchall() == [("x",)]
        assert conn.execute("SELECT v FROM chat_b_data").fetchall() == [("yy",)]
        description = conn.execute("SELECT description FROM _meta WHERE table_name = 'chat_a_data'").fetchone()[0]
    finally:
        conn.close()
    assert description == "Uploaded file: data.csv"


def test_the_docker_session_view_is_filtered_per_chat_with_each_chats_bytes(client, tmp_path):
    from app.chat.workdir import WorkdirManager

    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)

    for chat_id, expected in (("chat-A", X), ("chat-B", Y)):
        sdir = tmp_path / "sessions" / chat_id
        sdir.mkdir(parents=True)
        WorkdirManager._sync_visible_uploads(sdir, tmp_path, USER["email"], chat_id)
        assert (sdir / "uploads" / "data.csv").read_bytes() == expected


def test_the_engine_archive_and_turn_channels_ship_each_chats_own_bytes(client):
    from app.chat.sandbox_uploads import (
        archive_arcname,
        pending_turn_uploads,
        selected_archive_uploads,
        visible_upload_paths,
    )
    from app.chat.workdir import user_uploads_dir

    _upload(client, "chat-A", X)
    _upload(client, "chat-B", Y)
    uploads = user_uploads_dir(USER["email"])

    for chat_id, expected in (("chat-A", X), ("chat-B", Y)):
        visible = visible_upload_paths(USER["email"], chat_id)
        [entry] = selected_archive_uploads(uploads, visible_names=visible)
        assert archive_arcname(entry) == "uploads/data.csv"
        assert entry.path.read_bytes() == expected
        ship, _ = pending_turn_uploads(uploads, {}, visible_names=visible)
        assert [e.path.read_bytes() for e in ship] == [expected]


def test_a_failed_visibility_record_leaves_the_previous_file_and_no_orphan(client, repo, monkeypatch):
    from app.chat.workdir import user_uploads_dir

    _upload(client, "chat-A", X)
    original = repo.record_upload

    def _boom(**kwargs):
        raise RuntimeError("scoping table unavailable")

    monkeypatch.setattr(repo, "record_upload", _boom)
    body = _upload(client, "chat-A", Z)
    monkeypatch.setattr(repo, "record_upload", original)

    assert "not reach any chat sandbox" in body["delivery_warning"]
    assert _visible_bytes("chat-A") == X
    objects = user_uploads_dir(USER["email"]) / ".objects"
    assert len([p for p in objects.iterdir() if p.is_dir()]) == 1


def test_a_legacy_flat_upload_is_still_delivered_and_survives_a_new_chats_same_name(client, repo):
    from app.chat.workdir import user_uploads_dir

    uploads = user_uploads_dir(USER["email"])
    uploads.mkdir(parents=True)
    (uploads / "data.csv").write_bytes(X)
    repo.record_upload(owner_email=USER["email"], chat_id="chat-A", filename="data.csv")

    assert _visible_bytes("chat-A") == X

    _upload(client, "chat-B", Y)

    assert _visible_bytes("chat-A") == X
    assert _visible_bytes("chat-B") == Y
    assert (uploads / "data.csv").read_bytes() == X


def test_replacing_a_legacy_flat_upload_in_its_own_chat_removes_the_old_flat_file(client, repo):
    from app.chat.workdir import user_uploads_dir

    uploads = user_uploads_dir(USER["email"])
    uploads.mkdir(parents=True)
    (uploads / "data.csv").write_bytes(X)
    repo.record_upload(owner_email=USER["email"], chat_id="chat-A", filename="data.csv")

    _upload(client, "chat-A", Z)

    assert _visible_bytes("chat-A") == Z
    assert not (uploads / "data.csv").exists()


def test_a_symlinked_object_directory_is_never_delivered(client, repo, tmp_path):
    from app.chat.workdir import user_uploads_dir

    _upload(client, "chat-A", X)
    row = repo.list_for_user(USER["email"])[0]
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "data.csv").write_bytes(b"secret")
    object_dir = user_uploads_dir(USER["email"]) / ".objects" / row["id"]
    for child in object_dir.iterdir():
        child.unlink()
    object_dir.rmdir()
    os.symlink(outside, object_dir)

    assert _visible_bytes("chat-A") is None
