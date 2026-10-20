from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from src.memory_rules import USER_NOTES_FILENAME

RULES_IGNORE_LINE = USER_NOTES_FILENAME


class PersonalRulesRefused(Exception):
    pass


def run_git(args: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    git = shutil.which("git")
    if git is None:
        raise PersonalRulesRefused("git is not installed, so the notes file cannot be checked against .gitignore")
    return subprocess.run([git, *args], cwd=cwd, capture_output=True, text=True, timeout=30, check=False)


def _inside_repository(path: Path) -> bool:
    return any((parent / ".git").exists() for parent in (path, *path.parents))


def _tracked(rules_dir: Path, name: str) -> bool:
    return run_git(["ls-files", "--error-unmatch", "--", name], rules_dir).returncode == 0


def _ignored(rules_dir: Path, name: str) -> bool:
    return run_git(["check-ignore", "-q", "--", name], rules_dir).returncode == 0


def _ensure_ignore_line(rules_dir: Path) -> None:
    ignore = rules_dir / ".gitignore"
    if ignore.is_symlink():
        raise PersonalRulesRefused(f"{ignore} is a symlink; the notes file was not written")
    lines = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if RULES_IGNORE_LINE in (line.strip() for line in lines):
        return
    ignore.write_text("\n".join([*lines, RULES_IGNORE_LINE]) + "\n", encoding="utf-8")


def _write_private(target: Path, text: str) -> None:
    descriptor, staged = tempfile.mkstemp(dir=target.parent, prefix=".agnes_memory.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(staged, 0o600)
        os.replace(staged, target)
    finally:
        Path(staged).unlink(missing_ok=True)


def write_personal_rules(workspace: Path, text: str | None) -> bool:
    rules_dir = workspace / ".claude" / "rules"
    target = rules_dir / USER_NOTES_FILENAME
    if target.is_symlink():
        raise PersonalRulesRefused(f"{target} is a symlink; the notes file was not written")
    in_repository = _inside_repository(workspace.resolve())
    if text is None:
        if target.exists() and not (in_repository and _tracked(rules_dir, USER_NOTES_FILENAME)):
            target.unlink()
        return False
    rules_dir.mkdir(parents=True, exist_ok=True)
    if in_repository:
        if _tracked(rules_dir, USER_NOTES_FILENAME):
            raise PersonalRulesRefused(
                f"{target} is tracked by git, so your notes would be committed; untrack it with "
                f"`git rm --cached {target}` and pull again"
            )
        _ensure_ignore_line(rules_dir)
        if not _ignored(rules_dir, USER_NOTES_FILENAME):
            raise PersonalRulesRefused(
                f"git does not ignore {target} (a .gitignore rule re-includes it), so your notes would be "
                "committed; the notes file was not written"
            )
    _write_private(target, text)
    return True
