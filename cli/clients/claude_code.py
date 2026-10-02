"""Claude Code adapter.

Claude Code's behaviour is pinned by the existing CLI tests, so this adapter
delegates to the code that already implements it (``cli.commands.global_scope``
for the user-scope layer, ``cli.lib.hooks`` / ``cli.lib.commands`` for the
workspace files, ``cli.lib.session_paths`` for transcripts) instead of
re-implementing it. The user-scope helpers stay in ``global_scope`` because the
tests replace them by name there; the adapter looks them up at call time.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from src.clients import CLAUDE_CODE

from .base import ArtifactState, Installed, Report

LEGACY_STAGE = {"instructions": "rails", "hooks": "hook", "hooks/context": "context"}
_CAPABILITY = {v: k for k, v in LEGACY_STAGE.items()}


class ClaudeCode:
    definition = CLAUDE_CODE

    def detect(self) -> Installed | None:
        found = shutil.which("claude")
        if not found:
            return None
        return Installed(binary=found, version="", config_home=Path.home() / ".claude")

    def converge_global(self, *, want_hook: bool, cli_access: bool, mcp_required: bool, force: bool) -> Report:
        from cli.commands import global_scope as gs

        rows: list[dict] = []
        gs._converge_claude_code(want_hook=want_hook, force=force, report=rows)
        return Report(rows=[self._state(r["stage"], r["status"], r["detail"]) for r in rows])

    def remove_global(self) -> Report:
        from cli.commands import global_scope as gs

        rows: list[dict] = []
        left_behind = gs._remove_claude_code(rows)
        return Report(
            rows=[self._state(r["stage"], r["status"], r["detail"]) for r in rows],
            errors=left_behind,
        )

    def status_global(self) -> list[ArtifactState]:
        from cli.commands import global_scope as gs
        from cli.config import load_config

        return [self._state(r["artifact"], r["state"], r["detail"]) for r in gs._status_claude_code(load_config())]

    def _state(self, stage: str, state: str, detail: str) -> ArtifactState:
        return ArtifactState(
            client=self.definition.id, capability=_CAPABILITY.get(stage, stage), state=state, detail=detail
        )

    def converge_workspace(self, workspace: Path, *, server_url: str) -> Report:
        from cli.lib.commands import install_claude_commands
        from cli.lib.hooks import install_claude_hooks

        install_claude_hooks(workspace)
        install_claude_commands(workspace)
        return Report(
            rows=[
                ArtifactState(self.definition.id, "hooks", "ok", "workspace settings.json"),
                ArtifactState(self.definition.id, "commands", "ok", "workspace slash commands"),
            ]
        )

    def remove_workspace(self, workspace: Path) -> Report:
        return Report()

    def status_workspace(self, workspace: Path) -> list[ArtifactState]:
        from cli.lib.hooks import workspace_has_agnes_hooks

        ok = workspace_has_agnes_hooks(workspace)
        return [ArtifactState(self.definition.id, "hooks", "ok" if ok else "missing", "workspace settings.json")]

    def session_files(self, workspace: Path) -> list[Path]:
        from cli.lib.session_paths import list_session_files

        return list_session_files(workspace)

    def launch_argv(self, workspace: Path) -> list[str]:
        return ["claude"]
