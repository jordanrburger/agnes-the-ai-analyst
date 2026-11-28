from types import SimpleNamespace

import pytest

from app.chat.runtime_workspace import WorkspaceTransferError, restore_workspace, save_workspace


def _enter_engine(chat_id):
    from app.chat import runtime_handoff

    with runtime_handoff._locked_runtime_state(chat_id) as state:
        state.update(runtime="kai-agent", seed_pending=False)


def test_workspace_roundtrip_keeps_nested_files_and_previous_versions(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = SimpleNamespace(id="chat_ab12cd34ef56")
    workspace = tmp_path / "session"
    (workspace / "outputs").mkdir(parents=True)
    (workspace / "outputs/report.csv").write_bytes(b"old")
    files = {
        "outputs/report.csv": b"new",
        "work/source.py": b"print(42)",
        "outputs/a/same.csv": b"a",
        "outputs/b/same.csv": b"b",
    }
    save_workspace(session.id, files, revision="revision")
    restore_workspace(session.id, workspace, revision="revision")
    assert all((workspace / path).read_bytes() == data for path, data in files.items())
    assert any(path.read_bytes() == b"old" for path in (tmp_path / "chat_runtime" / session.id).rglob("report.csv"))


def test_missing_stale_or_corrupt_snapshot_never_changes_workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    sid = "chat_ab12cd34ef56"
    workspace = tmp_path / "session"
    workspace.mkdir()
    (workspace / "report.csv").write_bytes(b"original")
    with pytest.raises(WorkspaceTransferError):
        restore_workspace(sid, workspace, revision="revision")
    save_workspace(sid, {"report.csv": b"new"}, revision="revision")
    with pytest.raises(WorkspaceTransferError):
        restore_workspace(sid, workspace, revision="changed")
    assert (workspace / "report.csv").read_bytes() == b"original"


def test_workspace_transfer_refuses_symlinks_and_escaping_paths(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    sid = "chat_ab12cd34ef56"
    with pytest.raises(WorkspaceTransferError):
        save_workspace(sid, {"../escape": b"bad"}, revision="r")
    save_workspace(sid, {"outputs/report.csv": b"new"}, revision="r")
    workspace = tmp_path / "session"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    (outside / "report.csv").write_bytes(b"untouched")
    (workspace / "outputs").symlink_to(outside, target_is_directory=True)
    with pytest.raises(WorkspaceTransferError):
        restore_workspace(sid, workspace, revision="r")
    assert (outside / "report.csv").read_bytes() == b"untouched"


def _session():
    return SimpleNamespace(id="chat_ab12cd34ef56", user_email="person@example.com")


def _archive(path, files):
    import io
    import tarfile

    with tarfile.open(path, "w") as target:
        for name, data in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            entry.mode = 0o750
            target.addfile(entry, io.BytesIO(data))
    return path


def test_complete_archive_preserves_hidden_files_and_removes_stale_host_entries(tmp_path, monkeypatch):
    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(transfer, "revision", lambda *args: "r")
    monkeypatch.setattr(transfer, "_capture_history", lambda *args: ("r", None, 0))
    workspace = tmp_path / "session"
    workspace.mkdir()
    (workspace / "deleted-in-kai.txt").write_text("old")
    managed = tmp_path / "managed"
    managed.mkdir()
    (workspace / "scripts").symlink_to(managed, target_is_directory=True)
    monkeypatch.setattr(transfer, "workspace_dir", lambda session: workspace)
    archive = _archive(
        tmp_path / "input.tar",
        {"./.hidden": b"state", "outputs/nested/report.csv": b"data", "scripts/template.py": b"regenerated"},
    )
    assert transfer.import_workspace_archive(_session(), None, archive) == 3
    assert (workspace / ".hidden").read_bytes() == b"state"
    assert (workspace / ".hidden").stat().st_mode & 0o777 == 0o750
    assert (workspace / "outputs/nested/report.csv").read_bytes() == b"data"
    assert not (workspace / "deleted-in-kai.txt").exists()
    assert (workspace / "scripts").is_symlink()
    assert not (managed / "template.py").exists()
    assert transfer.load_workspace(_session().id, revision="r")["scripts/template.py"] == b"regenerated"
    recovered_sources = list((tmp_path / "chat_runtime").rglob("source-*.tar"))
    assert len(recovered_sources) == 1
    recovered_bytes = recovered_sources[0].read_bytes()
    original_bytes = archive.read_bytes()
    assert recovered_bytes == original_bytes
    assert any(p.read_text() == "old" for p in (tmp_path / "chat_runtime").rglob("deleted-in-kai.txt"))


def test_checksum_corruption_is_detected_before_any_destination_write(tmp_path, monkeypatch):
    import json

    from app.chat.runtime_workspace import load_workspace

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    sid = _session().id
    save_workspace(sid, {"a.txt": b"original"}, revision="r")
    root = tmp_path / "chat_runtime" / sid
    manifest = json.loads((root / "workspace.json").read_text())
    (root / manifest["directory"] / "a.txt").write_bytes(b"corrupted")
    with pytest.raises(WorkspaceTransferError, match="checksum"):
        load_workspace(sid, revision="r")


@pytest.mark.parametrize("kind", ["escape", "symlink", "duplicate"])
def test_archive_invalid_member_never_publishes_partial_snapshot(tmp_path, monkeypatch, kind):
    import io
    import tarfile

    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(transfer, "revision", lambda *args: "r")
    monkeypatch.setattr(transfer, "_capture_history", lambda *args: ("r", None, 0))
    archive = tmp_path / "bad.tar"
    with tarfile.open(archive, "w") as target:
        first = tarfile.TarInfo("valid.txt")
        first.size = 2
        target.addfile(first, io.BytesIO(b"ok"))
        bad = tarfile.TarInfo("../escape" if kind == "escape" else "valid.txt" if kind == "duplicate" else "link")
        if kind == "symlink":
            bad.type = tarfile.SYMTYPE
            bad.linkname = "/tmp/outside"
        target.addfile(bad)
    with pytest.raises(WorkspaceTransferError):
        transfer.import_workspace_archive(_session(), None, archive)
    assert not transfer.prepared(_session().id)


def test_restore_failure_rolls_back_all_previous_entries(tmp_path, monkeypatch):
    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    workspace = tmp_path / "session"
    workspace.mkdir()
    (workspace / "old.txt").write_bytes(b"previous")
    transfer.save_workspace(_session().id, {"new.txt": b"replacement"}, revision="r")
    original = transfer.os.rename
    failed = False

    def rename(source, destination, **kwargs):
        nonlocal failed
        if source == "new.txt" and not failed:
            failed = True
            raise OSError("injected installation failure")
        return original(source, destination, **kwargs)

    monkeypatch.setattr(transfer.os, "rename", rename)
    with pytest.raises(WorkspaceTransferError):
        transfer.restore_workspace(_session().id, workspace, revision="r")
    assert (workspace / "old.txt").read_bytes() == b"previous"
    assert not (workspace / "new.txt").exists()


def _cli():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts/ops/prepare_chat_runtime.py"
    spec = importlib.util.spec_from_file_location("prepare_chat_runtime", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_preflight_cli_loads_instance_config_uses_facade_and_refuses_live_owner(tmp_path, monkeypatch, capsys):
    from app import secrets
    from app.chat import persistence, runtime_workspace
    from app.coordination import factory
    from src import repositories

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir()
    (state / "instance.yaml").write_text("chat:\n  provider: kai-agent\n")
    monkeypatch.delenv("AGNES_CHAT_PROVIDER", raising=False)
    monkeypatch.setattr(secrets, "_state_dir", lambda: state)
    monkeypatch.setattr(repositories, "use_pg", lambda: True)
    constructed = []
    imported = []

    class Repo:
        _sessions_pg = object()

        def __init__(self, conn):
            constructed.append(conn)

        def get_session(self, sid):
            assert sid == _session().id
            return _session()

    monkeypatch.setattr(persistence, "ChatRepository", Repo)
    monkeypatch.setattr(factory, "coordination", lambda: SimpleNamespace(lease_owner=lambda key: "live-gateway"))
    monkeypatch.setattr(runtime_workspace, "import_workspace_archive", lambda *args: imported.append(args) or 3)
    args = ["--chat-id", _session().id, "--archive", str(tmp_path / "archive.tar"), "--source-quiesced"]
    assert _cli().main(args) == 1
    assert constructed == [None]
    assert imported == []
    assert "live gateway owner" in capsys.readouterr().err
    monkeypatch.setattr(factory, "coordination", lambda: SimpleNamespace(lease_owner=lambda key: None))
    assert _cli().main(args) == 0
    assert len(imported) == 1
    assert '"prepared": true' in capsys.readouterr().out
    (state / "instance.yaml").write_text("chat:\n  provider: docker\n")
    assert _cli().main(args) == 1
    assert len(imported) == 1


def test_preflight_inventory_includes_archived_profiles_and_current_engine_alias(tmp_path, monkeypatch, capsys):
    import json

    from app import secrets
    from app.chat import persistence, runtime_handoff
    from src import repositories

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir()
    (state / "instance.yaml").write_text("chat:\n  provider: kai-agent\n")
    monkeypatch.delenv("AGNES_CHAT_PROVIDER", raising=False)
    monkeypatch.setattr(secrets, "_state_dir", lambda: state)
    monkeypatch.setattr(repositories, "use_pg", lambda: True)
    monkeypatch.setattr(
        repositories, "users_repo", lambda: SimpleNamespace(list_all=lambda: [{"email": "person@example.com"}])
    )
    runtime_handoff.note_native_runtime_entry(_session().id)
    _enter_engine(_session().id)
    initial = runtime_handoff.engine_chat_key(_session().id)
    runtime_handoff.note_native_runtime_entry(_session().id)
    _enter_engine(_session().id)
    current = runtime_handoff.engine_chat_key(_session().id)
    assert current != initial

    class Repo:
        _sessions_pg = object()

        def __init__(self, conn):
            assert conn is None

        def list_runtime_migration_sessions(self):
            return [SimpleNamespace(id=_session().id, sandbox_id="kai-engine:stale-source")]

    monkeypatch.setattr(persistence, "ChatRepository", Repo)
    assert _cli().main(["--inventory"]) == 0
    assert json.loads(capsys.readouterr().out) == [{"chat_id": _session().id, "engine_chat_id": current}]

    (state / "instance.yaml").write_text("chat:\n  provider: docker\n")
    assert _cli().main(["--background", "--inventory"]) == 0
    assert json.loads(capsys.readouterr().out) == [
        {"chat_id": _session().id, "engine_chat_id": current, "prepared": False}
    ]
    runtime_handoff.note_native_runtime_entry(_session().id)
    assert _cli().main(["--background", "--inventory"]) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_archive_restores_empty_directories_modes_and_root_git(tmp_path, monkeypatch):
    import io
    import json
    import tarfile

    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(transfer, "revision", lambda *args: "r")
    monkeypatch.setattr(transfer, "_capture_history", lambda *args: ("r", None, 0))
    workspace = tmp_path / "session"
    monkeypatch.setattr(transfer, "workspace_dir", lambda session: workspace)
    archive = tmp_path / "with-directories.tar"
    directory_modes = {"inputs": 0o750, "outputs/empty": 0o700, "readonly/empty": 0o500}
    files = {".git/HEAD": b"ref: refs/heads/main\n", "nested/.git/config": b"[core]\n"}
    with tarfile.open(archive, "w") as target:
        for name, mode in directory_modes.items():
            entry = tarfile.TarInfo(name)
            entry.type = tarfile.DIRTYPE
            entry.mode = mode
            target.addfile(entry)
        for name, data in files.items():
            entry = tarfile.TarInfo(name)
            entry.size = len(data)
            target.addfile(entry, io.BytesIO(data))
    assert transfer.import_workspace_archive(_session(), None, archive) == 2
    for name, mode in directory_modes.items():
        directory = workspace / name
        assert directory.is_dir()
        assert not list(directory.iterdir())
        assert directory.stat().st_mode & 0o777 == mode
    assert all((workspace / name).read_bytes() == data for name, data in files.items())
    root = tmp_path / "chat_runtime" / _session().id
    manifest = json.loads((root / "workspace.json").read_text())
    snapshot_inputs = root / manifest["directory"] / "inputs"
    snapshot_inputs.rmdir()
    snapshot_inputs.symlink_to(workspace / "inputs", target_is_directory=True)
    with pytest.raises(WorkspaceTransferError, match="snapshot directory"):
        transfer.restore_workspace(_session().id, workspace, revision="r")
    assert (workspace / ".git/HEAD").read_bytes() == files[".git/HEAD"]


def test_older_workspace_manifest_without_directory_metadata_still_restores(tmp_path, monkeypatch):
    import json

    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    transfer.save_workspace(_session().id, {"outputs/old.csv": b"old"}, revision="r")
    manifest_path = tmp_path / "chat_runtime" / _session().id / "workspace.json"
    manifest = json.loads(manifest_path.read_text())
    del manifest["directories"]
    del manifest["modes"]
    manifest_path.write_text(json.dumps(manifest))
    workspace = tmp_path / "session"
    transfer.restore_workspace(_session().id, workspace, revision="r")
    assert (workspace / "outputs/old.csv").read_bytes() == b"old"
    assert (workspace / "outputs/old.csv").stat().st_mode & 0o777 == 0o644


def test_preparation_cannot_be_reused_after_a_round_trip_with_unchanged_history(tmp_path, monkeypatch):
    from app.chat import runtime_handoff
    from app.chat.runtime_workspace import WorkspaceTransferError, load_workspace, save_workspace

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    chat_id = _session().id
    save_workspace(chat_id, {"report.csv": b"old"}, revision="same-history")
    assert load_workspace(chat_id, revision="same-history") == {"report.csv": b"old"}
    runtime_handoff.note_native_runtime_entry(chat_id)
    _enter_engine(chat_id)
    with pytest.raises(WorkspaceTransferError, match="earlier runtime period"):
        load_workspace(chat_id, revision="same-history")
    save_workspace(chat_id, {"report.csv": b"new"}, revision="same-history")
    assert load_workspace(chat_id, revision="same-history") == {"report.csv": b"new"}


@pytest.mark.parametrize("with_history", [False, True])
def test_prepared_history_allows_only_queued_user_messages_after_unchanged_export(tmp_path, monkeypatch, with_history):
    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(transfer, "workspace_dir", lambda session: tmp_path / "workspace")
    messages = [SimpleNamespace(id="prior", role="assistant", content="Prior answer")] if with_history else []
    repo = SimpleNamespace(list_messages=lambda *args, **kwargs: messages[:])
    exported_revision = transfer.revision(repo, _session())
    archive = _archive(tmp_path / "input.tar", {"outputs/report.csv": b"old report"})
    transfer.import_workspace_archive(_session(), repo, archive)
    messages.append(SimpleNamespace(id="queued", role="user", content="Please continue"))
    assert transfer.revision(repo, _session()) != exported_revision
    assert transfer.prepared_revision(repo, _session()) == exported_revision
    assert transfer.load_workspace(_session().id, revision=transfer.prepared_revision(repo, _session())) == {
        "outputs/report.csv": b"old report"
    }
    transfer.restore_workspace(
        _session().id, tmp_path / "restored", revision=transfer.prepared_revision(repo, _session())
    )
    assert (tmp_path / "restored/outputs/report.csv").read_bytes() == b"old report"


@pytest.mark.parametrize("change", ["edit_prefix", "remove_prefix", "assistant", "tool"])
def test_prepared_history_rejects_modified_prefix_or_executed_turn(tmp_path, monkeypatch, change):
    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(transfer, "workspace_dir", lambda session: tmp_path / "workspace")
    messages = [SimpleNamespace(id="prior", role="assistant", content="Prior answer")]
    repo = SimpleNamespace(list_messages=lambda *args, **kwargs: messages[:])
    transfer.import_workspace_archive(_session(), repo, _archive(tmp_path / "input.tar", {"report.csv": b"report"}))
    if change == "edit_prefix":
        messages[0].content = "Changed answer"
    elif change == "remove_prefix":
        messages.clear()
    else:
        messages.extend(
            [
                SimpleNamespace(id="queued", role="user", content="Please continue"),
                SimpleNamespace(id="response", role=change, content=""),
            ]
        )
    with pytest.raises(WorkspaceTransferError):
        transfer.prepared_revision(repo, _session())


def test_direct_snapshot_without_history_cursor_keeps_strict_revision_check(tmp_path, monkeypatch):
    from app.chat import runtime_workspace as transfer

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    messages = [SimpleNamespace(id="prior", role="assistant", content="Prior answer")]
    repo = SimpleNamespace(list_messages=lambda *args, **kwargs: messages[:])
    transfer.save_workspace(_session().id, {"report.csv": b"report"}, revision=transfer.revision(repo, _session()))
    messages.append(SimpleNamespace(id="queued", role="user", content="Please continue"))
    with pytest.raises(WorkspaceTransferError, match="changed after export"):
        transfer.prepared_revision(repo, _session())


def test_background_import_stages_once_without_touching_live_workspaces(tmp_path, monkeypatch):
    from app.chat import runtime_handoff
    from app.chat import runtime_workspace as transfer
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from tests._system_db import migrated_system_db

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    conn = migrated_system_db()
    try:
        repo = ChatRepository(conn)
        session = repo.create_session(user_email="person@example.com", surface=Surface.WEB)
        repo.set_sandbox_ref(session.id, sandbox_id="kai-engine:source", runner_pid=1)
        session = repo.get_session(session.id)
        repo.append_message(session_id=session.id, role="assistant", content="Original answer")
        workspace = transfer.workspace_dir(session)
        workspace.mkdir(parents=True)
        (workspace / "untouched.txt").write_text("host files")
        archive = _archive(tmp_path / "input.tar", {".hidden": b"hidden", "outputs/report.csv": b"report"})
        before = transfer.revision(repo, session)
        assert transfer.import_workspace_archive(session, repo, archive, background=True) == 2
        assert (workspace / "untouched.txt").read_text() == "host files"
        assert not (workspace / "outputs/report.csv").exists()
        assert transfer.revision(repo, session) == before
        with pytest.raises(WorkspaceTransferError, match="already prepared"):
            transfer.import_workspace_archive(session, repo, archive, background=True)
        repo.append_message(session_id=session.id, role="user", content="Continue")
        transfer.restore_workspace(session.id, workspace, revision=transfer.prepared_revision(repo, session))
        runtime_handoff.note_native_runtime_entry(session.id)
        (workspace / "outputs/report.csv").write_bytes(b"native answer")
        with pytest.raises(WorkspaceTransferError, match="native"):
            transfer.import_workspace_archive(session, repo, archive, background=True)
        assert (workspace / "outputs/report.csv").read_bytes() == b"native answer"
        fresh = repo.create_session(user_email="other@example.com", surface=Surface.WEB)
        with pytest.raises(WorkspaceTransferError, match="Kai"):
            transfer.import_workspace_archive(fresh, repo, archive, background=True)
    finally:
        conn.close()


def test_install_prepared_switches_an_unopened_kai_chat_to_native_without_a_sandbox(tmp_path, monkeypatch):
    from app.chat import runtime_handoff
    from app.chat import runtime_workspace as transfer
    from app.chat.persistence import ChatRepository
    from app.chat.types import Surface
    from tests._system_db import migrated_system_db

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    conn = migrated_system_db()
    try:
        repo = ChatRepository(conn)
        session = repo.create_session(user_email="person@example.com", surface=Surface.WEB)
        repo.set_sandbox_ref(session.id, sandbox_id="kai-engine:source", runner_pid=1)
        session = repo.get_session(session.id)
        repo.append_message(session_id=session.id, role="assistant", content="Original answer")
        archive = _archive(tmp_path / "input.tar", {"outputs/report.csv": b"report", "CLAUDE.md": b"managed"})
        transfer.import_workspace_archive(session, repo, archive, background=True)
        workspace = transfer.workspace_dir(session)
        assert transfer.install_prepared(session, repo, dry_run=True) == (1, 6)
        assert not (workspace / "outputs/report.csv").exists()
        assert repo.get_session(session.id).sandbox_id == "kai-engine:source"
        assert transfer.install_prepared(session, repo) == (1, 6)
        assert (workspace / "outputs/report.csv").read_bytes() == b"report"
        assert repo.get_session(session.id).sandbox_id is None
        assert runtime_handoff.runtime_state(session.id)["runtime"] == "docker"
        assert runtime_handoff.marked(session.id, runtime_handoff.MARK_OUTPUTS_RESTORED)
        with pytest.raises(WorkspaceTransferError, match="native"):
            transfer.install_prepared(repo.get_session(session.id), repo)
    finally:
        conn.close()


def test_install_prepared_cli_skips_owned_chats_and_reports_failures(tmp_path, monkeypatch, capsys):
    import json

    from app import secrets
    from app.chat import persistence, runtime_workspace
    from app.coordination import factory
    from src import repositories

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    state = tmp_path / "state"
    state.mkdir()
    (state / "instance.yaml").write_text("chat:\n  provider: docker\n")
    monkeypatch.delenv("AGNES_CHAT_PROVIDER", raising=False)
    monkeypatch.setattr(secrets, "_state_dir", lambda: state)
    monkeypatch.setattr(repositories, "use_pg", lambda: True)
    sessions = [SimpleNamespace(id=f"chat_{n}", sandbox_id="kai-engine:x") for n in ("owned", "broken", "ready")]

    class Repo:
        _sessions_pg = object()

        def __init__(self, conn):
            pass

        def list_runtime_migration_sessions(self):
            return sessions

    released = []
    owners = SimpleNamespace(
        acquire_owner=lambda chat_id, gateway, lease: None if chat_id == "chat_owned" else 7,
        release_owner=lambda chat_id, gateway, generation: released.append((chat_id, generation)),
    )

    def install(session, repo, *, dry_run):
        if session.id == "chat_broken":
            raise WorkspaceTransferError("Conversation changed after export")
        return (2, 10)

    monkeypatch.setattr(persistence, "ChatRepository", Repo)
    monkeypatch.setattr(repositories, "chat_turns_repo", lambda: owners)
    monkeypatch.setattr(factory, "coordination", lambda: SimpleNamespace(lease_owner=lambda key: None))
    monkeypatch.setattr(runtime_workspace, "prepared", lambda chat_id: True)
    monkeypatch.setattr(runtime_workspace, "install_prepared", install)
    assert _cli().main(["--background", "--install-prepared"]) == 1
    summary = json.loads(capsys.readouterr().out)
    assert summary["installed"] == 1 and summary["files"] == 2 and summary["bytes"] == 10
    assert summary["skipped"] == [{"chat_id": "chat_owned", "reason": "live gateway owner"}]
    assert [row["chat_id"] for row in summary["failed"]] == ["chat_broken"]
    assert released == [("chat_broken", 7), ("chat_ready", 7)]
    with pytest.raises(SystemExit):
        _cli().main(["--install-prepared"])


def test_background_snapshot_publication_has_one_winner(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from app.chat.runtime_workspace import load_workspace

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    barrier = Barrier(2)

    def publish(value):
        barrier.wait(timeout=5)
        try:
            save_workspace(_session().id, {"result": value}, revision="r", replace_existing=False)
            return value
        except WorkspaceTransferError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, [b"first", b"second"]))
    winner = [value for value in results if value is not None]
    assert len(winner) == 1
    assert load_workspace(_session().id, revision="r") == {"result": winner[0]}
