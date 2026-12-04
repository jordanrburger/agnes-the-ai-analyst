"""Behavior tests for scripts/post-edit-quality.sh (PostToolUse quality hook).

Drives the script as a subprocess with a hook-style JSON payload on stdin and
asserts: non-.py paths pass through, a missing path is a no-op, a fixable .py
file is reformatted + passes, and an unfixable .py file blocks (exit != 0).
ruff-dependent cases skip when ruff is not on PATH (e.g. minimal CI images).

The tool-resolution cases build a throwaway git repo with a linked worktree and
a sealed PATH, so they prove which ruff the hook reaches (the project's venv,
the main checkout's venv, or none) without depending on the host's tools.
"""

from __future__ import annotations

import importlib.util
import json
import os
import pathlib
import shutil
import subprocess

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
HOOK = REPO_ROOT / "scripts" / "post-edit-quality.sh"
RUFF = shutil.which("ruff")
# Absolute, so the hook still starts when a test seals PATH down to a few tools.
BASH = shutil.which("bash") or "/bin/bash"


def run_hook(
    payload: str, env: dict[str, str] | None = None, cwd: pathlib.Path = REPO_ROOT
) -> subprocess.CompletedProcess:
    if env is None:
        # The suite may itself run inside a Claude Code session; an inherited
        # CLAUDE_PROJECT_DIR would scope the hook away from tmp_path files.
        env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    return subprocess.run(
        [BASH, str(HOOK)],
        input=payload,
        text=True,
        capture_output=True,
        cwd=str(cwd),
        env=env,
        check=False,
    )


def run_hook_for(
    file_path: str, env: dict[str, str] | None = None, cwd: pathlib.Path = REPO_ROOT
) -> subprocess.CompletedProcess:
    return run_hook(json.dumps({"tool_input": {"file_path": file_path}}), env, cwd)


def test_missing_file_path_is_noop():
    result = run_hook('{"tool_input":{}}')
    assert result.returncode == 0, result.stderr


def test_non_python_file_passes_through(tmp_path):
    f = tmp_path / "note.md"
    f.write_text("# hi\n", encoding="utf-8")
    result = run_hook_for(str(f))
    assert result.returncode == 0, result.stderr
    assert f.read_text(encoding="utf-8") == "# hi\n"


@pytest.mark.skipif(RUFF is None, reason="ruff not on PATH")
def test_fixable_python_file_is_formatted_and_passes(tmp_path):
    f = tmp_path / "messy.py"
    f.write_text("x=1\n", encoding="utf-8")
    result = run_hook_for(str(f))
    assert result.returncode == 0, result.stderr
    assert f.read_text(encoding="utf-8") == "x = 1\n"


@pytest.mark.skipif(RUFF is None, reason="ruff not on PATH")
def test_unfixable_python_file_blocks(tmp_path):
    f = tmp_path / "broken.py"
    f.write_text("def broken(:\n    pass\n", encoding="utf-8")  # E999 syntax error
    result = run_hook_for(str(f))
    assert result.returncode != 0


def test_settings_wires_post_edit_hook():
    settings = REPO_ROOT / ".claude" / "settings.json"
    assert settings.exists(), ".claude/settings.json must exist"
    data = json.loads(settings.read_text(encoding="utf-8"))
    entries = data.get("hooks", {}).get("PostToolUse", [])
    assert entries, "PostToolUse hooks must be configured"
    commands = [h.get("command", "") for entry in entries for h in entry.get("hooks", [])]
    assert any("post-edit-quality.sh" in c for c in commands), (
        "a PostToolUse hook must invoke scripts/post-edit-quality.sh"
    )
    matchers = [entry.get("matcher", "") for entry in entries]
    assert any("Edit" in m for m in matchers), "matcher must cover Edit"


# --- tool resolution: project scope, worktree fallback, missing ruff --------

# The only commands the hook needs besides ruff/mypy/uv. A PATH holding just
# these makes "no ruff anywhere" true regardless of what the host has installed.
_SEALED_TOOLS = ("python3", "git", "dirname", "basename", "head", "tail", "cat")


def _git(cwd: pathlib.Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=str(cwd),
        check=True,
        capture_output=True,
    )


def _sealed_env(tmp_path: pathlib.Path, project_dir: pathlib.Path) -> dict[str, str]:
    bin_dir = tmp_path / "sealed-bin"
    bin_dir.mkdir(exist_ok=True)
    for name in _SEALED_TOOLS:
        real = shutil.which(name)
        assert real, f"{name} must be on PATH for this test"
        link = bin_dir / name
        if not link.exists():
            link.symlink_to(real)
    return {
        "PATH": str(bin_dir),
        "HOME": str(tmp_path),
        "CLAUDE_PROJECT_DIR": str(project_dir),
    }


def _fake_ruff(path: pathlib.Path, log: pathlib.Path, check_exit: int = 0, format_exit: int = 0) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        f'echo "$@" >> "{log}"\n'
        f'if [ "$1" = check ]; then exit {check_exit}; fi\n'
        f'if [ "$1" = format ]; then exit {format_exit}; fi\n'
        "exit 0\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


@pytest.fixture
def repo_with_worktree(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A main checkout plus a linked worktree that has no .venv of its own."""
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q")
    (main / "README.md").write_text("x\n", encoding="utf-8")
    _git(main, "add", "README.md")
    _git(main, "commit", "-q", "-m", "init")
    worktree = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", str(worktree), "-b", "side")
    return main, worktree


def test_file_outside_project_is_ignored(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    outside = tmp_path / "scratch.py"
    outside.write_text("def broken(:\n", encoding="utf-8")
    result = run_hook_for(str(outside), _sealed_env(tmp_path, project), cwd=project)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def test_worktree_without_venv_uses_main_checkout_ruff(tmp_path, repo_with_worktree):
    main, worktree = repo_with_worktree
    log = tmp_path / "ruff.log"
    _fake_ruff(main / ".venv" / "bin" / "ruff", log)
    target = worktree / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    result = run_hook_for(str(target), _sealed_env(tmp_path, worktree), cwd=worktree)
    assert result.returncode == 0, result.stderr
    calls = log.read_text(encoding="utf-8").splitlines()
    assert any(c.startswith("check --fix") and c.endswith("mod.py") for c in calls)
    assert any(c.startswith("format") for c in calls)


def test_no_ruff_anywhere_blocks_with_not_available(tmp_path, repo_with_worktree):
    _, worktree = repo_with_worktree
    target = worktree / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    result = run_hook_for(str(target), _sealed_env(tmp_path, worktree), cwd=worktree)
    assert result.returncode == 2
    assert "ruff not available" in result.stderr
    assert "found unresolved issues" not in result.stderr


def test_ruff_reporting_issues_blocks(tmp_path, repo_with_worktree):
    _, worktree = repo_with_worktree
    log = tmp_path / "ruff.log"
    _fake_ruff(worktree / ".venv" / "bin" / "ruff", log, check_exit=1)
    target = worktree / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    result = run_hook_for(str(target), _sealed_env(tmp_path, worktree), cwd=worktree)
    assert result.returncode == 2
    assert "ruff found unresolved issues" in result.stderr


def test_ruff_format_failure_blocks(tmp_path, repo_with_worktree):
    _, worktree = repo_with_worktree
    log = tmp_path / "ruff.log"
    _fake_ruff(worktree / ".venv" / "bin" / "ruff", log, format_exit=2)
    target = worktree / "mod.py"
    target.write_text("x = 1\n", encoding="utf-8")
    result = run_hook_for(str(target), _sealed_env(tmp_path, worktree), cwd=worktree)
    assert result.returncode == 2
    assert "ruff format failed" in result.stderr


@pytest.mark.parametrize(
    ("node_major", "oxfmt_exit", "hook_exit", "called"),
    [(24, 0, 0, True), (24, 2, 2, True), (16, 0, 0, False)],
)
def test_web_file_is_formatted_by_pinned_oxfmt(tmp_path, repo_with_worktree, node_major, oxfmt_exit, hook_exit, called):
    _, worktree = repo_with_worktree
    log = tmp_path / "oxfmt.log"
    oxfmt = worktree / "web" / "node_modules" / ".bin" / "oxfmt"
    oxfmt.parent.mkdir(parents=True)
    oxfmt.write_text(f'#!/bin/sh\necho "$PWD $@" >> "{log}"\nexit {oxfmt_exit}\n', encoding="utf-8")
    oxfmt.chmod(0o755)
    (worktree / "web" / "package.json").write_text('{"engines": {"node": ">=22"}}\n', encoding="utf-8")
    target = worktree / "web" / "src" / "theme.css"
    target.parent.mkdir(parents=True)
    target.write_text("a{color:red}\n", encoding="utf-8")
    env = _sealed_env(tmp_path, worktree)
    node = tmp_path / "sealed-bin" / "node"
    node.write_text(f"#!/bin/sh\necho {node_major}\n", encoding="utf-8")
    node.chmod(0o755)
    result = run_hook_for(str(target), env, cwd=worktree)
    assert result.returncode == hook_exit, result.stderr
    if called:
        web_dir = os.path.realpath(worktree / "web")
        assert log.read_text(encoding="utf-8").split() == [web_dir, "--no-error-on-unmatched-pattern", "src/theme.css"]
    else:
        assert not log.exists()
        assert "node >= 22 not found" in result.stderr


def _web_typecheck_module():
    spec = importlib.util.spec_from_file_location("web_typecheck", REPO_ROOT / "scripts" / "dev" / "web_typecheck.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_web_toolchain(tmp_path, worktree, tsc_output: str, tsc_exit: int) -> pathlib.Path:
    log = tmp_path / "tsc.log"
    bins = worktree / "web" / "node_modules" / ".bin"
    bins.mkdir(parents=True)
    for name, body in (
        ("tsr", "exit 0\n"),
        ("tsc", f'echo "$@" >> "{log}"\nprintf \'%s\\n\' "{tsc_output}"\nexit {tsc_exit}\n'),
        ("eslint", "exit 0\n"),
        ("oxlint", "exit 0\n"),
        ("oxfmt", "exit 0\n"),
    ):
        (bins / name).write_text(f"#!/bin/sh\n{body}", encoding="utf-8")
        (bins / name).chmod(0o755)
    (worktree / "web" / "package.json").write_text('{"engines": {"node": ">=22"}}\n', encoding="utf-8")
    node = tmp_path / "sealed-bin" / "node"
    node.write_text("#!/bin/sh\necho 24\n", encoding="utf-8")
    node.chmod(0o755)
    return log


@pytest.mark.parametrize(
    ("tsc_output", "tsc_exit", "reported", "still_pending"),
    [
        ("src/a.ts(1,7): error TS2322: Type 'string' is not assignable to type 'number'.", 2, "1 type error", False),
        ("Killed: 9", 137, "did not run", True),
    ],
)
def test_ts_edit_defers_tsc_to_the_stop_hook(
    tmp_path, repo_with_worktree, monkeypatch, tsc_output, tsc_exit, reported, still_pending
):
    _, worktree = repo_with_worktree
    env = _sealed_env(tmp_path, worktree)
    log = _fake_web_toolchain(tmp_path, worktree, tsc_output, tsc_exit)
    target = worktree / "web" / "src" / "a.ts"
    target.parent.mkdir(parents=True)
    target.write_text("export const a: number = 'x'\n", encoding="utf-8")
    assert run_hook_for(str(target), env, cwd=worktree).returncode == 0
    assert not log.exists()
    monkeypatch.setenv("PATH", env["PATH"])
    web_typecheck = _web_typecheck_module()
    message = web_typecheck.stop(worktree)
    assert reported in message
    assert web_typecheck.state_paths(web_typecheck.run_process, worktree).pending.exists() is still_pending


def test_stop_typecheck_runs_once_per_change_and_never_without_a_ts_edit(tmp_path, repo_with_worktree, monkeypatch):
    _, worktree = repo_with_worktree
    env = _sealed_env(tmp_path, worktree)
    log = _fake_web_toolchain(tmp_path, worktree, "", 0)
    monkeypatch.setenv("PATH", env["PATH"])
    web_typecheck = _web_typecheck_module()
    assert web_typecheck.stop(worktree) is None
    target = worktree / "web" / "src" / "a.ts"
    target.parent.mkdir(parents=True)
    target.write_text("export const a = 1\n", encoding="utf-8")
    run_hook_for(str(target), env, cwd=worktree)
    assert "clean" in web_typecheck.stop(worktree)
    run_hook_for(str(target), env, cwd=worktree)
    assert web_typecheck.stop(worktree) is None
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1


def test_stop_typecheck_sees_a_new_file_whose_name_has_a_space(tmp_path, repo_with_worktree, monkeypatch):
    _, worktree = repo_with_worktree
    env = _sealed_env(tmp_path, worktree)
    log = _fake_web_toolchain(tmp_path, worktree, "", 0)
    monkeypatch.setenv("PATH", env["PATH"])
    web_typecheck = _web_typecheck_module()
    target = worktree / "web" / "src" / "Status badge.tsx"
    target.parent.mkdir(parents=True)
    target.write_text("export const a = 1\n", encoding="utf-8")
    run_hook_for(str(target), env, cwd=worktree)
    assert "clean" in web_typecheck.stop(worktree)
    target.write_text("export const a: number = 'x'\n", encoding="utf-8")
    run_hook_for(str(target), env, cwd=worktree)
    web_typecheck.stop(worktree)
    assert len(log.read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.parametrize(("parent", "checked"), [("worktree", False), ("main", True)])
def test_subagent_stop_typechecks_only_a_subagent_in_its_own_checkout(
    tmp_path, repo_with_worktree, monkeypatch, parent, checked
):
    main, worktree = repo_with_worktree
    env = _sealed_env(tmp_path, worktree)
    log = _fake_web_toolchain(tmp_path, worktree, "", 0)
    monkeypatch.setenv("PATH", env["PATH"])
    web_typecheck = _web_typecheck_module()
    target = worktree / "web" / "src" / "a.ts"
    target.parent.mkdir(parents=True)
    target.write_text("export const a = 1\n", encoding="utf-8")
    run_hook_for(str(target), env, cwd=worktree)
    project_dir = str(worktree if parent == "worktree" else main)
    output = web_typecheck.stop_output({"cwd": str(worktree)}, "subagent-stop", project_dir)
    assert bool(output) is checked
    assert log.exists() is checked
    assert web_typecheck.state_paths(web_typecheck.run_process, worktree).pending.exists() is not checked
