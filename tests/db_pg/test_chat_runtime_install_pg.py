import hashlib
import importlib.util
import io
import json
import tarfile
from pathlib import Path

import pytest
import sqlalchemy as sa

from app import instance_config, secrets
from app.chat import runtime_handoff
from app.chat import runtime_workspace as transfer
from app.chat.persistence import ChatRepository
from app.chat.types import Surface
from app.coordination.factory import reset_coordination_for_tests
from src import db_pg
from src.repositories import chat_message_repo, chat_session_repo, chat_turns_repo, users_repo
from tests.db_pg._schema_replay import url_string


def _cli():
    path = Path(__file__).resolve().parents[2] / "scripts/ops/prepare_chat_runtime.py"
    spec = importlib.util.spec_from_file_location("prepare_chat_runtime", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run(capsys, *args):
    code = _cli().main(["--background", *args])
    captured = capsys.readouterr()
    return code, json.loads(captured.out) if captured.out else captured.err


def _docker_instance(pg_engine, monkeypatch, tmp_path, *, durable_turns):
    monkeypatch.setenv("DATABASE_URL", url_string(pg_engine))
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.delenv("AGNES_CHAT_PROVIDER", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    config = {"features": {"chat_durable_turns": durable_turns}}
    monkeypatch.setattr(instance_config, "_instance_config", config)
    state = tmp_path / "state"
    state.mkdir()
    (state / "instance.yaml").write_text("chat:\n  provider: docker\n")
    monkeypatch.setattr(secrets, "_state_dir", lambda: state)
    db_pg.dispose()
    reset_coordination_for_tests()
    return config


def test_install_prepared_switches_unopened_kai_chats_and_skips_owned_ones(
    pg_engine_with_schema, monkeypatch, tmp_path, capsys
):
    config = _docker_instance(pg_engine_with_schema, monkeypatch, tmp_path, durable_turns=False)
    try:
        users_repo().create("owner", "owner@example.com", "owner")
        repo = ChatRepository(None)
        chats = []
        for name in ("free", "busy", "torn"):
            chat = repo.create_session(user_email="owner@example.com", surface=Surface.WEB)
            repo.set_sandbox_ref(chat.id, sandbox_id=f"kai-engine:{name}", runner_pid=1)
            repo.append_message(session_id=chat.id, role="assistant", content=f"answer {name}")
            chat = repo.get_session(chat.id)
            archive = tmp_path / f"{name}.tar"
            with tarfile.open(archive, "w") as target:
                entry = tarfile.TarInfo("outputs/report.csv")
                entry.size = len(name)
                target.addfile(entry, io.BytesIO(name.encode()))
            transfer.import_workspace_archive(chat, repo, archive, background=True)
            chats.append(chat)
        free, busy, torn = chats
        (tmp_path / "chat_runtime" / torn.id / "history.json").write_text("{")

        code, error = _run(capsys, "--install-prepared")
        assert code == 1 and "chat_durable_turns" in error
        config["features"]["chat_durable_turns"] = True
        assert chat_turns_repo().acquire_owner(busy.id, "live-gateway", 600) == 1

        code, dry = _run(capsys, "--install-prepared", "--dry-run")
        assert code == 1 and dry["installed"] == 2 and dry["bytes"] == 8
        assert [row["chat_id"] for row in dry["failed"]] == [torn.id]
        assert repo.get_session(free.id).sandbox_id == "kai-engine:free"

        code, done = _run(capsys, "--install-prepared")
        assert code == 1 and done["installed"] == 1
        assert done["skipped"] == [{"chat_id": busy.id, "reason": "live gateway owner"}]
        assert (transfer.workspace_dir(free) / "outputs/report.csv").read_bytes() == b"free"
        assert repo.get_session(free.id).sandbox_id is None
        assert runtime_handoff.runtime_state(free.id)["runtime"] == "docker"
        assert chat_turns_repo().get_owner(free.id)["lease_live"] is False
        assert repo.get_session(busy.id).sandbox_id == "kai-engine:busy"
        with pytest.raises(transfer.WorkspaceTransferError, match="ownership was lost"):
            transfer.install_prepared(busy, repo, owned=lambda: False)
        assert not (transfer.workspace_dir(busy) / "outputs/report.csv").exists()

        (tmp_path / "chat_runtime" / torn.id / "history.json").unlink()
        code, listed = _run(capsys, "--inventory")
        assert sorted((row["chat_id"], row["prepared"]) for row in listed) == sorted([(busy.id, True), (torn.id, True)])

        chat_turns_repo().release_owner(busy.id, "live-gateway", 1)
        code, rerun = _run(capsys, "--install-prepared")
        assert code == 0 and rerun["installed"] == 2 and rerun["skipped"] == []
        assert _run(capsys, "--inventory") == (0, [])
    finally:
        db_pg.dispose()
        reset_coordination_for_tests()


def test_install_prepared_accepts_export_hashed_with_the_pre_steering_transcript(
    pg_engine_with_schema, monkeypatch, tmp_path, capsys
):
    _docker_instance(pg_engine_with_schema, monkeypatch, tmp_path, durable_turns=True)
    try:
        users_repo().create("owner", "owner@example.com", "owner")
        sessions = chat_session_repo()
        messages = chat_message_repo()
        chat = sessions.create_session(user_email="owner@example.com", surface=Surface.WEB)
        sessions.set_sandbox_ref(chat.id, sandbox_id="kai-engine:legacy", runner_pid=1)
        messages.append_message(
            session_id=chat.id, role="user", content="Count orders", sender_email="owner@example.com"
        )
        answer = messages.append_message(
            session_id=chat.id, role="assistant", content="Prior answer", parts=[{"type": "text"}]
        )
        chat = sessions.get_session(chat.id)
        archive = tmp_path / "legacy.tar"
        with tarfile.open(archive, "w") as target:
            entry = tarfile.TarInfo("outputs/report.csv")
            entry.size = 6
            target.addfile(entry, io.BytesIO(b"legacy"))
        transfer.import_workspace_archive(chat, messages, archive, background=True)
        legacy = (
            "## Complete conversation transcript\n\n"
            "This is persisted prior context. Do not re-answer or execute earlier requests; "
            "respond only to the current new message.\n\n"
            "**User (owner@example.com):**\nCount orders\n\n"
            "**Assistant:**\nPrior answer\n\nPersisted message parts:\n```json\n"
            '[{"type": "text"}]\n```\n'
        )
        manifest_path = tmp_path / "chat_runtime" / chat.id / "workspace.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["revision"] = hashlib.sha256(legacy.encode()).hexdigest()
        manifest_path.write_text(json.dumps(manifest))
        messages.append_message(session_id=chat.id, role="user", content="Please continue")

        def set_answer(content):
            with pg_engine_with_schema.begin() as conn:
                conn.execute(
                    sa.text("UPDATE chat_messages SET content = :content WHERE id = :id"),
                    {"content": content, "id": answer.id},
                )

        set_answer("Edited answer")
        code, refused = _run(capsys, "--install-prepared")
        assert code == 1 and refused["installed"] == 0
        assert [row["chat_id"] for row in refused["failed"]] == [chat.id]
        assert transfer.prepared(chat.id)
        assert not (transfer.workspace_dir(chat) / "outputs/report.csv").exists()
        assert sessions.get_session(chat.id).sandbox_id == "kai-engine:legacy"

        set_answer("Prior answer")
        code, done = _run(capsys, "--install-prepared")
        assert code == 0 and done["installed"] == 1 and done["failed"] == []
        assert (transfer.workspace_dir(chat) / "outputs/report.csv").read_bytes() == b"legacy"
        assert sessions.get_session(chat.id).sandbox_id is None
        assert runtime_handoff.runtime_state(chat.id)["runtime"] == "docker"
    finally:
        db_pg.dispose()
        reset_coordination_for_tests()
