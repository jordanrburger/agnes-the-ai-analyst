"""The engine workspace tarball carries the host session dir's ``outputs/``.

A conversation that ran on the docker provider wrote its deliverables into
``<DATA_DIR>/users/<email>/sessions/<chat>/outputs`` (the bind-mounted
``/work/outputs``). When the instance switches to the kai-agent engine the
same conversation continues there — and the engine rebuilds its sandbox
from this tarball, so those files must ride along or the agent would be
asked about a report it can no longer see.
"""

from __future__ import annotations

import io
import tarfile

from app.chat.workdir import session_dir_for
from tests.test_kai_workspace_profile import _session as _base_session


def _session():
    from app.chat.runtime_handoff import note_native_runtime_entry

    session = _base_session()
    note_native_runtime_entry(session.id)
    session_dir_for(session.user_email, session.id).mkdir(parents=True, exist_ok=True)
    return session


def _members(archive: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}


def test_the_engine_workspace_carries_the_host_session_outputs(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = _session()
    outputs = session_dir_for(session.user_email, session.id) / "outputs"
    outputs.mkdir(parents=True)
    (outputs / "report.csv").write_bytes(b"region,total\nA,350\n")
    (outputs / "charts").mkdir()
    (outputs / "charts" / "a.png").write_bytes(b"\x89PNG")
    (outputs / ".hidden").write_bytes(b"skip me")

    members = _members(kai_mod._build_workspace_archive(session))

    assert members["outputs/report.csv"] == b"region,total\nA,350\n"
    assert members["outputs/charts/a.png"] == b"\x89PNG"
    assert members["outputs/.hidden"] == b"skip me"


def test_a_conversation_without_host_outputs_packs_nothing_extra(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    members = _members(kai_mod._build_workspace_archive(_session()))
    assert not any(name.startswith("outputs/") for name in members)


def test_a_symlinked_outputs_dir_is_never_followed_into_the_host(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = _session()
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "host.txt").write_bytes(b"host file")
    sdir = session_dir_for(session.user_email, session.id)
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "outputs").symlink_to(secret, target_is_directory=True)

    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as raised:
        kai_mod._build_workspace_archive(session)
    assert raised.value.detail == "runtime_workspace_unsupported_link"


def test_the_outputs_walk_is_capped(seeded_app, monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(kai_mod, "_SESSION_OUTPUTS_MAX_FILES", 5)
    session = _session()
    outputs = session_dir_for(session.user_email, session.id) / "outputs"
    outputs.mkdir(parents=True)
    for i in range(12):
        (outputs / f"f{i:02d}.txt").write_bytes(b"x")

    import pytest
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as raised:
        kai_mod._build_workspace_archive(session)
    assert raised.value.detail == "runtime_workspace_too_large"


def test_shared_workspace_and_complete_history_reach_the_engine(seeded_app, monkeypatch, tmp_path):
    from dataclasses import replace

    from app.api import kai
    from app.chat.persistence import ChatRepository
    from app.chat.runtime_handoff import note_engine_answer
    from src.db import get_system_db

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = replace(_session(), is_co_session=True)
    repo = ChatRepository(get_system_db())
    repo.append_message(session_id=session.id, role="assistant", content="oldest " + "x" * 30000)
    root = tmp_path / "ephemeral_sessions" / session.id
    (root / "work").mkdir(parents=True)
    (root / "work" / "analysis.sql").write_text("select 1")
    members = _members(kai._build_workspace_archive(session))
    assert members["work/analysis.sql"] == b"select 1"
    assert b"oldest " + b"x" * 30000 in members[".agnes/history.md"]
    note_engine_answer(session.id)
    members = _members(kai._build_workspace_archive(session))
    assert "work/analysis.sql" not in members
    assert ".agnes/history.md" not in members


def test_legacy_engine_workspace_is_unchanged(seeded_app, monkeypatch, tmp_path):
    from app.api import kai

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = _base_session()
    root = session_dir_for(session.user_email, session.id)
    root.mkdir(parents=True)
    (root / "old-local.txt").write_text("must not overwrite engine")
    members = _members(kai._build_workspace_archive(session))
    assert "old-local.txt" not in members
    assert ".agnes/history.md" not in members


def test_transferred_nested_repository_keeps_its_git_files(seeded_app, monkeypatch, tmp_path):
    from app.api import kai

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = _session()
    repo = session_dir_for(session.user_email, session.id) / "work/repo/.git"
    repo.mkdir(parents=True)
    (repo / "HEAD").write_bytes(b"ref: refs/heads/main")
    root = session_dir_for(session.user_email, session.id)
    (root / ".git").mkdir()
    (root / ".git/HEAD").write_text("root repository")
    (root / "empty-input").mkdir(mode=0o750)
    archive = kai._build_workspace_archive(session)
    assert _members(archive)["work/repo/.git/HEAD"] == b"ref: refs/heads/main"
    assert _members(archive)[".git/HEAD"] == b"root repository"
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        assert tar.getmember("empty-input").isdir()
        assert tar.getmember("empty-input").mode == 0o750


def test_missing_handoff_volume_refuses_transfer(seeded_app, monkeypatch, tmp_path):
    import pytest
    from fastapi import HTTPException

    from app.api import kai

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    session = _session()
    session_dir_for(session.user_email, session.id).rmdir()
    with pytest.raises(HTTPException) as raised:
        kai._build_workspace_archive(session)
    assert raised.value.detail == "runtime_workspace_missing"


def test_channel_handoff_retains_files_and_executable_mode(seeded_app, monkeypatch, tmp_path):
    from dataclasses import replace

    from app.api import kai

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("app.chat.channel_turns.channel_claude_md", lambda session: "channel")
    session = replace(_session(), channel_thread_id="thread-1")
    root = tmp_path / "channel_sessions" / session.id / "work"
    root.mkdir(parents=True)
    (root / "run.sh").write_bytes(b"echo ready")
    (root / "run.sh").chmod(0o755)
    archive = kai._build_channel_handoff_archive(session)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        assert tar.getmember("work/run.sh").mode == 0o755
        assert tar.extractfile("work/run.sh").read() == b"echo ready"
        assert ".agnes/history.md" in tar.getnames()
