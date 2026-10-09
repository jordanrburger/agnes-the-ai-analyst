from __future__ import annotations

import io
import json
import tarfile

import pytest

from app.chat.marketplace_payload import PluginRoots
from tests.test_kai_workspace_profile import _session

ROOT = ".claude/agnes-marketplace/plugins/mkt-kbl"
SKILL = ".claude/skills/keboola-cli/SKILL.md"


def _archive_members(archive: bytes) -> dict[str, tuple[bytes, int]]:
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        return {m.name: (tar.extractfile(m).read(), m.mode) for m in tar.getmembers() if m.isfile()}


@pytest.fixture
def stack(monkeypatch, tmp_path):
    import app.api.kai as kai_mod

    skill = tmp_path / "SKILL.md"
    skill.write_text("---\nname: keboola-cli\n---\nRun ${CLAUDE_PLUGIN_ROOT}/scripts/migrate.py\n", encoding="utf-8")
    roots = PluginRoots(
        members={
            ".claude/agnes-marketplace/.claude-plugin/marketplace.json": b"{}",
            f"{ROOT}/bin/kbl": b"#!/bin/sh\necho kbl\n",
            f"{ROOT}/scripts/migrate.py": b"print('migrate')\n",
        },
        executables=frozenset({f"{ROOT}/bin/kbl"}),
        rendered={SKILL: b"rendered skill"},
        executable_dirs=(f"{ROOT}/bin",),
    )
    monkeypatch.setattr(kai_mod, "_marketplace_components", lambda conn, owner: ({SKILL: skill}, {}, {}))
    monkeypatch.setattr(kai_mod, "_marketplace_plugin_roots", lambda conn, owner: roots)
    return kai_mod, skill, roots


def _build(kai_mod) -> dict[str, tuple[bytes, int]]:
    archive = kai_mod._build_workspace_archive(_session())
    assert archive is not None
    return _archive_members(archive)


def _session_start_commands(members: dict[str, tuple[bytes, int]]) -> list[str]:
    hooks = json.loads(members[".claude/settings.json"][0]).get("hooks", {})
    return [hook["command"] for group in hooks.get("SessionStart", []) for hook in group["hooks"]]


def test_the_engine_workspace_carries_each_plugin_root(seeded_app, stack):
    kai_mod, _skill, _roots = stack

    members = _build(kai_mod)

    assert members[f"{ROOT}/scripts/migrate.py"][0] == b"print('migrate')\n"
    assert members[f"{ROOT}/bin/kbl"][0] == b"#!/bin/sh\necho kbl\n"
    assert ".claude/agnes-marketplace/.claude-plugin/marketplace.json" in members


def test_a_plugin_executable_keeps_its_exec_bit(seeded_app, stack):
    kai_mod, _skill, _roots = stack

    members = _build(kai_mod)

    assert members[f"{ROOT}/bin/kbl"][1] & 0o111 == 0o111
    assert members[f"{ROOT}/scripts/migrate.py"][1] & 0o111 == 0


def test_the_flattened_skill_ships_with_its_plugin_root_resolved(seeded_app, stack):
    kai_mod, _skill, _roots = stack

    members = _build(kai_mod)

    assert members[SKILL][0] == b"rendered skill"


def test_plugin_bin_directories_join_the_session_path(seeded_app, stack):
    kai_mod, _skill, _roots = stack

    members = _build(kai_mod)

    assert any(f"$CLAUDE_PROJECT_DIR/{ROOT}/bin" in command for command in _session_start_commands(members))
    assert "PreToolUse" in json.loads(members[".claude/settings.json"][0])["hooks"]


def test_a_plugin_session_start_hook_survives_beside_the_path_hook(seeded_app, stack, monkeypatch):
    kai_mod, skill, _roots = stack
    plugin_hook = {"SessionStart": [{"hooks": [{"type": "command", "command": "echo plugin-start"}]}]}
    monkeypatch.setattr(kai_mod, "_marketplace_components", lambda conn, owner: ({SKILL: skill}, plugin_hook, {}))

    commands = _session_start_commands(_build(kai_mod))

    assert commands[0] == "echo plugin-start"
    assert any(f"{ROOT}/bin" in command for command in commands[1:])


def test_a_rendering_for_a_file_the_stack_did_not_flatten_is_ignored(seeded_app, stack, monkeypatch):
    kai_mod, _skill, roots = stack
    stray = PluginRoots(
        members=roots.members,
        executables=roots.executables,
        rendered={".claude/skills/not-flattened/SKILL.md": b"stray"},
        executable_dirs=roots.executable_dirs,
    )
    monkeypatch.setattr(kai_mod, "_marketplace_plugin_roots", lambda conn, owner: stray)

    members = _build(kai_mod)

    assert ".claude/skills/not-flattened/SKILL.md" not in members
    assert members[SKILL][0].startswith(b"---\nname: keboola-cli")


def test_plugin_roots_that_do_not_fit_are_left_out_whole(seeded_app, stack, monkeypatch):
    kai_mod, skill, _roots = stack
    monkeypatch.setattr(kai_mod, "_marketplace_plugin_roots", lambda conn, owner: None)
    flattened_only = sum(len(payload) for payload, _mode in _build(kai_mod).values())
    oversized = PluginRoots(
        members={f"{ROOT}/bin/kbl": b"x" * 4096},
        executables=frozenset({f"{ROOT}/bin/kbl"}),
        rendered={SKILL: b"rendered skill"},
        executable_dirs=(f"{ROOT}/bin",),
    )
    monkeypatch.setattr(kai_mod, "_marketplace_plugin_roots", lambda conn, owner: oversized)
    monkeypatch.setattr(kai_mod, "_WORKSPACE_ARCHIVE_HEADROOM_BYTES", 0)
    monkeypatch.setattr(kai_mod, "_MAX_WORKSPACE_ARCHIVE_BYTES", flattened_only + 1024)

    members = _build(kai_mod)

    assert not any(name.startswith(".claude/agnes-marketplace/") for name in members)
    assert members[SKILL][0] == skill.read_bytes()
    assert not any(ROOT in command for command in _session_start_commands(members))


def test_no_owner_means_no_plugin_roots(seeded_app):
    import app.api.kai as kai_mod

    assert kai_mod._marketplace_plugin_roots(None, None) is None


def test_cache_files_the_archive_drops_do_not_count_against_the_plugin_roots(seeded_app, stack, monkeypatch):
    kai_mod, _skill, roots = stack
    monkeypatch.setattr(kai_mod, "_marketplace_plugin_roots", lambda conn, owner: None)
    flattened_only = sum(len(payload) for payload, _mode in _build(kai_mod).values())
    with_cache = PluginRoots(
        members={
            **roots.members,
            f"{ROOT}/scripts/__pycache__/migrate.cpython-313.pyc": b"x" * 65536,
            f"{ROOT}/scripts/stale.pyc": b"x" * 65536,
        },
        executables=roots.executables,
        rendered=roots.rendered,
        executable_dirs=roots.executable_dirs,
    )
    monkeypatch.setattr(kai_mod, "_marketplace_plugin_roots", lambda conn, owner: with_cache)
    monkeypatch.setattr(kai_mod, "_WORKSPACE_ARCHIVE_HEADROOM_BYTES", 0)
    monkeypatch.setattr(kai_mod, "_MAX_WORKSPACE_ARCHIVE_BYTES", flattened_only + 8192)

    members = _build(kai_mod)

    assert members[f"{ROOT}/scripts/migrate.py"][0] == b"print('migrate')\n"
    assert not any(name.endswith(".pyc") for name in members)
