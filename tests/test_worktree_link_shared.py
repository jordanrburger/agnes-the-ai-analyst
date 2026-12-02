"""Behavior tests for scripts/dev/worktree-link-shared.sh and its SessionStart hook."""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
LINK_SCRIPT = REPO_ROOT / "scripts" / "dev" / "worktree-link-shared.sh"
SETTINGS = REPO_ROOT / ".claude" / "settings.json"
SHARED = (".env", "user", "data")


def _git(cwd: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
    )


def _link(worktree: pathlib.Path, path: str | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, "PATH": path} if path else None
    return subprocess.run(
        ["bash", str(LINK_SCRIPT), str(worktree)],
        text=True,
        capture_output=True,
        check=False,
        env=env,
    )


def _fake_uv(tmp_path: pathlib.Path) -> str:
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text('#!/bin/bash\nmkdir -p .venv/bin && echo "$@" > .venv/bin/python\n', encoding="utf-8")
    uv.chmod(0o755)
    return f"{bin_dir}:{_path_without_uv(tmp_path)}"


def _path_without_uv(tmp_path: pathlib.Path) -> str:
    bin_dir = tmp_path / "tools"
    bin_dir.mkdir(exist_ok=True)
    for tool in ("bash", "git", "dirname", "basename", "readlink", "ln", "rm", "touch", "env", "mkdir"):
        found = shutil.which(tool)
        assert found, tool
        link = bin_dir / tool
        if not link.exists():
            link.symlink_to(found)
    return str(bin_dir)


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """Main checkout holding all four shared targets + a bare linked worktree."""
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q")
    (main / "README.md").write_text("x\n", encoding="utf-8")
    _git(main, "add", "README.md")
    _git(main, "commit", "-q", "-m", "init")
    (main / ".venv" / "bin").mkdir(parents=True)
    (main / "user").mkdir()
    (main / "data").mkdir()
    (main / ".env").write_text("A=1\n", encoding="utf-8")
    worktree = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", str(worktree), "-b", "side")
    return main.resolve(), worktree


def _session_start_command() -> str:
    data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    commands = [
        h["command"]
        for entry in data["hooks"]["SessionStart"]
        for h in entry["hooks"]
        if "worktree-link-shared.sh" in h.get("command", "")
    ]
    assert len(commands) == 1, "one SessionStart hook must run worktree-link-shared.sh"
    return commands[0]


def _run_session_start(project_dir: pathlib.Path) -> subprocess.CompletedProcess:
    # The hook references the script via $CLAUDE_PROJECT_DIR; point it at this
    # repo's copy so the throwaway repos need no scripts/ tree of their own.
    command = _session_start_command().replace(
        '"$CLAUDE_PROJECT_DIR/scripts/dev/worktree-link-shared.sh"', f'"{LINK_SCRIPT}"'
    )
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project_dir)}
    return subprocess.run(["bash", "-c", command], env=env, text=True, capture_output=True, check=False)


def test_links_every_missing_target(repo):
    main, worktree = repo
    result = _link(worktree)
    assert result.returncode == 0, result.stderr
    for name in SHARED:
        link = worktree / name
        assert link.is_symlink(), name
        assert pathlib.Path(os.readlink(link)) == main / name
    assert not (worktree / ".venv").is_symlink()


def test_replaces_a_link_to_the_main_venv_with_an_own_synced_venv(repo, tmp_path):
    main, worktree = repo
    (worktree / "uv.lock").write_text("", encoding="utf-8")
    (worktree / ".venv").symlink_to(main / ".venv")
    result = _link(worktree, _fake_uv(tmp_path))
    assert result.returncode == 0, result.stderr
    assert not (worktree / ".venv").is_symlink()
    assert "sync --frozen" in (worktree / ".venv" / "bin" / "python").read_text(encoding="utf-8")
    assert (main / ".venv" / "bin").is_dir()


def test_keeps_the_main_venv_link_without_uv(repo, tmp_path):
    main, worktree = repo
    (worktree / "uv.lock").write_text("", encoding="utf-8")
    (worktree / ".venv").symlink_to(main / ".venv")
    result = _link(worktree, _path_without_uv(tmp_path))
    assert result.returncode == 0, result.stderr
    assert (worktree / ".venv").is_symlink()


def test_is_idempotent(repo):
    _, worktree = repo
    assert _link(worktree).returncode == 0
    second = _link(worktree)
    assert second.returncode == 0, second.stderr
    assert "linked" not in second.stdout


def test_never_clobbers_a_real_venv_or_file(repo):
    _, worktree = repo
    (worktree / ".venv").mkdir()
    marker = worktree / ".venv" / "own"
    marker.write_text("mine\n", encoding="utf-8")
    (worktree / ".env").write_text("B=2\n", encoding="utf-8")
    result = _link(worktree)
    assert result.returncode == 0, result.stderr
    assert not (worktree / ".venv").is_symlink()
    assert marker.read_text(encoding="utf-8") == "mine\n"
    assert not (worktree / ".env").is_symlink()
    assert (worktree / ".env").read_text(encoding="utf-8") == "B=2\n"
    assert (worktree / "user").is_symlink()


def test_skips_targets_the_main_checkout_lacks(repo):
    main, worktree = repo
    (main / ".env").unlink()
    assert _link(worktree).returncode == 0
    assert not (worktree / ".env").exists()
    assert not (worktree / ".env").is_symlink()


def test_is_noop_in_main_checkout(repo):
    main, _ = repo
    (main / "data").rmdir()
    result = _link(main)
    assert result.returncode == 0, result.stderr
    assert not (main / "data").exists()
    assert not (main / "data").is_symlink()


def test_session_start_hook_never_links_the_venv(repo):
    _, worktree = repo
    result = _run_session_start(worktree)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert not (worktree / ".venv").is_symlink()


def test_session_start_hook_links_rest_when_worktree_has_own_venv(repo):
    # A worktree with its own (or a stub) .venv must still get .env/user/data.
    _, worktree = repo
    (worktree / ".venv").mkdir()
    result = _run_session_start(worktree)
    assert result.returncode == 0, result.stderr
    assert not (worktree / ".venv").is_symlink()
    for name in (".env", "user", "data"):
        assert (worktree / name).is_symlink(), name


def test_session_start_hook_noops_in_main_checkout(repo):
    main, _ = repo
    # With missing targets in the main checkout, the script itself must refuse
    # to link the checkout to itself.
    (main / ".venv" / "bin").rmdir()
    (main / ".venv").rmdir()
    before = sorted(p.name for p in main.iterdir())
    result = _run_session_start(main)
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
    assert sorted(p.name for p in main.iterdir()) == before


def test_session_start_hook_never_fails(tmp_path):
    # Not a git repo at all: the script errors, the hook still exits 0.
    result = _run_session_start(tmp_path)
    assert result.returncode == 0
