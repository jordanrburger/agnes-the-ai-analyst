"""Tests for cli/lib/commands.py:install_claude_commands."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from cli.lib.commands import install_claude_commands


@pytest.fixture(autouse=True)
def user_claude_dir(tmp_path_factory, monkeypatch) -> Path:
    claude_dir = tmp_path_factory.mktemp("claude-config")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude_dir))
    agnes_dir = tmp_path_factory.mktemp("agnes-config")
    (agnes_dir / "config.yaml").write_text("server: http://localhost:9\n", encoding="utf-8")
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(agnes_dir))
    _private_everywhere(False)
    return claude_dir


def _private_everywhere(on: bool) -> None:
    from cli.lib.server_features import AGNES_PRIVATE_EVERYWHERE, store_server_features

    store_server_features({"session-gzip", AGNES_PRIVATE_EVERYWHERE} if on else {"session-gzip"})


def _read_managed_command(workspace: Path) -> str:
    return (workspace / ".claude" / "commands" / "update-agnes-plugins.md").read_text(
        encoding="utf-8"
    )


def test_install_writes_slash_command_file(tmp_path):
    """install_claude_commands writes update-agnes-plugins.md into
    <workspace>/.claude/commands/. The file is the bundled template
    (frontmatter + body) — the test just pins that *something* lands and
    that frontmatter shape is intact, so a future template edit doesn't
    silently lose its description metadata."""
    install_claude_commands(tmp_path)
    body = _read_managed_command(tmp_path)
    assert body.startswith("---"), body[:120]
    assert "description:" in body.split("---", 2)[1], body[:200]
    # The slash command's whole point: invoke `agnes refresh-marketplace`.
    # Pin that the bundled body actually references the command.
    assert "agnes refresh-marketplace" in body


def test_install_creates_commands_dir_when_missing(tmp_path):
    """Workspace without a .claude/ tree at all → install creates both
    .claude/ and .claude/commands/."""
    assert not (tmp_path / ".claude").exists()
    install_claude_commands(tmp_path)
    assert (tmp_path / ".claude" / "commands").is_dir()


def test_install_overwrites_existing_managed_file(tmp_path):
    """Even if the workspace has a hand-edited copy of the managed slash
    command, install overwrites with the canonical template — server-
    managed by design (Q2 of the design discussion). Users who want to
    customize copy to a different filename, which is preserved by the
    third-party-untouched test below."""
    cmd_dir = tmp_path / ".claude" / "commands"
    cmd_dir.mkdir(parents=True)
    (cmd_dir / "update-agnes-plugins.md").write_text(
        "USER EDIT THAT MUST BE OVERWRITTEN", encoding="utf-8",
    )
    install_claude_commands(tmp_path)
    body = _read_managed_command(tmp_path)
    assert "USER EDIT" not in body
    assert "agnes refresh-marketplace" in body


def test_install_does_not_touch_other_command_files(tmp_path):
    """User's own slash commands under .claude/commands/ (e.g.
    my-custom.md, project-specific helpers) must survive install
    untouched. Only the Agnes-managed command files are overwritten."""
    cmd_dir = tmp_path / ".claude" / "commands"
    cmd_dir.mkdir(parents=True)
    custom_path = cmd_dir / "my-custom.md"
    custom_body = "---\ndescription: my own slash command\n---\n\nhello"
    custom_path.write_text(custom_body, encoding="utf-8")

    install_claude_commands(tmp_path)
    assert custom_path.read_text(encoding="utf-8") == custom_body


def test_install_idempotent(tmp_path):
    """Two consecutive installs produce identical state. Important
    because `agnes init --force` re-runs the installer and the
    SessionStart hook chain (in some future world where we wire it up)
    might too — neither should accumulate stray files or change content
    on a no-op invocation."""
    install_claude_commands(tmp_path)
    first = _read_managed_command(tmp_path)
    managed = sorted((tmp_path / ".claude" / "commands").iterdir())
    for path in managed:
        os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    install_claude_commands(tmp_path)
    second = _read_managed_command(tmp_path)
    assert first == second
    assert [p.stat().st_mtime_ns for p in managed] == [1_000_000_000] * len(managed)
    # Exactly the managed files, no strays.
    cmd_dir_files = sorted(p.name for p in (tmp_path / ".claude" / "commands").iterdir())
    assert cmd_dir_files == ["agnes-private.md", "agnes-wallet.md", "update-agnes-plugins.md"]


def test_install_writes_agnes_private_slash_command_at_user_scope(tmp_path, user_claude_dir):
    _private_everywhere(True)
    install_claude_commands(tmp_path)
    body = (user_claude_dir / "commands" / "agnes-private.md").read_text(encoding="utf-8")
    assert body.startswith("---"), body[:120]
    frontmatter = body.split("---", 2)[1]
    assert "description:" in frontmatter
    # User-only: the model must never invoke /agnes-private on its own —
    # marking a session private is the analyst's deliberate action. The
    # frontmatter flag hides the command from the model entirely while
    # keeping it typeable by the user.
    assert "disable-model-invocation: true" in frontmatter
    # `!`-prefix runs as bash directly — deterministic, no AI tokens.
    assert "agnes mark-private" in body
    assert "allowed-tools: Bash(agnes mark-private" in frontmatter


def test_install_writes_agnes_wallet_guide(tmp_path):
    install_claude_commands(tmp_path)
    body = (tmp_path / ".claude" / "commands" / "agnes-wallet.md").read_text(encoding="utf-8")
    assert body.startswith("---") and "description:" in body.split("---", 2)[1]
    for needle in ("agnes wallet status", "agnes wallet buy", "--idempotency-key", "agnes wallet buy --help"):
        assert needle in body, needle


def test_install_moves_agnes_private_from_the_workspace_to_user_scope(tmp_path, user_claude_dir):
    workspace_commands = tmp_path / ".claude" / "commands"
    workspace_commands.mkdir(parents=True)
    (workspace_commands / "agnes-private.md").write_text("OLD WORKSPACE COPY", encoding="utf-8")
    custom = workspace_commands / "my-custom.md"
    custom.write_text("mine", encoding="utf-8")
    user_custom = user_claude_dir / "commands" / "their-own.md"
    user_custom.parent.mkdir(parents=True)
    user_custom.write_text("theirs", encoding="utf-8")
    _private_everywhere(True)

    install_claude_commands(tmp_path)
    install_claude_commands(tmp_path)

    assert not (workspace_commands / "agnes-private.md").exists()
    assert (user_claude_dir / "commands" / "agnes-private.md").read_text(encoding="utf-8").startswith("---")
    assert custom.read_text(encoding="utf-8") == "mine"
    assert user_custom.read_text(encoding="utf-8") == "theirs"


def test_install_keeps_the_workspace_copy_when_user_scope_is_not_writable(tmp_path, user_claude_dir):
    workspace_commands = tmp_path / ".claude" / "commands"
    workspace_commands.mkdir(parents=True)
    (workspace_commands / "agnes-private.md").write_text("WORKSPACE COPY", encoding="utf-8")
    (user_claude_dir / "commands").write_text("a file where the commands directory should be", encoding="utf-8")
    _private_everywhere(True)

    install_claude_commands(tmp_path)

    assert (workspace_commands / "agnes-private.md").read_text(encoding="utf-8") == "WORKSPACE COPY"


def test_switch_off_keeps_agnes_private_in_the_workspace_and_leaves_the_shared_user_copy(tmp_path, user_claude_dir):
    _private_everywhere(True)
    install_claude_commands(tmp_path)
    user_copy = user_claude_dir / "commands" / "agnes-private.md"
    assert user_copy.exists()

    _private_everywhere(False)
    install_claude_commands(tmp_path)

    assert user_copy.exists()
    assert (tmp_path / ".claude" / "commands" / "agnes-private.md").read_text(encoding="utf-8").startswith("---")


def test_first_install_without_cached_features_asks_the_server(tmp_path, user_claude_dir, monkeypatch):
    from cli.config import save_config
    from cli.lib.server_features import AGNES_PRIVATE_EVERYWHERE, CONFIG_KEY

    save_config({CONFIG_KEY: None})
    monkeypatch.setattr("cli.lib.server_features.fetch_server_features", lambda: {AGNES_PRIVATE_EVERYWHERE})

    install_claude_commands(tmp_path)

    assert (user_claude_dir / "commands" / "agnes-private.md").exists()
    assert not (tmp_path / ".claude" / "commands" / "agnes-private.md").exists()
