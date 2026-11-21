from __future__ import annotations

from pathlib import Path

from app import switches
from app.chat.persistence import ChatRepository
from app.chat.workdir import WorkdirManager
from tests._system_db import migrated_system_db

USER = "analyst@example.com"


def _manager(tmp_path: Path) -> WorkdirManager:
    bundled = tmp_path / "bundled"
    bundled.mkdir(parents=True, exist_ok=True)
    (bundled / "CLAUDE.md").write_text("# Workspace\n")
    return WorkdirManager(
        data_dir=tmp_path / "data",
        repo=ChatRepository(migrated_system_db()),
        bundled_template_dir=bundled,
        server_url="https://example",
        agnes_version="0.55.0",
        get_marketplace_sha=lambda: "sha-1",
        get_template_status=lambda: None,
        render_workspace_prompt=lambda email: "# Workspace for the analyst\n",
    )


def test_reopening_a_prepared_workspace_follows_the_switch(tmp_path, monkeypatch):
    manager = _manager(tmp_path)
    flags = {"chat_views": False}
    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: flags.get(name, real(name)))

    workspace = manager.ensure_user_workdir(USER, reconcile_marketplace=False)
    claude_md = workspace / "CLAUDE.md"
    assert "## Interactive views" not in claude_md.read_text()

    claude_md.chmod(0o644)
    flags["chat_views"] = True
    assert not manager.needs_reinit(USER), "the flip alone must not force a full re-init"
    manager.ensure_user_workdir(USER, reconcile_marketplace=False)
    manager.ensure_user_workdir(USER, reconcile_marketplace=False)
    assert claude_md.read_text().count("## Interactive views") == 1
    assert claude_md.stat().st_mode & 0o777 == 0o644, "the rewrite keeps the file's permissions"

    flags["chat_views"] = False
    manager.ensure_user_workdir(USER, reconcile_marketplace=False)
    assert "## Interactive views" not in claude_md.read_text()
    assert "# Workspace for the analyst" in claude_md.read_text()
    assert not list(workspace.glob(".CLAUDE.md.*.tmp"))
