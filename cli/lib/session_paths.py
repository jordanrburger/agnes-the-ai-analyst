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

Scanned folders: the workspace-root folder, plus the folder of every git
worktree of the workspace's repository (``git worktree list``). Tools that run
each session in its own worktree, Claude Code's own
``<workspace>/.claude/worktrees/<name>`` included, keep their transcripts under
the worktree's path, never under the workspace's. Sessions started in plain
nested subfolders of the workspace (not worktrees) are intentionally **not**
uploaded.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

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


def git_worktree_paths(workspace_root: str | Path) -> list[Path]:
    """The workspace's counterpart in every other git worktree of its repository.

    When the workspace is a subfolder of its repository, the counterpart is the
    same subfolder in each worktree, never the worktree's root, so sessions
    started elsewhere in the repository are not picked up. Empty when git is
    missing or slower than the timeout, or when the workspace is not inside a
    repository. A bare repository is not a worktree and a path git had to
    quote (control characters) is skipped.
    """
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
    found: list[Path] = []
    for worktree in worktrees:
        if worktree == home:
            continue
        counterpart = worktree / subfolder
        if encode_workspace(counterpart) == own_folder or counterpart.resolve() == own_real_path:
            continue
        found.append(counterpart)
    return found


def list_session_files(workspace_root: str | Path) -> list[Path]:
    """Return the ``*.jsonl`` transcripts of the workspace and of its git worktrees.

    The workspace's own folder comes first, then one folder per worktree in
    ``git worktree list`` order; each folder is sorted by filename for a
    deterministic upload order. A session id found in more than one folder is
    returned once, from the first. Returns an empty list when no folder
    exists. Each file's stem is the Claude Code ``session_id`` (Claude Code
    names transcripts ``<session-id>.jsonl``).
    """
    folders = [session_dir(workspace_root), *(session_dir(p) for p in git_worktree_paths(workspace_root))]
    seen: set[str] = set()
    files: list[Path] = []
    for folder in folders:
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.jsonl"), key=lambda p: p.name):
            if path.stem not in seen:
                seen.add(path.stem)
                files.append(path)
    return files
