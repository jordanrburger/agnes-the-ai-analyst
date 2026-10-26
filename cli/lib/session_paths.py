"""Locate the current workspace's Claude Code session transcripts on disk.

Claude Code writes session jsonls to ``<projects_root>/<encoded-workspace>/``
where:

- ``projects_root`` is ``$CLAUDE_CONFIG_DIR/projects`` when
  ``CLAUDE_CONFIG_DIR`` is set, otherwise ``~/.claude/projects``.
- the workspace path is encoded by replacing **every** non-alphanumeric
  character with ``-`` and **without** collapsing consecutive dashes. e.g.
  ``C:\\Users\\me\\Workspace`` -> ``C--Users-me-Workspace`` (the ``:`` and
  the first ``\\`` each become a ``-``, so ``C:\\`` yields ``C--``).

This is the encoding recent Claude Code releases use on every platform. An
earlier collapse-runs variant (and a POSIX-normalizing shell shim) produced
the *wrong* folder name on Windows, which is why session upload was
unreliable. We anchor on the workspace root recorded in the Agnes config
(``workspace_root``) rather than reverse-engineering it from the current
working directory, so the scan is stable regardless of where ``agnes push``
is invoked from.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from cli.lib.workspace_manifest import read_manifest
from cli.lib.workspace_resolve import is_workspace_shaped
from services.session_pipeline.lib import CONVERSATION_TURN_TYPES

_GIT_TIMEOUT_SECONDS = 5
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def projects_root() -> Path:
    """Directory Claude Code keeps per-project session folders under."""
    cfg = os.environ.get("CLAUDE_CONFIG_DIR")
    if cfg:
        return Path(cfg) / "projects"
    return Path.home() / ".claude" / "projects"


def user_settings_path() -> Path:
    """User-scope ``settings.json`` that Claude Code actually reads.

    Mirrors :func:`projects_root`: honors ``CLAUDE_CONFIG_DIR`` when set,
    otherwise ``~/.claude``. Uses ``pathlib`` throughout so it resolves
    correctly on both Windows (``%USERPROFILE%\\.claude``) and macOS/Linux
    (``$HOME/.claude``).

    The Claude Code auto-mode classifier reads its ``autoMode`` config ONLY
    from this user-scope file (and managed settings) — never from a project
    ``.claude/settings.json`` — so anything that needs to steer the classifier
    must target this path.
    """
    cfg = os.environ.get("CLAUDE_CONFIG_DIR")
    base = Path(cfg) if cfg else Path.home() / ".claude"
    return base / "settings.json"


def claude_json_path() -> Path:
    cfg = os.environ.get("CLAUDE_CONFIG_DIR")
    return (Path(cfg) if cfg else Path.home()) / ".claude.json"


def encode_workspace(workspace_root: str | Path) -> str:
    """Encode a workspace path to its Claude Code projects-dir folder name.

    Replaces every non-alphanumeric character with ``-``. Does NOT collapse
    runs of ``-`` — Claude Code keeps them, so collapsing would point at a
    non-existent folder on Windows (``C:\\x`` must stay ``C--x``). A single
    trailing path separator is stripped first so ``/a/b`` and ``/a/b/``
    encode identically.
    """
    s = str(workspace_root)
    stripped = s.rstrip("/\\")
    if stripped:
        s = stripped
    return re.sub(r"[^A-Za-z0-9]", "-", s)


def session_dir(workspace_root: str | Path) -> Path:
    """The single ``<projects_root>/<encoded-workspace>/`` folder for *workspace_root*."""
    return projects_root() / encode_workspace(workspace_root)


def _worktree_list_output(workspace: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-c", "core.quotePath=false", "-C", str(workspace), "worktree", "list", "--porcelain"],
            capture_output=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            creationflags=_NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.decode("utf-8", errors="replace")


def _workspace_id(folder: Path) -> str | None:
    try:
        manifest = read_manifest(folder)
    except ValueError:
        return None
    return manifest.workspace_id if manifest else None


def _is_same_workspace(counterpart: Path, own_id: str | None) -> bool:
    if not is_workspace_shaped(counterpart):
        return True
    return own_id is not None and _workspace_id(counterpart) == own_id


def git_worktree_paths(workspace_root: str | Path) -> list[Path]:
    workspace = Path(workspace_root)
    if not workspace.is_dir():
        return []
    output = _worktree_list_output(workspace)
    if output is None:
        return []
    worktrees: list[Path] = []
    for block in output.split("\n\n"):
        lines = block.splitlines()
        path = next((line[len("worktree ") :] for line in lines if line.startswith("worktree ")), None)
        if path is None or "bare" in lines or path.startswith('"'):
            continue
        worktrees.append(Path(path))
    own_real_path = workspace.resolve()
    containing = [w for w in worktrees if own_real_path.is_relative_to(w.resolve())]
    if not containing:
        return []
    home = max(containing, key=lambda w: len(w.resolve().parts))
    subfolder = own_real_path.relative_to(home.resolve())
    own_folder = encode_workspace(workspace)
    own_id = _workspace_id(workspace)
    found: list[Path] = []
    for worktree in worktrees:
        if worktree == home:
            continue
        counterpart = worktree / subfolder
        if encode_workspace(counterpart) == own_folder or counterpart.resolve() == own_real_path:
            continue
        if not _is_same_workspace(counterpart, own_id):
            continue
        found.append(counterpart)
    return found


def list_session_files(workspace_root: str | Path) -> list[Path]:
    folders = [session_dir(workspace_root), *(session_dir(p) for p in git_worktree_paths(workspace_root))]
    copies: dict[str, list[Path]] = {}
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.jsonl"), key=lambda p: p.name):
            copies.setdefault(path.stem, []).append(path)
    return [found[0] if len(found) == 1 else max(found, key=_preference) for found in copies.values()]


def _preference(path: Path) -> tuple[bool, int]:
    try:
        modified = path.stat().st_mtime_ns
    except OSError:
        modified = -1
    return has_conversation(path), modified


def has_conversation(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '"type"' not in line:
                    continue
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue
                if isinstance(entry, dict) and entry.get("type") in CONVERSATION_TURN_TYPES:
                    return True
    except OSError:
        return True
    return False
