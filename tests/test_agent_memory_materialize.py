from __future__ import annotations

import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.chat.session_memory import write_agent_notes

AGENT = {"id": "agent-1", "owner_user_id": "u1", "is_default": False, "deleted_at": None}


def _memory(content: str, **overrides) -> dict:
    row = {
        "id": str(uuid.uuid4()),
        "agent_id": "agent-1",
        "owner_user_id": "owner-1",
        "content": content,
        "source_session_id": None,
        "status": "active",
        "observed_at": "2026-07-20 10:00:00",
    }
    row.update(overrides)
    return row


class _FakeMemoriesRepo:
    def __init__(self, memories=None, raise_on_list=False):
        self._memories = memories or []
        self._raise = raise_on_list

    def list_active(self, *, reader):
        if self._raise:
            raise RuntimeError("db exploded")
        return self._memories


def _patch_repo(monkeypatch, repo):
    monkeypatch.setattr("src.repositories.memory_notes_repo", lambda: repo)
    monkeypatch.setattr("src.repositories.agents_repo", lambda: SimpleNamespace(get_by_id=lambda agent_id, include_managed=False: AGENT))
    monkeypatch.setattr(
        "src.repositories.users_repo", lambda: SimpleNamespace(get_by_email=lambda email: {"id": "u1", "email": email})
    )


def _session(**kw):
    base = {
        "id": "s1",
        "user_email": "u1@x.com",
        "agent_id": "agent-1",
        "is_co_session": False,
        "surface": "web",
        "origin": None,
        "profile": None,
        "memory_off": False,
        "channel_thread_id": None,
        "started_at": None,
    }
    base.update(kw)
    return SimpleNamespace(**base)


def test_the_agent_notes_are_written_with_their_ids_and_dates(tmp_path, monkeypatch):
    memories = [
        _memory("Remember to always confirm budget.", observed_at="2026-07-22 09:00:00"),
        _memory("Prefers metric units.", observed_at="2026-07-18 09:00:00"),
    ]
    _patch_repo(monkeypatch, _FakeMemoriesRepo(memories))

    assert write_agent_notes(_session(), tmp_path) == 2

    text = (tmp_path / ".claude" / "rules" / "agent_memory.md").read_text(encoding="utf-8")
    assert f"- [{memories[0]['id']}] (2026-07-22) Remember to always confirm budget." in text
    assert f"- [{memories[1]['id']}] (2026-07-18) Prefers metric units." in text


def test_no_active_notes_or_no_agent_writes_nothing(tmp_path, monkeypatch):
    _patch_repo(monkeypatch, _FakeMemoriesRepo([]))
    assert write_agent_notes(_session(), tmp_path) == 0
    _patch_repo(monkeypatch, _FakeMemoriesRepo([_memory("should never be read")]))
    assert write_agent_notes(_session(agent_id=None), tmp_path) == 0
    assert not (tmp_path / ".claude").exists()


def test_a_repo_or_disk_failure_writes_nothing_and_never_raises(tmp_path, monkeypatch):
    _patch_repo(monkeypatch, _FakeMemoriesRepo(raise_on_list=True))
    assert write_agent_notes(_session(), tmp_path) == 0
    assert not (tmp_path / ".claude" / "rules" / "agent_memory.md").exists()

    _patch_repo(monkeypatch, _FakeMemoriesRepo([_memory("hi")]))
    bogus_dir = tmp_path / "not_a_dir"
    bogus_dir.write_text("i am a file, not a directory")
    assert write_agent_notes(_session(), bogus_dir) == 0


def _plain_session(tmp_path: Path) -> tuple[Path, Path]:
    user = tmp_path / "users" / "a@b.com"
    shared = user / "workspace" / ".claude"
    (shared / "skills" / "s1").mkdir(parents=True)
    (shared / "skills" / "s1" / "SKILL.md").write_text("skill")
    sdir = user / "sessions" / "chat1"
    sdir.mkdir(parents=True)
    (sdir / ".claude").symlink_to(shared)
    return sdir, shared


def test_the_notes_never_write_through_the_shared_claude_link(tmp_path, monkeypatch):
    _patch_repo(monkeypatch, _FakeMemoriesRepo([_memory("private to this agent")]))
    sdir, shared = _plain_session(tmp_path)

    assert write_agent_notes(_session(), sdir) == 1

    assert not (shared / "rules" / "agent_memory.md").exists()
    assert not (sdir / ".claude").is_symlink()
    assert "private to this agent" in (sdir / ".claude" / "rules" / "agent_memory.md").read_text(encoding="utf-8")
    assert (sdir / ".claude" / "skills" / "s1" / "SKILL.md").read_text() == "skill"


def test_the_notes_copy_the_workspace_not_a_repointed_link(tmp_path, monkeypatch):
    _patch_repo(monkeypatch, _FakeMemoriesRepo([_memory("hi")]))
    sdir, _ = _plain_session(tmp_path)
    elsewhere = tmp_path / "host_secrets"
    elsewhere.mkdir()
    (elsewhere / "key").write_text("secret")
    (sdir / ".claude").unlink()
    (sdir / ".claude").symlink_to(elsewhere)

    write_agent_notes(_session(), sdir)

    assert not (sdir / ".claude" / "key").exists()
    assert (sdir / ".claude" / "skills" / "s1" / "SKILL.md").exists()


def test_a_previous_spawns_file_is_dropped_when_no_note_remains(tmp_path, monkeypatch):
    sdir, _ = _plain_session(tmp_path)
    _patch_repo(monkeypatch, _FakeMemoriesRepo([_memory("forgotten later")]))
    write_agent_notes(_session(), sdir)

    _patch_repo(monkeypatch, _FakeMemoriesRepo([]))
    assert write_agent_notes(_session(), sdir) == 0

    assert not (sdir / ".claude" / "rules" / "agent_memory.md").exists()


# ---------------------------------------------------------------------------
# Integration seam — ChatManager._spawn_live must materialize memories
# BEFORE _spawn_runner (which uploads session_dir into the remote sandbox).
# Mirrors tests/test_agent_profile_spawn.py's spawn_env fixture shape.
# ---------------------------------------------------------------------------


def _make_workdir_mgr(tmp_path: Path, repo):
    from app.chat.workdir import WorkdirManager

    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / "CLAUDE.md").write_text("generic analyst rails")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=repo,
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
    )


@pytest.fixture
def spawn_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(exist_ok=True)

    from app.chat.config import ChatConfig
    from app.chat.manager import ChatManager
    from app.chat.persistence import ChatRepository
    from src.db import get_system_db

    conn = get_system_db()
    repo = ChatRepository(conn)
    workdir_mgr = _make_workdir_mgr(tmp_path, repo)
    provider = MagicMock()
    provider.spawn = AsyncMock()
    mgr = ChatManager(
        provider=provider,
        workdir_mgr=workdir_mgr,
        repo=repo,
        config=ChatConfig(enabled=True, concurrency_per_user=2, provider="docker"),
    )
    return mgr, repo


def _fake_handle():
    from tests.chat_fakes import FakeHandle

    return FakeHandle()


def _surface_web():
    from app.chat.types import Surface

    return Surface.WEB


def test_spawn_live_materializes_memories_before_spawn_runner(spawn_env, monkeypatch):
    """The file must exist in session_dir at the moment _spawn_runner (the
    call that uploads the workdir into the sandbox) is invoked — proving
    materialization happened at the pre-spawn seam, not after."""
    import asyncio

    from src.repositories import agents_repo, users_repo

    mgr, repo = spawn_env
    users_repo().create(id="u1", email="u1@x.com", name="Owner")
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="u1",
        name="Memory Agent",
        slug="memory-agent",
        system_prompt="You have memories.",
    )
    monkeypatch.setattr(
        "src.repositories.memory_notes_repo",
        lambda: _FakeMemoriesRepo([_memory("Analyst prefers charts over tables.")]),
    )

    seen_at_spawn_runner = {}
    real_spawn_runner = mgr._spawn_runner

    def _context_claude_code_loads(session_dir: Path) -> str:
        loaded = [session_dir / "CLAUDE.md", *sorted((session_dir / ".claude" / "rules").glob("*.md"))]
        return "".join(path.read_text(encoding="utf-8") for path in loaded if path.is_file())

    async def _spy_spawn_runner(session, session_dir, **kwargs):
        memory_file = session_dir / ".claude" / "rules" / "agent_memory.md"
        seen_at_spawn_runner["exists"] = memory_file.exists()
        seen_at_spawn_runner["text"] = _context_claude_code_loads(session_dir)
        return await real_spawn_runner(session, session_dir, **kwargs)

    mgr._spawn_runner = _spy_spawn_runner

    async def _run():
        handle = _fake_handle()
        mgr._provider.spawn = AsyncMock(return_value=handle)
        s = repo.create_session(user_email="u1@x.com", surface=_surface_web(), agent_id=agent_id)
        live = await mgr._spawn_live(s)
        try:
            assert seen_at_spawn_runner["exists"] is True
            assert "Analyst prefers charts over tables." in seen_at_spawn_runner["text"]
            memory_file = live.session_dir / ".claude" / "rules" / "agent_memory.md"
            assert memory_file.exists()
        finally:
            await mgr.kill(s.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())


def test_spawn_live_default_agent_no_memories_writes_nothing(spawn_env):
    """Unchanged-web-chat invariant: the default agent (no memories, empty
    system_prompt) must not get an agent-memory.md — matches the existing
    default-agent-unchanged guarantee for the persona/CLAUDE.md seam."""
    import asyncio

    from src.repositories import agents_repo

    mgr, repo = spawn_env
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id="u2",
        name="Default",
        slug="default",
        system_prompt="",
    )

    async def _run():
        handle = _fake_handle()
        mgr._provider.spawn = AsyncMock(return_value=handle)
        s = repo.create_session(user_email="u2@x.com", surface=_surface_web(), agent_id=agent_id)
        live = await mgr._spawn_live(s)
        try:
            assert not (live.session_dir / ".claude" / "rules" / "agent_memory.md").exists()
        finally:
            await mgr.kill(s.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())


def test_spawn_live_no_agent_id_writes_nothing(spawn_env):
    """No agent_id at all must not attempt memory materialization."""
    import asyncio

    mgr, repo = spawn_env

    async def _run():
        handle = _fake_handle()
        mgr._provider.spawn = AsyncMock(return_value=handle)
        s = repo.create_session(user_email="u3@x.com", surface=_surface_web())
        assert s.agent_id is None
        live = await mgr._spawn_live(s)
        try:
            assert not (live.session_dir / ".claude" / "rules" / "agent_memory.md").exists()
        finally:
            await mgr.kill(s.id, reason="test_done")
            handle.emit_eof()

    asyncio.run(_run())
