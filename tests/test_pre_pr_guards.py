from __future__ import annotations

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
