"""Native-runner half of an agent execution profile (§E of
docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md).

`ChatManager._spawn_runner` reads the session's agent profile once and hands
the runner `AGNES_MAX_TURNS` / a per-agent `AGNES_PER_TOOL_CALL_SECONDS`, and
the provider a `sandbox_template` (the docker provider maps it through
`chat.docker_images`). A session without a profile — or an instance on the
DuckDB app-state backend, where the table cannot exist — spawns exactly as
before: same env, and no `sandbox_template` keyword at all, so a provider
that predates the parameter keeps working.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.chat.types import Surface
from tests.chat_fakes import FakeHandle
from tests.test_chat_manager import manager  # noqa: F401 — fixture


@pytest.fixture
def spawned(manager, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.auth.access.mint_session_jwt", lambda *a, **k: "tok")
    captured: dict = {}

    async def fake_spawn(**kw):
        captured.update(kw)
        return FakeHandle()

    manager._provider.spawn = fake_spawn

    def _run(agent_id: str | None):
        async def _go():
            s = await manager.create_session(user_email="u@x", surface=Surface.WEB, agent_id=agent_id)
            sess = manager._repo.get_session(s.id)
            await manager._spawn_runner(sess, Path("/tmp"))

        asyncio.run(_go())
        return captured

    return _run


def test_a_profile_overrides_turns_timeout_and_template(spawned, monkeypatch):
    import app.agent_execution_policy as policy

    seen: list = []

    def _load(agent_id, *, strict=False):
        seen.append((agent_id, strict))
        return {
            "sandbox_template": "python-heavy",
            "egress_allow": [],
            "max_turns": 9,
            "tool_timeout_s": 120,
            "run_budget_usd": None,
        }

    monkeypatch.setattr(policy, "load_effective_profile", _load)
    kw = spawned("agent-1")
    assert kw["env"]["AGNES_MAX_TURNS"] == "9"
    assert kw["env"]["AGNES_PER_TOOL_CALL_SECONDS"] == "120"
    assert kw["sandbox_template"] == "python-heavy"
    # Non-strict: a profile read failure must not stop a chat from starting.
    assert seen == [("agent-1", False)]


def test_no_profile_spawns_exactly_as_before(spawned, manager, monkeypatch):  # noqa: F811
    import app.agent_execution_policy as policy

    monkeypatch.setattr(policy, "load_effective_profile", lambda agent_id, *, strict=False: None)
    kw = spawned("agent-1")
    assert "AGNES_MAX_TURNS" not in kw["env"]
    assert kw["env"]["AGNES_PER_TOOL_CALL_SECONDS"] == str(manager._config.per_tool_call_seconds)
    assert "sandbox_template" not in kw


def test_a_session_without_an_agent_never_reads_a_profile(spawned, monkeypatch):
    import app.agent_execution_policy as policy

    def _boom(*a, **k):
        raise AssertionError("no agent, no profile read")

    monkeypatch.setattr(policy, "load_effective_profile", _boom)
    kw = spawned(None)
    assert "AGNES_MAX_TURNS" not in kw["env"]


def test_the_duckdb_backend_spawns_without_a_profile(spawned):
    """The real loader on the DuckDB harness: the repository factory raises
    `RequiresPostgresBackend`, which must read as "no profile", silently."""
    kw = spawned("agent-1")
    assert "AGNES_MAX_TURNS" not in kw["env"]
    assert "sandbox_template" not in kw
