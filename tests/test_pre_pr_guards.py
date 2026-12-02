from __future__ import annotations

import pathlib
import subprocess

import pytest

from scripts.dev.pre_pr_guards import cache_key, decide, docs_only, failed_ids, match, new_failures


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --draft --title x",
        "gh pr ready 12",
        "cd /repo && gh pr create --fill",
        "GH_TOKEN=x gh pr ready",
        "git push && gh pr create",
        "gh -R org/repo pr create",
        "ls\ngh pr ready",
        "bash -lc 'gh pr create --fill'",
        'sh -c "cd x && gh pr ready"',
        "bash -c 'zsh -c \"gh pr create\"'",
        "eval 'gh pr create'",
        "bash -c",
    ],
)
def test_pr_create_and_ready_are_matched(command):
    assert match(command)[0]


@pytest.mark.parametrize(
    "command",
    [
        "gh pr view 12",
        "gh pr merge 3 --auto",
        "gh pr checks 4",
        "echo gh pr create",
        'git commit -m "x; gh pr create"',
        "git push",
        "gh pr ready 12 --undo",
        "bash -c 'gh pr view 1'",
        "bash script.sh",
    ],
)
def test_other_commands_are_not_matched(command):
    assert not match(command)[0]


def test_the_skip_variable_in_the_command_is_reported():
    assert match("AGNES_SKIP_PRE_PR_GUARDS=1 gh pr create") == (True, True)


def test_a_skip_is_allowed_through_with_a_warning(tmp_path):
    code, message = decide({"tool_input": {"command": "gh pr ready"}}, tmp_path, {"AGNES_SKIP_PRE_PR_GUARDS": "1"})
    assert code == 0
    assert "AGNES_SKIP_PRE_PR_GUARDS" in message


def test_an_unrelated_command_is_never_blocked(tmp_path):
    assert decide({"tool_input": {"command": "gh pr view 1"}}, tmp_path, {}) == (0, "")


def _repo(tmp_path):
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True)
    (tmp_path / "a.txt").write_text("a")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "x"], check=True)
    return tmp_path


def test_the_pass_cache_key_changes_with_an_untracked_file(tmp_path):
    root = _repo(tmp_path)
    clean = cache_key(root)
    (root / "new.py").write_text("one")
    first = cache_key(root)
    (root / "new.py").write_text("two")
    assert len({clean, first, cache_key(root)}) == 3


def test_a_markdown_file_read_at_runtime_is_not_documentation_only(monkeypatch, tmp_path):
    monkeypatch.setattr("scripts.dev.impacted_tests.changed_paths", lambda repo, base: ["docs/api-reference.md"])
    monkeypatch.setattr("scripts.ci.ci_scope.runtime_consumer", lambda repo, paths: ("docs/api-reference.md", "x.py"))
    assert not docs_only(tmp_path)
    monkeypatch.setattr("scripts.ci.ci_scope.runtime_consumer", lambda repo, paths: None)
    assert docs_only(tmp_path)


def test_only_failures_absent_from_the_base_block():
    failed = ["tests/a.py::test_one", "tests/b.py::test_two"]
    assert new_failures(failed, ["tests/a.py::test_one"]) == (["tests/b.py::test_two"], ["tests/a.py::test_one"])
    assert new_failures(failed, failed) == ([], failed)


def test_failed_ids_reads_the_pytest_short_summary():
    output = "FAILED tests/a.py::test_one[x y] - assert 1 == 2\nERROR tests/b.py::test_two\n3 failed"
    assert failed_ids(output) == ["tests/a.py::test_one[x y]", "tests/b.py::test_two"]


def test_a_release_of_another_branch_repository_or_checkout_is_refused(tmp_path, monkeypatch):
    from scripts.dev import pre_pr_guards

    _repo(tmp_path)
    pre_pr_guards._git(tmp_path, "remote", "add", "origin", "https://github.com/org/agnes.git")
    pre_pr_guards._git(tmp_path, "checkout", "-qb", "feature/clean")
    url = "https://github.com/org/agnes/pull/14"
    heads = {
        "12": ("feature/ui", "org/agnes"),
        "13": ("feature/clean", "fork/agnes"),
        url: ("feature/clean", "org/agnes"),
    }

    def head_of(root, target, repo=None):
        branch, owner = heads.get(target, (target, None))
        return pre_pr_guards.PrHead(branch, owner)

    monkeypatch.setattr(pre_pr_guards, "pr_head", head_of)
    assert not pre_pr_guards.readies("gh pr merge 12 --disable-auto")
    assert pre_pr_guards.readies("gh pr view 12 &&\ngh pr ready 12")
    assert pre_pr_guards.readies("gh pr view 12 ;\n\ngh pr ready 12")
    other = tmp_path.parent / f"{tmp_path.name}-ui"
    pre_pr_guards._git(tmp_path, "worktree", "add", "-q", "-b", "feature/ui", str(other))
    for command in (
        "gh pr ready 12",
        "gh pr ready 13",
        "gh pr create --head fork:feature/clean --title x",
        "bash -c 'gh pr merge 12'",
        "gh -R org/other pr ready feature/clean",
        f"cd {other} && gh pr ready 12",
    ):
        code, message = pre_pr_guards.ui_flow_check(command, tmp_path)
        assert code == 2 and "[wrong-checkout]" in message, command
    assert pre_pr_guards.ui_flow_check("gh pr ready feature/clean", tmp_path)[0] == 0
    assert pre_pr_guards.ui_flow_check(f"gh pr ready {url}", tmp_path)[0] == 0
    monkeypatch.setattr(pre_pr_guards, "pr_head", lambda root, target, repo=None: None)
    assert "[target-unknown]" in pre_pr_guards.ui_flow_check("gh pr ready 99", tmp_path)[1]


def test_codex_runs_the_release_checks_before_a_shell_command(tmp_path, monkeypatch):
    import json

    from scripts import codex_hook
    from scripts.dev import pre_pr_guards

    _repo(tmp_path)
    pre_pr_guards._git(tmp_path, "checkout", "-qb", "proto/demo")
    payload = {"cwd": str(tmp_path), "tool_name": "Bash", "tool_input": {"command": "gh pr ready"}}
    monkeypatch.setattr(
        codex_hook,
        "PR_GUARDS_SCRIPT",
        str(pathlib.Path(__file__).resolve().parents[1] / "scripts/dev/pre_pr_guards.py"),
    )
    denied = json.loads(codex_hook.pr_release_gate(str(tmp_path), payload))
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert codex_hook.pr_release_gate(str(tmp_path), {**payload, "tool_input": {"command": "gh pr view"}}) == ""
