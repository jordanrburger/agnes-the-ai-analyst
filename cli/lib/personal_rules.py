from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from src.memory_rules import USER_NOTES_FILENAME, USER_NOTES_HEADER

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


def _git_answer(args: list[str], rules_dir: Path) -> bool:
    result = run_git(args, rules_dir)
    if result.returncode not in (0, 1):
        raise PersonalRulesRefused(f"git could not check {rules_dir}: {result.stderr.strip() or result.returncode}")
    return result.returncode == 0


def _tracked(rules_dir: Path, name: str) -> bool:
    return _git_answer(["ls-files", "--error-unmatch", "--", name], rules_dir)


def _ignored(rules_dir: Path, name: str) -> bool:
    return _git_answer(["check-ignore", "-q", "--", name], rules_dir)


def _ensure_ignore_line(rules_dir: Path) -> None:
    ignore = rules_dir / ".gitignore"
    if ignore.is_symlink():
        raise PersonalRulesRefused(f"{ignore} is a symlink; the notes file was not written")
    lines = ignore.read_text(encoding="utf-8").splitlines() if ignore.exists() else []
    if RULES_IGNORE_LINE in (line.strip() for line in lines):
        return
    ignore.write_text("\n".join([*lines, RULES_IGNORE_LINE]) + "\n", encoding="utf-8")


def _written_by_agnes(target: Path) -> bool:
    try:
        with target.open(encoding="utf-8") as handle:
            return handle.read(len(USER_NOTES_HEADER)) == USER_NOTES_HEADER
    except (OSError, UnicodeError):
        return False


def _remove_our_copy(target: Path) -> None:
    if target.exists() and _written_by_agnes(target):
        target.unlink()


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
    try:
        return _write_personal_rules(workspace, text)
    except (OSError, UnicodeError) as exc:
        raise PersonalRulesRefused(f"the notes file was not written: {exc}") from exc


def _write_personal_rules(workspace: Path, text: str | None) -> bool:
    if workspace.resolve() == Path.home().resolve():
        raise PersonalRulesRefused(
            "the workspace is your home directory, whose .claude/rules loads into every project; "
            "the notes file was not written"
        )
    rules_dir = workspace / ".claude" / "rules"
    target = rules_dir / USER_NOTES_FILENAME
    for path in (workspace / ".claude", rules_dir, target):
        if path.is_symlink():
            raise PersonalRulesRefused(f"{path} is a symlink; the notes file was not written")
    in_repository = _inside_repository(workspace.resolve())
    if text is None:
        if not target.exists():
            return False
        if not (in_repository and _tracked(rules_dir, USER_NOTES_FILENAME)):
            _remove_our_copy(target)
        return False
    rules_dir.mkdir(parents=True, exist_ok=True)
    if in_repository and _tracked(rules_dir, USER_NOTES_FILENAME):
        raise PersonalRulesRefused(
            f"{target} is tracked by git, so your notes would be committed; untrack it with "
            f"`git rm --cached {target}` and pull again"
        )
    if target.exists() and not _written_by_agnes(target):
        raise PersonalRulesRefused(f"{target} was not written by agnes pull; it was left as it is")
    _ensure_ignore_line(rules_dir)
    if in_repository and not _ignored(rules_dir, USER_NOTES_FILENAME):
        _remove_our_copy(target)
        raise PersonalRulesRefused(
            f"git does not ignore {target} (a .gitignore rule re-includes it), so your notes would be "
            "committed; the notes file was not written and an earlier copy Agnes wrote was removed"
        )
    _write_private(target, text)
    return True
