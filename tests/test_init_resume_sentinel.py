"""`agnes init` after an interrupted run resumes without `--force`.

Regression coverage for issue #259: pre-0.53 every killed `agnes init`
left `CLAUDE.md` on disk but no completion marker; the next attempt
errored with `partial_state` and forced a full re-download.
"""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests._cli import CliRunner


def test_init_complete_constant_points_at_dotfile():
    """The sentinel lives under `.claude/` (already created by init for
    settings.json + hooks) so it doesn't pollute the workspace root and
    doesn't trip the `forbidden_unconditional` check in
    test_clean_install_integration.py (which bans `.agnes/`)."""
    from cli.commands.init import _INIT_COMPLETE_FILE
    assert _INIT_COMPLETE_FILE.startswith(".claude/")
    assert _INIT_COMPLETE_FILE.endswith("init-complete")


def _invoke_init_with_rejected_token(workspace: Path, monkeypatch, tmp_path_factory):
    from cli.commands.init import init_app

    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path_factory.mktemp("cfg")))
    monkeypatch.setattr("cli.commands.init.api_get", lambda *a, **k: MagicMock(status_code=401), raising=False)
    return CliRunner().invoke(
        init_app,
        ["--server-url", "http://test.example.com", "--token", "test-pat", "--workspace", str(workspace)],
    )


@pytest.fixture
def interrupted_workspace(tmp_path: Path) -> Path:
    (tmp_path / "CLAUDE.md").write_text("# Acme — AI Data Analyst\n", encoding="utf-8")
    return tmp_path


def test_workspace_without_sentinel_is_treated_as_resumable(interrupted_workspace, monkeypatch, tmp_path_factory):
    result = _invoke_init_with_rejected_token(interrupted_workspace, monkeypatch, tmp_path_factory)
    assert "Previous init was interrupted" in result.output
    assert "partial_state" not in result.output
    assert "auth_failed" in result.output


def test_workspace_with_sentinel_blocks_without_force(interrupted_workspace, monkeypatch, tmp_path_factory):
    sentinel = interrupted_workspace / ".claude" / "init-complete"
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_text("completed_at: 2026-05-12T10:00:00+00:00\n", encoding="utf-8")
    result = _invoke_init_with_rejected_token(interrupted_workspace, monkeypatch, tmp_path_factory)
    assert result.exit_code == 1
    assert "partial_state" in result.output
    assert "Previous init was interrupted" not in result.output
    assert "auth_failed" not in result.output
