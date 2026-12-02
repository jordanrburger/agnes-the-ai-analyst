from __future__ import annotations

import importlib.util
import json
import pathlib
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parent.parent / "scripts" / "dev" / "prototype_mode.py"
_spec = importlib.util.spec_from_file_location("prototype_mode", SCRIPT)
assert _spec and _spec.loader
prototype_mode = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(prototype_mode)


def _git(cwd: pathlib.Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def clone(tmp_path: pathlib.Path) -> pathlib.Path:
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    repo = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(origin), str(repo))
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "Tester")
    (repo / "README.md").write_text("base\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "push", "-q", "-u", "origin", "main")
    _git(repo, "remote", "set-head", "origin", "main")
    return repo


def test_work_in_progress_stays_on_its_branch_and_the_prototype_branches_from_it(clone):
    _git(clone, "switch", "-qc", "feature/exports")
    (clone / "README.md").write_text("base\nunfinished\n")
    (clone / "new.txt").write_text("untracked\n")
    code, lines = prototype_mode.enter(str(clone), "Inbox z klávesnice")
    assert code == 0
    assert _git(clone, "branch", "--show-current") == "proto/inbox-z-klavesnice"
    assert _git(clone, "status", "--porcelain") == ""
    assert _git(clone, "show", "feature/exports:new.txt") == "untracked"
    assert _git(clone, "rev-parse", "feature/exports") == _git(clone, "rev-parse", "HEAD")
    told = [line for line in lines if line.startswith("tell the person:")]
    assert len(told) == 1 and "feature/exports" not in told[0] and "proto/" not in told[0]
    _git(clone, "switch", "-q", "feature/exports")
    _, again = prototype_mode.enter(str(clone), "second idea")
    assert not any(line.startswith("tell the person:") for line in again)


def test_an_empty_worktree_branch_is_renamed_but_a_pushed_one_is_not(clone, tmp_path):
    empty = tmp_path / "wt-empty"
    _git(clone, "worktree", "add", "-q", "-b", "worktree-otter", str(empty), "origin/main")
    prototype_mode.enter(str(empty), "agent count")
    assert _git(empty, "branch", "--show-current") == "proto/agent-count"
    assert "worktree-otter" not in _git(clone, "branch", "--format=%(refname:short)").split()

    pushed = tmp_path / "wt-pushed"
    _git(clone, "worktree", "add", "-q", "-b", "worktree-fox", str(pushed), "origin/main")
    _git(pushed, "push", "-q", "-u", "origin", "worktree-fox")
    prototype_mode.enter(str(pushed), "agent count")
    assert _git(pushed, "branch", "--show-current") == "proto/agent-count-2"
    assert "worktree-fox" in _git(clone, "branch", "--format=%(refname:short)").split()


def test_on_a_proto_branch_nothing_is_created_and_the_hook_reminds(clone):
    _git(clone, "switch", "-qc", "proto/siren")
    before = _git(clone, "branch", "--format=%(refname:short)")
    prototype_mode.enter(str(clone), "something else")
    assert _git(clone, "branch", "--format=%(refname:short)") == before
    output = json.loads(prototype_mode.hook_output("prompt", {"cwd": str(clone)}))
    assert "proto/siren" in output["hookSpecificOutput"]["additionalContext"]


def test_the_remembered_answer_is_shared_by_worktrees_and_production_silences_the_hook(clone, tmp_path, monkeypatch):
    other = tmp_path / "wt-other"
    _git(clone, "worktree", "add", "-q", "-b", "other", str(other))
    assert "ask once" in prototype_mode.context_for("prompt", str(other))
    common = pathlib.Path(_git(clone, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    prototype_mode.write_answer(common, "production")
    assert prototype_mode.context_for("prompt", str(other)) is None
    assert _git(clone, "status", "--porcelain") == ""
    prototype_mode.write_answer(common, None)
    prototype_mode.enter(str(other), "one idea")
    monkeypatch.chdir(other)
    assert prototype_mode.main(["prototype_mode.py", "remember", "prototype"]) == 0
    assert prototype_mode.read_answer(common) is None


def test_uncommitted_work_on_main_goes_to_the_prototype_branch_and_main_stays(clone):
    main_before = _git(clone, "rev-parse", "main")
    (clone / "README.md").write_text("base\ndirty\n")
    _, lines = prototype_mode.enter(str(clone), "siren")
    assert _git(clone, "rev-parse", "main") == main_before
    assert _git(clone, "branch", "--show-current") == "proto/siren"
    assert _git(clone, "show", "proto/siren:README.md") == "base\ndirty"
    assert any(line.startswith("tell the person:") for line in lines)
