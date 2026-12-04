from __future__ import annotations

import json
import pathlib
import subprocess

import pytest

from scripts.dev import pre_pr_guards
from scripts.dev.pre_pr_guards import (
    FAILED,
    NOT_RUN,
    Check,
    Result,
    checkout,
    create_body,
    decide,
    docs_only,
    failed_ids,
    log_path,
    match,
    new_failures,
    run_check,
    web_tool_mismatch,
)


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
        "git push",
        "git push -u origin HEAD",
        "git -C /repo push --force-with-lease",
        "git push origin main:feature",
        "git status &&\ngit push",
        "git add x;\ngit push",
    ],
)
def test_push_and_pr_create_and_ready_are_matched(command):
    assert match(command)[0]


@pytest.mark.parametrize(
    "command",
    [
        "gh pr view 12",
        "gh pr merge 3 --auto",
        "gh pr checks 4",
        "echo gh pr create",
        'git commit -m "x; gh pr create"',
        "git push --dry-run",
        "git push -n origin x",
        "git push origin --delete feature",
        "git push origin :feature",
        "git pushed",
        "gh pr ready 12 --undo",
        "bash -c 'gh pr view 1'",
        "bash script.sh",
    ],
)
def test_other_commands_are_not_matched(command):
    assert not match(command)[0]


def test_the_skip_variable_in_the_command_is_reported():
    found = match("AGNES_SKIP_PRE_PR_GUARDS=1 git push")
    assert (found.trigger, found.skip) == ("git push", True)


def test_the_push_target_directory_and_source_are_resolved():
    found = match("cd ../wt && git -C sub push -u origin +feature:main")
    assert (found.directory, found.source, found.unresolved) == ("../wt/sub", "feature", "")
    assert match("cd $WT && git push").unresolved
    assert match("git push origin a b").unresolved
    assert match("git push origin HEAD:a feature:b").unresolved
    assert match("(cd ../other && git status) && git push").directory == ""


def test_a_push_chained_after_a_commit_is_refused_until_split(tmp_path):
    assert match("git add x && git commit -m y && git push").moves_head == "git commit"
    assert not match("git push && git commit -m y").moves_head
    root = _repo(tmp_path)
    code, message = decide({"tool_input": {"command": "git commit -am y && git push"}}, root, {})
    assert code == 2 and "separate" in message
    assert [r["outcome"] for r in _log(root)] == ["chained"]


def test_the_checked_tree_is_the_commit_not_the_working_tree(tmp_path):
    root = _repo(tmp_path)
    (root / "a.txt").write_text("uncommitted")
    head = pre_pr_guards._git(root, "rev-parse", "HEAD").strip()
    with checkout(root, head) as tree:
        assert tree != root and (tree / "a.txt").read_text() == "a"
    pre_pr_guards._git(root, "checkout", "a.txt")
    with checkout(root, head) as tree:
        assert tree == root


def _log(root):
    return [json.loads(line) for line in log_path(root).read_text().splitlines()]


def test_a_skip_is_allowed_through_with_a_warning_and_logged(tmp_path):
    root = _repo(tmp_path)
    code, message = decide({"tool_input": {"command": "gh pr ready"}}, root, {"AGNES_SKIP_PRE_PR_GUARDS": "1"})
    assert code == 0
    assert "AGNES_SKIP_PRE_PR_GUARDS" in message
    assert [(r["outcome"], r["trigger"], r["via"]) for r in _log(root)] == [("bypass", "gh pr ready", "environment")]


def test_a_failed_check_stops_the_push_and_is_logged(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    (root / "pyproject.toml").write_text("[tool.agnes.pre_push_gate]\ncheck_timeout_seconds = 5\n")
    monkeypatch.setattr(pre_pr_guards, "docs_only", lambda *args: False)
    monkeypatch.setattr(pre_pr_guards, "plan", lambda *args: ([], [Result("web precheck", NOT_RUN, reason="x")]))
    monkeypatch.setattr(
        pre_pr_guards, "run_all", lambda *args: [Result("ruff", FAILED, 0.4, "F821", "a.py:1 F821", "ruff check .")]
    )
    code, message = decide({"tool_input": {"command": "git push"}}, root, {})
    assert code == 2
    assert "a.py:1 F821" in message and "rerun with `ruff check .`" in message and "web precheck NOT RUN" in message
    [record] = _log(root)
    assert record["outcome"] == "stopped"
    assert [(c["name"], c["status"]) for c in record["checks"]] == [("ruff", FAILED), ("web precheck", NOT_RUN)]


def test_a_check_over_its_time_limit_is_stopped_and_not_run(tmp_path):
    result = run_check(Check("slow", ["sleep", "30"]), tmp_path, 0.2)
    assert result.status == NOT_RUN
    assert "limit" in result.reason


def test_web_precheck_needs_the_tool_versions_the_branch_pins(tmp_path):
    (tmp_path / "web").mkdir()
    lock = "".join(f"      {tool}:\n        specifier: 1.2.0\n        version: 1.2.0\n" for tool in ("oxfmt", "oxlint"))
    (tmp_path / "web" / "pnpm-lock.yaml").write_text(lock)
    for tool, version in (("oxfmt", "1.2.0"), ("oxlint", "1.1.0")):
        (tmp_path / "web" / "node_modules" / tool).mkdir(parents=True)
        (tmp_path / "web" / "node_modules" / tool / "package.json").write_text(json.dumps({"version": version}))
    assert "oxlint 1.1.0, the branch pins 1.2.0" in web_tool_mismatch(tmp_path)
    (tmp_path / "web" / "node_modules" / "oxlint" / "package.json").write_text(json.dumps({"version": "1.2.0"}))
    assert web_tool_mismatch(tmp_path) is None


def test_an_unrelated_command_is_never_blocked(tmp_path):
    assert decide({"tool_input": {"command": "gh pr view 1"}}, tmp_path, {}) == (0, "")


def _repo(tmp_path):
    for args in (["init", "-q"], ["config", "user.email", "t@example.com"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True)
    (tmp_path / "a.txt").write_text("a")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "x"], check=True)
    return tmp_path


def test_a_markdown_file_read_at_runtime_is_not_documentation_only(monkeypatch, tmp_path):
    paths = ["docs/api-reference.md"]
    monkeypatch.setattr("scripts.ci.ci_scope.runtime_consumer", lambda repo, paths: ("docs/api-reference.md", "x.py"))
    assert not docs_only(tmp_path, paths)
    monkeypatch.setattr("scripts.ci.ci_scope.runtime_consumer", lambda repo, paths: None)
    assert docs_only(tmp_path, paths)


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


@pytest.mark.parametrize(
    ("command", "body"),
    [
        ("gh pr create --title x --body 'On abc1234 it showed y'", "On abc1234 it showed y"),
        ("gh pr create --body \"$(cat <<'EOF'\n## Validation\n\nran it\nEOF\n)\"", "## Validation\n\nran it"),
        ('gh pr create --body "$BODY"', None),
        ("gh pr create --fill", None),
        ("gh pr create --head $(git branch --show-current) --body 'ran it'", "ran it"),
        ("gh pr create --body 'On abc1234 `agnes ask` printed $5'", "On abc1234 `agnes ask` printed $5"),
        ("gh pr create --body-file body.md", "from a file"),
    ],
)
def test_the_description_is_read_from_the_create_command(tmp_path, command, body):
    (tmp_path / "body.md").write_text("from a file")
    assert create_body(match(command).args, tmp_path, command)[0] == body
