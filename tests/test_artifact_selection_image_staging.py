from __future__ import annotations

import threading
from pathlib import Path

import pytest

from app.chat import artifact_selection_images as staging_mod
from app.chat.artifact_selection_images import SelectionImageStaging
from app.chat.workdir import UPLOADS_SYNC_MARKER, WorkdirManager, refresh_session_uploads, session_dir_for

EMAIL = "reader@example.com"
CHAT = "chat_0123abcd"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


class _Uploads:
    def __init__(self) -> None:
        self.rows: dict[str, set[str]] = {}
        self.fail_on: set[str] = set()
        self.gate: threading.Event | None = None
        self.entered = threading.Event()

    def record_upload(self, *, owner_email, chat_id, filename):
        self.entered.set()
        if self.gate is not None:
            self.gate.wait(5)
        if filename in self.fail_on or any(filename.endswith(s) for s in self.fail_on):
            raise RuntimeError("scoping table unavailable")
        self.rows[filename] = {chat_id}
        return {"id": filename, "filename": filename, "owner_email": owner_email, "visible_chat_ids": [chat_id]}

    def delete_by_filename(self, owner_email, filename):
        self.rows.pop(filename, None)

    def visible_filenames(self, owner_email, chat_id):
        return {name for name, chats in self.rows.items() if chat_id in chats}

    def get_by_filename(self, owner_email, filename):
        return {"id": filename, "filename": filename} if filename in self.rows else None

    def attach(self, *, owner_email, upload_id, chat_id):
        if upload_id not in self.rows:
            return None
        self.rows[upload_id].add(chat_id)
        return {"id": upload_id}


@pytest.fixture
def uploads(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    repo = _Uploads()
    monkeypatch.setattr("src.repositories.chat_uploads_repo", lambda: repo)
    return repo


def _workspace_uploads(tmp_path: Path) -> Path:
    return tmp_path / "data" / "users" / EMAIL / "workspace" / "uploads"


def _manager(tmp_path: Path) -> WorkdirManager:
    from app.chat.persistence import ChatRepository
    from tests._system_db import migrated_system_db

    bundled = tmp_path / "bundled"
    bundled.mkdir(exist_ok=True)
    (bundled / "CLAUDE.md").write_text("default")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=ChatRepository(migrated_system_db()),
        bundled_template_dir=bundled,
        server_url="https://agnes.example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha",
        get_template_status=lambda: None,
    )


@pytest.mark.parametrize("bad", ["", "../x", "a/b", ".hidden", "-x", "x" * 129, "chat 1", "..", "chat_1/../../y"])
def test_session_dir_for_refuses_an_id_that_is_not_one_path_segment(tmp_path, monkeypatch, bad):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    with pytest.raises(ValueError):
        session_dir_for(EMAIL, bad)


@pytest.mark.parametrize("good", [CHAT, "3f2b8c1e-9a4d-4c55-8e1f-0a1b2c3d4e5f"])
def test_session_dir_for_names_the_managers_session_dir(tmp_path, monkeypatch, good):
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    mgr = _manager(tmp_path)
    assert session_dir_for(EMAIL, good) == (mgr.user_sessions_root(EMAIL) / good).resolve()


def test_refresh_links_a_new_upload_into_a_prepared_session_dir(tmp_path, uploads):
    mgr = _manager(tmp_path)
    sdir = mgr.prepare_session_dir(EMAIL, CHAT)
    assert [p.name for p in (sdir / "uploads").iterdir()] == [UPLOADS_SYNC_MARKER]
    ws_uploads = _workspace_uploads(tmp_path)
    (ws_uploads / "late.png").write_bytes(PNG)
    uploads.rows["late.png"] = {CHAT}
    assert refresh_session_uploads(EMAIL, CHAT) is True
    assert (sdir / "uploads" / "late.png").stat().st_ino == (ws_uploads / "late.png").stat().st_ino


def test_refresh_without_a_session_dir_prepares_nothing(tmp_path, uploads):
    assert refresh_session_uploads(EMAIL, CHAT) is False
    assert not (tmp_path / "data" / "users" / EMAIL / "sessions").exists()


def test_stage_writes_scopes_and_names_each_image(tmp_path, uploads):
    staging = SelectionImageStaging(EMAIL, CHAT)
    paths = staging.stage([PNG, PNG + b"2"])
    assert len(paths) == 2 and None not in paths
    for path in paths:
        name = path.split("/", 1)[1]
        assert path.startswith("uploads/artifact-selection-") and path.endswith(".png")
        assert len(name) == len(staging_mod.PLACEHOLDER_NAME)
        assert (_workspace_uploads(tmp_path) / name).is_file()
        assert uploads.rows[name] == {CHAT}
    assert not list(_workspace_uploads(tmp_path).glob(".*.part"))
    assert staging.names == [p.split("/", 1)[1] for p in paths]


def test_the_engine_provider_ships_a_staged_image_on_the_next_turn(tmp_path, uploads):
    from app.chat.sandbox_uploads import pending_turn_uploads, visible_upload_names
    from app.chat.workdir import user_uploads_dir

    paths = SelectionImageStaging(EMAIL, CHAT).stage([PNG])
    ship, too_big = pending_turn_uploads(user_uploads_dir(EMAIL), {}, visible_names=visible_upload_names(EMAIL, CHAT))
    assert [e.name for e in ship] == [paths[0].split("/", 1)[1]] and too_big == []
    other = pending_turn_uploads(user_uploads_dir(EMAIL), {}, visible_names=visible_upload_names(EMAIL, "chat_other"))
    assert other == ([], [])


def test_a_running_docker_session_sees_a_staged_image_at_once(tmp_path, uploads):
    sdir = _manager(tmp_path).prepare_session_dir(EMAIL, CHAT)
    paths = SelectionImageStaging(EMAIL, CHAT).stage([PNG])
    name = paths[0].split("/", 1)[1]
    assert (sdir / "uploads" / name).read_bytes() == PNG


def test_an_exposure_failure_takes_every_copy_back_and_reports_the_images_failed(tmp_path, uploads, monkeypatch):
    sdir = _manager(tmp_path).prepare_session_dir(EMAIL, CHAT)
    real = staging_mod.refresh_session_uploads

    def _partial(email, chat_id):
        real(email, chat_id)
        raise OSError("link failed half way")

    monkeypatch.setattr(staging_mod, "refresh_session_uploads", _partial)
    staging = SelectionImageStaging(EMAIL, CHAT)
    assert staging.stage([PNG, PNG + b"2"]) == [None, None]
    assert uploads.rows == {}
    assert [p.name for p in _workspace_uploads(tmp_path).iterdir()] == []
    assert [p.name for p in (sdir / "uploads").iterdir()] == [UPLOADS_SYNC_MARKER]
    assert staging.names == []


def test_an_image_the_repository_cannot_scope_is_removed_and_counted(tmp_path, uploads):
    uploads.fail_on = {"-2.png"}
    paths = SelectionImageStaging(EMAIL, CHAT).stage([PNG, PNG + b"2"])
    assert paths[1] is None and paths[0]
    assert sorted(p.name for p in _workspace_uploads(tmp_path).iterdir()) == [paths[0].split("/", 1)[1]]


def test_an_unusable_uploads_directory_fails_every_image_without_raising(tmp_path, uploads):
    target = tmp_path / "data" / "users" / EMAIL / "workspace"
    target.mkdir(parents=True)
    (target / "uploads").write_text("a file where the directory should be")
    assert SelectionImageStaging(EMAIL, CHAT).stage([PNG]) == [None]
    assert uploads.rows == {}


def test_an_unresolvable_uploads_repository_fails_every_image_and_writes_nothing(tmp_path, uploads, monkeypatch):
    def _no_repo():
        raise RuntimeError("requires postgres")

    monkeypatch.setattr("src.repositories.chat_uploads_repo", _no_repo)
    assert SelectionImageStaging(EMAIL, CHAT).stage([PNG]) == [None]
    assert not _workspace_uploads(tmp_path).exists()


@pytest.mark.parametrize("bad", ["../../other@example.com/workspace", "", "a/b"])
def test_an_invalid_chat_id_stages_nothing(tmp_path, uploads, bad):
    assert SelectionImageStaging(EMAIL, bad).stage([PNG]) == [None]
    assert not _workspace_uploads(tmp_path).exists() and uploads.rows == {}


def test_close_discards_what_was_staged_unless_kept(tmp_path, uploads):
    sdir = _manager(tmp_path).prepare_session_dir(EMAIL, CHAT)
    dropped = SelectionImageStaging(EMAIL, CHAT)
    dropped.stage([PNG])
    dropped.close()
    assert uploads.rows == {}
    assert list(_workspace_uploads(tmp_path).iterdir()) == []
    assert [p.name for p in (sdir / "uploads").iterdir()] == [UPLOADS_SYNC_MARKER]
    dropped.close()

    kept = SelectionImageStaging(EMAIL, CHAT)
    paths = kept.stage([PNG])
    kept.keep()
    kept.close()
    name = paths[0].split("/", 1)[1]
    assert uploads.rows == {name: {CHAT}} and (sdir / "uploads" / name).is_file()


def test_a_closed_owner_stages_nothing(tmp_path, uploads):
    staging = SelectionImageStaging(EMAIL, CHAT)
    staging.close()
    assert staging.stage([PNG]) == [None]
    assert not _workspace_uploads(tmp_path).exists() and uploads.rows == {}


def test_a_close_racing_a_stage_in_flight_leaves_nothing_behind(tmp_path, uploads):
    uploads.gate = threading.Event()
    staging = SelectionImageStaging(EMAIL, CHAT)
    worker = threading.Thread(target=staging.stage, args=([PNG, PNG + b"2"],))
    worker.start()
    assert uploads.entered.wait(5)
    closer = threading.Thread(target=staging.close)
    closer.start()
    uploads.gate.set()
    worker.join(5)
    closer.join(5)
    assert not worker.is_alive() and not closer.is_alive()
    assert uploads.rows == {}
    assert list(_workspace_uploads(tmp_path).iterdir()) == []


def test_discard_never_leaves_the_workspace_for_a_forged_name(tmp_path, uploads):
    outside = tmp_path / "data" / "users" / EMAIL / "workspace" / "keep.txt"
    outside.parent.mkdir(parents=True)
    outside.write_text("keep")
    staging_mod.discard_staged(EMAIL, CHAT, ["../keep.txt", "/etc/passwd", ""])
    assert outside.read_text() == "keep"
