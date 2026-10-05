from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.ci.ci_scope import ALWAYS_RUN, DOCS, FULL, decide, is_markdown_only_path, main, string_literals


def _git(repo_dir: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo_dir), *args], capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"git {args} failed: {result.stderr}"
    return result.stdout.strip()


def _commit(repo_dir: Path, paths: dict[str, str], message: str) -> str:
    for relative_path, content in paths.items():
        full_path = repo_dir / relative_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content)
        _git(repo_dir, "add", relative_path)
    _git(repo_dir, "commit", "-q", "-m", message)
    return _git(repo_dir, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    return repo_dir


@pytest.fixture
def base(repo: Path) -> str:
    return _commit(
        repo,
        {
            "app/main.py": "print('hi')\n",
            "tests/test_skills_layout.py": 'SKILLS = ROOT / ".claude" / "skills"\n',
            "tests/test_docs_links.py": 'DOCS = "docs/guide.md"\n',
            "tests/test_readme.py": 'README = ROOT / "README.md"\n',
            "tests/test_all_markdown.py": 'FILES = ROOT.rglob("*.md")\n',
            "tests/test_mentions_in_prose.py": '"""Reads .claude/skills and docs/ and README.md."""\n# see docs/x.md\n',
            "tests/test_unrelated.py": 'NAME = "orders"\n',
            "connectors/jira/tests/test_jira_docs.py": 'PATH = "docs/jira.md"\n',
            "tests/helpers.py": 'SKILLS = ".claude/skills"\n',
            ALWAYS_RUN[0]: "",
            "app/web/router.py": 'GUIDE = ROOT / "docs" / "api-reference.md"\n',
            "app/chat/workdir.py": 'SKILL = f"{root}/.claude/skills/{name}/SKILL.md"\n',
            "app/tests/test_app_local.py": 'README = "README.md"\n',
        },
        "init",
    )


@pytest.mark.parametrize(
    "path",
    ["README.md", "LICENSE", "docs/a/b.md", ".claude/skills/x/SKILL.md", "changelog.d/fix.md"],
)
def test_markdown_only_paths(path: str) -> None:
    assert is_markdown_only_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "app/prompts/system.md",
        "docs/metrics/revenue.yml",
        ".claude/settings.json",
        "connectors/jira/README.md",
        "LICENSE.txt",
        "app/main.py",
    ],
)
def test_non_markdown_only_paths(path: str) -> None:
    assert not is_markdown_only_path(path)


def test_string_literals_skip_docstrings_and_comments() -> None:
    source = '"""Module .claude docstring."""\n# comment docs/x.md\ndef f():\n    """Doc."""\n    return "docs/y.md"\n'
    assert string_literals(source) == {"docs/y.md"}


def test_skill_change_selects_tests_reading_claude_tree(repo: Path, base: str) -> None:
    head = _commit(repo, {".claude/skills/x/SKILL.md": "# x\n"}, "skill")
    scope, tests, _ = decide(repo, base, head)
    assert scope == DOCS
    assert tests == sorted([ALWAYS_RUN[0], "tests/test_all_markdown.py", "tests/test_skills_layout.py"])


def test_docs_change_selects_connector_tests_too(repo: Path, base: str) -> None:
    head = _commit(repo, {"docs/guide.md": "# g\n"}, "docs")
    scope, tests, _ = decide(repo, base, head)
    assert scope == DOCS
    assert "tests/test_docs_links.py" in tests
    assert "connectors/jira/tests/test_jira_docs.py" in tests
    assert "tests/test_mentions_in_prose.py" not in tests
    assert "tests/test_unrelated.py" not in tests


def test_root_markdown_change_selects_tests_naming_the_file(repo: Path, base: str) -> None:
    head = _commit(repo, {"README.md": "# r\n"}, "readme")
    scope, tests, _ = decide(repo, base, head)
    assert scope == DOCS
    assert "tests/test_readme.py" in tests
    assert "tests/test_skills_layout.py" not in tests


def test_code_change_runs_full_suite(repo: Path, base: str) -> None:
    head = _commit(repo, {"docs/guide.md": "# g\n", "app/main.py": "print('x')\n"}, "mixed")
    scope, tests, reason = decide(repo, base, head)
    assert (scope, tests) == (FULL, [])
    assert "app/main.py" in reason


def test_diff_is_taken_from_merge_base(repo: Path, base: str) -> None:
    _git(repo, "checkout", "-q", "-b", "feature")
    head = _commit(repo, {"docs/guide.md": "# g\n"}, "docs")
    _git(repo, "checkout", "-q", "main")
    main_tip = _commit(repo, {"app/main.py": "print('moved')\n"}, "main moved")
    scope, _, _ = decide(repo, main_tip, head)
    assert scope == DOCS


def test_rename_out_of_code_runs_full_suite(repo: Path, base: str) -> None:
    (repo / "docs").mkdir()
    _git(repo, "mv", "app/main.py", "docs/main.md")
    _git(repo, "commit", "-q", "-m", "rename")
    scope, _, reason = decide(repo, base, _git(repo, "rev-parse", "HEAD"))
    assert scope == FULL
    assert "app/main.py" in reason


def test_unparseable_test_file_runs_full_suite(repo: Path, base: str) -> None:
    broken = _commit(repo, {"tests/test_broken.py": "def (:\n"}, "broken")
    head = _commit(repo, {"docs/guide.md": "# g\n"}, "docs")
    scope, _, reason = decide(repo, broken, head)
    assert scope == FULL
    assert "selection failed" in reason


@pytest.mark.parametrize("sha", ["", "0" * 40, "not-a-sha", "abc; rm -rf /"])
def test_malformed_or_missing_sha_runs_full_suite(repo: Path, base: str, sha: str) -> None:
    assert decide(repo, sha, base)[0] == FULL
    assert decide(repo, base, sha)[0] == FULL


def test_unknown_sha_runs_full_suite(repo: Path, base: str) -> None:
    assert decide(repo, "f" * 40, base)[0] == FULL


def test_empty_diff_runs_full_suite(repo: Path, base: str) -> None:
    assert decide(repo, base, base)[0] == FULL


def test_main_prints_outputs(
    repo: Path, base: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _commit(repo, {"README.md": "# r\n"}, "readme")
    monkeypatch.chdir(repo)
    assert main([base, head]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "scope=docs"
    assert lines[1].startswith("tests=") and "tests/test_readme.py" in lines[1]
    assert lines[2].startswith("# reason: ")


def test_main_requires_two_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2


def test_markdown_read_by_runtime_code_runs_full_suite(repo: Path, base: str) -> None:
    head = _commit(repo, {"docs/api-reference.md": "# API\n"}, "api guide")
    scope, tests, reason = decide(repo, base, head)
    assert (scope, tests) == (FULL, [])
    assert reason == "docs/api-reference.md is read at runtime by app/web/router.py"


def test_generic_basename_in_runtime_code_does_not_escalate_nested_skill(repo: Path, base: str) -> None:
    head = _commit(repo, {".claude/skills/x/SKILL.md": "# x\n"}, "skill")
    assert decide(repo, base, head)[0] == DOCS


def test_root_markdown_named_by_runtime_code_runs_full_suite(repo: Path, base: str) -> None:
    _commit(repo, {"cli/init.py": 'NAME = "README.md"\n'}, "cli")
    head = _commit(repo, {"README.md": "# r\n"}, "readme")
    scope, _, reason = decide(repo, base, head)
    assert scope == FULL
    assert "cli/init.py" in reason


def test_generic_basename_in_runtime_code_does_not_escalate_tree_file(repo: Path, base: str) -> None:
    # `app/tests/...` is excluded, so name a runtime file that holds the bare
    # basename in an unrelated sense (an allowlist of workspace entries).
    start = _commit(repo, {"cli/onboard.py": 'ALLOWED = {".git", "README.md"}\n'}, "cli")
    head = _commit(repo, {"docs/README.md": "# index\n"}, "docs index")
    assert decide(repo, start, head)[0] == DOCS


def test_generic_basename_named_by_full_path_still_escalates(repo: Path, base: str) -> None:
    start = _commit(repo, {"cli/help.py": 'INDEX = "docs/README.md"\n'}, "cli")
    head = _commit(repo, {"docs/README.md": "# index\n"}, "docs index")
    scope, _, reason = decide(repo, start, head)
    assert scope == FULL
    assert reason == "docs/README.md is read at runtime by cli/help.py"


def test_generic_basename_joined_with_its_tree_root_still_escalates(repo: Path, base: str) -> None:
    start = _commit(repo, {"cli/help.py": 'INDEX = ROOT / "docs" / "README.md"\n'}, "cli")
    head = _commit(repo, {"docs/README.md": "# index\n"}, "docs index")
    scope, _, reason = decide(repo, start, head)
    assert scope == FULL
    assert reason == "docs/README.md is read at runtime by cli/help.py"


def test_generic_basename_beside_its_tree_root_escalates_conservatively(repo: Path, base: str) -> None:
    # Known, accepted false positive: a runtime file naming both "changelog.d"
    # and "README.md" counts as reading changelog.d/README.md even when it
    # excludes that file. Escalating runs more tests, never fewer; telling a
    # joined path from unrelated literals would need path-expression analysis.
    start = _commit(repo, {"app/news.py": 'DIR = "changelog.d"\nSKIP = {"README.md"}\n'}, "news")
    head = _commit(repo, {"changelog.d/README.md": "# fragments\n"}, "fragment docs")
    assert decide(repo, start, head)[0] == FULL
