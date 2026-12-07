from __future__ import annotations

import gzip
import json
import subprocess
from pathlib import Path

import pytest

from scripts.ci import ci_scope
from scripts.ci.ci_scope import (
    DOCS,
    FULL,
    IMPACTED,
    PR_SELECTION_CAP,
    SAMPLE,
    SAMPLE_MIN_SHARE,
    decide,
    full_suite_in_queue_only,
    in_cq_plus,
    is_markdown_only_path,
    main,
    plan,
    sample_area,
    selected_selector,
    selection_share,
    string_literals,
    suite_groups,
    touches_docker_build,
)
from scripts.dev.impacted_tests import ALWAYS_RUN, REPO_WIDE_GATES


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
    [
        "README.md",
        "LICENSE",
        "docs/a/b.md",
        ".claude/skills/x/SKILL.md",
        "changelog.d/fix.md",
        ".github/pull_request_template.md",
        "docs/product/product-pages/news/news.json",
        "docs/product/product-pages/site/build.py",
        "docs/product/product-pages/site/shots/p01-ask-agnes-1.jpg",
    ],
)
def test_markdown_only_paths(path: str) -> None:
    assert is_markdown_only_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "app/prompts/system.md",
        "docs/metrics/revenue.yml",
        "docs/product/other.json",
        "docs/product-pages/site/build.py",
        ".claude/settings.json",
        ".github/workflows/ci.yml",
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
    assert main(["--main-shards", "12", "--pg-shards", "22", base, head]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "scope=docs"
    assert lines[1].startswith("tests=") and "tests/test_readme.py" in lines[1]
    assert lines[2:6] == ["main_groups=[]", "pg_groups=[]", "web=false", "docker_build=true"]
    assert lines[6].startswith("# reason: ")


def test_main_without_shas_plans_the_full_suite(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--main-shards", "3", "--pg-shards", "2"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[:6] == [
        "scope=full",
        "tests=",
        "main_groups=[1,2,3]",
        "pg_groups=[1,2]",
        "web=true",
        "docker_build=true",
    ]


def test_docker_build_runs_for_what_the_build_context_holds(tmp_path: Path) -> None:
    (tmp_path / ".dockerignore").write_text(
        "tests/\ndocs/\n!docs/shipped.md\n.claude/\n*.pyc\n**/gha-creds-*.json\nweb/node_modules/\n"
    )
    for path in ["app/api/routes.py", "src/x.py", "scripts/ops/a.sh", "docs/shipped.md", "Dockerfile", "web/src/a.tsx"]:
        assert touches_docker_build(tmp_path, [path]), path
    assert touches_docker_build(tmp_path, [".github/workflows/ci.yml", "scripts/smoke-test.sh"])
    for path in ["tests/test_a.py", "docs/a.md", ".claude/x.md", "web/node_modules/p/i.js", "a/b/gha-creds-1.json"]:
        assert not touches_docker_build(tmp_path, [path]), path


def test_main_rejects_a_single_sha(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--main-shards", "3", "--pg-shards", "2", "abc1234"]) == 2


@pytest.mark.parametrize(
    "argv",
    [[], ["--pg-shards", "2"], ["--main-shards", "0", "--pg-shards", "2"], ["--main-shards", "x", "--pg-shards", "2"]],
)
def test_main_requires_positive_shard_counts(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        main(argv)
    assert raised.value.code == 2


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


def test_root_contributor_router_named_by_runtime_code_stays_docs(repo: Path, base: str) -> None:
    start = _commit(repo, {"cli/init.py": 'PROMPT = workspace / "CLAUDE.md"\n'}, "cli")
    head = _commit(repo, {"CLAUDE.md": "# router\n"}, "router")
    assert decide(repo, start, head)[0] == DOCS


def test_markdown_lane_runs_the_tests_measured_reading_the_change(repo: Path, base: str, tmp_path: Path) -> None:
    measured = _commit(
        repo,
        {
            "tests/test_workspace_prompt.py": 'PROMPT = workspace / "CLAUDE.md"\n',
            "tests/test_router.py": "ROUTER = ROOT_FILE\n",
            "tests/test_release_doc.py": 'DOC = "docs/release.md"\n',
            "tests/test_skill_dirs.py": "SKILLS = SKILLS_DIR\n",
            "tests/test_app_dirs.py": "APP = APP_DIR\n",
        },
        "tests",
    )
    start = _commit(repo, {"tests/test_new_router.py": 'ROUTER = REPO_ROOT / "CLAUDE.md"\n'}, "new test")
    head = _commit(
        repo,
        {".claude/skills/x/SKILL.md": "# x\n", "CLAUDE.md": "# router\n", "docs/release.md": "# r\n"},
        "markdown",
    )
    reads = tmp_path / "markdown-reads.json"
    table = {
        "version": 2,
        "commit": measured,
        "created": "2026-11-01",
        "readers": {
            ".claude/skills/x/SKILL.md": ["tests/test_skills_layout.py"],
            "CLAUDE.md": ["tests/test_router.py"],
            "docs/guide.md": ["tests/test_docs_links.py", "tests/test_all_markdown.py"],
            "README.md": ["tests/test_readme.py"],
        },
        "listers": {".claude/skills": ["tests/test_skill_dirs.py"], "app": ["tests/test_app_dirs.py"]},
    }
    reads.write_text(json.dumps(table))
    scope, tests, reason = decide(repo, start, head, markdown_reads=reads)
    assert scope == DOCS
    assert tests == sorted(
        [
            ALWAYS_RUN[0],
            "tests/test_skills_layout.py",
            "tests/test_skill_dirs.py",
            "tests/test_router.py",
            "tests/test_new_router.py",
            "tests/test_docs_links.py",
            "tests/test_all_markdown.py",
            "tests/test_release_doc.py",
        ]
    )
    assert f"measured at {measured[:10]}" in reason
    reads.write_text(json.dumps({**table, "commit": "0" * 40}))
    assert "tests/test_workspace_prompt.py" in decide(repo, start, head, markdown_reads=reads)[1]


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


def _durations(entries: dict[str, float]) -> str:
    return json.dumps(entries)


@pytest.fixture
def impacted_base(repo: Path) -> str:
    gates = {path: "" for path in (*ALWAYS_RUN, *REPO_WIDE_GATES)}
    return _commit(
        repo,
        {
            **gates,
            "src/db.py": "SCHEMA = 1\n",
            "src/orders.py": "def total():\n    return 1\n",
            "src/lonely.py": "VALUE = 1\n",
            "tests/test_orders.py": "from src.orders import total\n",
            "tests/test_unrelated.py": 'NAME = "other"\n',
            "tests/db_pg/test_orders_pg.py": "from src.orders import total\n",
            "tests/db_pg/test_other_pg.py": 'NAME = "other"\n',
            "tests/snapshots/openapi.json": "{}\n",
            "web/src/app.tsx": "export {}\n",
            "config/settings.yaml": "a: 1\n",
            ".test_durations": _durations(
                {
                    **{f"{path}::test_gate": 0.1 for path in gates},
                    "tests/test_orders.py::test_total": 1.0,
                    "tests/test_unrelated.py::test_other": 9.0,
                    "tests/db_pg/test_orders_pg.py::test_total": 1.0,
                    "tests/db_pg/test_other_pg.py::test_other": 9.0,
                }
            ),
        },
        "init",
    )


def _plan(repo: Path, base: str, head: str, *, impacted: bool = True, main_shards: int = 4, pg_shards: int = 4):
    return plan(repo, base, head, impacted=impacted, main_shards=main_shards, pg_shards=pg_shards)


def test_code_change_on_a_pull_request_runs_only_the_impacted_tests(repo: Path, impacted_base: str) -> None:
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    result = _plan(repo, impacted_base, head)
    assert result.scope == IMPACTED
    assert {"tests/test_orders.py", "tests/db_pg/test_orders_pg.py"} <= set(result.tests)
    assert "tests/test_unrelated.py" not in result.tests
    assert set(ALWAYS_RUN) | set(REPO_WIDE_GATES) <= set(result.tests)
    assert (result.main_groups, result.pg_groups, result.web) == ([1], [1], False)


@pytest.mark.parametrize(
    ("change", "scope"),
    [
        pytest.param({"src/orders.py": "def total():\n    return 2\n"}, IMPACTED, id="impacted"),
        pytest.param({"src/db.py": "SCHEMA = 2\n"}, SAMPLE, id="sample"),
    ],
)
def test_test_files_the_merge_queue_left_failed_are_added_to_the_lane(
    repo: Path, impacted_base: str, change: dict[str, str], scope: str
) -> None:
    head = _commit(repo, change, "change")

    result = plan(
        repo, impacted_base, head, impacted=True, main_shards=4, pg_shards=4, also=["tests/test_left_by_queue.py"]
    )

    assert result.scope == scope
    assert "tests/test_left_by_queue.py" in result.tests


def test_a_change_to_the_c4_model_runs_its_test_instead_of_the_full_suite(repo: Path, impacted_base: str) -> None:
    base = _commit(repo, {"tests/test_c4_model.py": 'MODEL = "docs/c4/workspace.dsl"\n'}, "c4 test")
    head = _commit(repo, {"docs/c4/l2/containers.dsl": 'x = container "X"\n'}, "model")
    result = _plan(repo, base, head)
    assert result.scope == IMPACTED
    assert "tests/test_c4_model.py" in result.tests
    assert "tests/test_unrelated.py" not in result.tests


def test_a_c4_view_change_with_its_rendered_figure_stays_targeted(repo: Path, impacted_base: str) -> None:
    base = _commit(repo, {"tests/test_c4_model.py": 'MODEL = "docs/c4/workspace.dsl"\n'}, "c4 test")
    head = _commit(
        repo,
        {
            "docs/c4/views/views.dsl": "views {\n}\n",
            "docs/diagrams/agnes-c4-container.svg": "<svg/>\n",
        },
        "view and figure",
    )
    result = _plan(repo, base, head)
    assert result.scope == IMPACTED
    assert "tests/test_c4_model.py" in result.tests
    assert "tests/test_unrelated.py" not in result.tests


def test_code_change_without_the_impacted_flag_still_runs_the_full_suite(repo: Path, impacted_base: str) -> None:
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    result = _plan(repo, impacted_base, head, impacted=False, main_shards=3, pg_shards=2)
    assert (result.scope, result.main_groups, result.pg_groups, result.web) == (FULL, [1, 2, 3], [1, 2], False)


@pytest.mark.parametrize("path", ["web/src/app.tsx", "tests/snapshots/openapi.json"])
def test_a_full_suite_diff_touching_web_inputs_still_runs_the_web_jobs(
    repo: Path, impacted_base: str, path: str
) -> None:
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n", path: "changed\n"}, "both")
    assert _plan(repo, impacted_base, head, impacted=False).web is True


def test_a_file_outside_web_that_a_web_source_imports_runs_the_web_jobs(repo: Path, impacted_base: str) -> None:
    start = _commit(
        repo,
        {"web/src/patterns/name.ts": "import names from '../../../src/names.json'\n", "src/names.json": "{}\n"},
        "import",
    )
    head = _commit(repo, {"src/names.json": '{"a": 1}\n'}, "names")
    assert _plan(repo, start, head, impacted=False).web is True


def test_a_full_suite_forced_by_a_bad_sha_keeps_the_web_jobs(repo: Path, impacted_base: str) -> None:
    result = _plan(repo, impacted_base, "0" * 40, impacted=False)
    assert (result.scope, result.web) == (FULL, True)


@pytest.mark.parametrize(
    "change",
    [
        {"src/db.py": "SCHEMA = 2\n"},
        {"src/orders.py": "def total():\n    return 2\n", "config/settings.yaml": "a: 2\n"},
        {"docs/diagrams/agnes-architecture.svg": "<svg/>\n"},
        {"tests/test_unrelated.py": 'NAME = "changed"\n'},
    ],
)
def test_a_diff_the_selector_cannot_target_runs_a_sample_on_a_pull_request(
    repo: Path, impacted_base: str, change: dict[str, str]
) -> None:
    head = _commit(repo, change, "untargetable")
    result = _plan(repo, impacted_base, head)
    assert result.scope == SAMPLE
    assert set(ALWAYS_RUN) | set(REPO_WIDE_GATES) <= set(result.tests)
    assert _plan(repo, impacted_base, head, impacted=False).scope == FULL


def test_code_no_test_names_runs_only_the_repo_wide_gates(repo: Path, impacted_base: str) -> None:
    head = _commit(repo, {"src/lonely.py": "VALUE = 2\n"}, "lonely")
    scope, tests, reason = decide(repo, impacted_base, head, impacted=True)
    assert scope == IMPACTED
    assert set(tests) == {*ALWAYS_RUN, *REPO_WIDE_GATES}
    assert reason.endswith("no test file names src/lonely.py")


def test_untested_source_beside_a_test_edit_keeps_the_targeted_tests(repo: Path, impacted_base: str) -> None:
    head = _commit(
        repo, {"src/lonely.py": "VALUE = 2\n", "tests/test_orders.py": "from src.orders import total\n\n"}, "mix"
    )
    scope, tests, reason = decide(repo, impacted_base, head, impacted=True)
    assert scope == IMPACTED
    assert set(tests) == {"tests/test_orders.py", *ALWAYS_RUN, *REPO_WIDE_GATES}
    assert "no test file names src/lonely.py" in reason


def test_an_unnamed_asset_beside_a_targeted_change_stays_impacted(repo: Path, impacted_base: str) -> None:
    head = _commit(
        repo, {"src/orders.py": "def total():\n    return 2\n", "app/web/static/css/orders.css": "a {}\n"}, "asset"
    )
    assert decide(repo, impacted_base, head, impacted=True)[0] == IMPACTED


def test_web_only_change_runs_the_web_job_and_the_repo_wide_gates(repo: Path, impacted_base: str) -> None:
    head = _commit(repo, {"web/src/app.tsx": "export const x = 1\n"}, "web")
    result = _plan(repo, impacted_base, head)
    assert result.scope == IMPACTED
    assert set(result.tests) == {path for path in (*ALWAYS_RUN, *REPO_WIDE_GATES)}
    assert (result.main_groups, result.pg_groups, result.web) == ([1], [1], True)


def test_openapi_snapshot_change_runs_the_web_job(repo: Path, impacted_base: str) -> None:
    head = _commit(
        repo, {"src/orders.py": "def total():\n    return 2\n", "tests/snapshots/openapi.json": "{}\n\n"}, "api"
    )
    result = _plan(repo, impacted_base, head)
    assert (result.scope, result.web) == (IMPACTED, True)


def test_markdown_only_diff_keeps_the_docs_lane_on_a_pull_request(repo: Path, impacted_base: str) -> None:
    head = _commit(repo, {"docs/guide.md": "# g\n"}, "docs")
    assert _plan(repo, impacted_base, head).scope == DOCS


def test_changelog_fragment_beside_code_stays_impacted(repo: Path, impacted_base: str) -> None:
    head = _commit(
        repo, {"src/orders.py": "def total():\n    return 2\n", "changelog.d/orders.md": "### Fixed\n- x\n"}, "frag"
    )
    assert _plan(repo, impacted_base, head).scope == IMPACTED


def test_impacted_shards_scale_with_the_selected_runtime(repo: Path, impacted_base: str) -> None:
    heavy = {f"tests/test_heavy_{i}.py": "from src.orders import total\n" for i in range(6)}
    zero_cost = (*ALWAYS_RUN, *REPO_WIDE_GATES, "tests/test_orders.py", "tests/test_unrelated.py")
    durations = {f"{path}::test_t": 0.0 for path in zero_cost}
    durations.update({f"tests/test_heavy_{i}.py::test_t": 1.0 for i in range(6)})
    durations.update({f"tests/test_light_{i}.py::test_t": 1.0 for i in range(30)})
    light = {f"tests/test_light_{i}.py": "" for i in range(30)}
    start = _commit(repo, {**heavy, **light, ".test_durations": _durations(durations)}, "suite")
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    result = _plan(repo, start, head, main_shards=12)
    assert result.scope == IMPACTED
    assert result.main_groups == [1, 2]


def test_impacted_shards_never_exceed_the_selected_files(repo: Path, impacted_base: str) -> None:
    start = _commit(
        repo,
        {
            ".test_durations": _durations(
                {
                    "tests/test_unrelated.py::test_other": 1000.0,
                    "tests/db_pg/test_orders_pg.py::test_total": 50.0,
                    "tests/db_pg/test_other_pg.py::test_other": 1.0,
                }
            )
        },
        "pg heavy",
    )
    head = _commit(repo, {"tests/db_pg/test_orders_pg.py": "from src.orders import total\n\n"}, "pg")
    result = _plan(repo, start, head, pg_shards=8)
    assert result.scope == IMPACTED
    assert result.pg_groups == [1, 2, 3]


def test_unreadable_durations_fall_back_to_the_full_suite(repo: Path, impacted_base: str) -> None:
    start = _commit(repo, {".test_durations": "not json"}, "broken durations")
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    result = _plan(repo, start, head, main_shards=2, pg_shards=2)
    assert (result.scope, result.main_groups, result.pg_groups) == (FULL, [1, 2], [1, 2])
    assert result.reason.startswith("impacted shard sizing failed")


def test_a_suite_with_no_recorded_time_still_gets_one_shard(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("")
    groups = suite_groups(tmp_path, (["tests"], []), ["tests/test_a.py"], {"tests/test_a.py::t": 0.0}, 4)
    assert groups == [1]


@pytest.fixture
def support_base(repo: Path) -> str:
    files = {
        "conftest.py": "",
        "tests/conftest.py": "",
        "tests/test_big.py": "",
        "src/orders.py": "VALUE = 1\n",
        "tests/db_pg/__init__.py": "",
        "tests/db_pg/conftest.py": "def pg_engine():\n    return 1\n",
        "tests/db_pg/test_a_pg.py": "def test_a(pg_engine):\n    assert pg_engine\n",
        "tests/db_pg/test_b_pg.py": "def test_b(pg_engine):\n    assert pg_engine\n",
        "tests/artifacts/conftest.py": "from tests.db_pg.conftest import pg_engine\n",
        "tests/artifacts/test_art.py": "def test_art(pg_engine):\n    assert pg_engine\n",
        "tests/x/test_x.py": "",
        "tests/test_imports_db_pg.py": "from tests.db_pg import helpers\n",
        "tests/shared/reexport.py": "from tests.x.helpers import helper\n",
        "tests/test_via_reexport.py": "from tests.shared.reexport import helper\n",
        "tests/x/helpers.py": "def helper():\n    return 1\n",
        "tests/test_uses_helper.py": "from tests.x.helpers import helper\n",
        "tests/x/y/conftest.py": "",
        "tests/x/y/test_y.py": "",
        "tests/x/y/data/sample.json": "{}\n",
        "connectors/jira/tests/conftest.py": "",
        "connectors/jira/tests/test_jira.py": "",
    }
    gates = {path: "" for path in (*ALWAYS_RUN, *REPO_WIDE_GATES)}
    measured = [path for path in {**files, **gates} if path.split("/")[-1].startswith("test_")]
    durations = {f"{path}::test_t": 1.0 for path in measured}
    durations["tests/test_big.py::test_t"] = 100.0
    return _commit(repo, {**files, **gates, ".test_durations": _durations(durations)}, "support")


def _support_change(repo: Path, base: str, path: str) -> tuple[str, list[str], str]:
    head = _commit(repo, {path: (repo / path).read_text() + "\n"}, f"touch {path}")
    return decide(repo, base, head, impacted=True)


@pytest.mark.parametrize("path", ["conftest.py", "tests/conftest.py", ".test_durations"])
def test_a_root_support_file_runs_a_sample_of_every_area(repo: Path, support_base: str, path: str) -> None:
    scope, tests, _ = _support_change(repo, support_base, path)
    assert scope == SAMPLE
    assert {"tests/x/test_x.py", "connectors/jira/tests/test_jira.py"} <= set(tests)


def test_db_pg_conftest_selects_its_subtree_and_the_conftests_that_import_it(repo: Path, support_base: str) -> None:
    scope, tests, _ = _support_change(repo, support_base, "tests/db_pg/conftest.py")
    assert scope == IMPACTED
    assert {"tests/db_pg/test_a_pg.py", "tests/db_pg/test_b_pg.py", "tests/artifacts/test_art.py"} <= set(tests)
    assert "tests/x/test_x.py" not in tests and "tests/test_big.py" not in tests


def test_conftest_subtree_over_the_runtime_cap_runs_a_sample(repo: Path, support_base: str) -> None:
    heavy = _commit(repo, {".test_durations": _durations({"tests/db_pg/test_a_pg.py::test_t": 500.0})}, "heavy pg")
    scope, _, _ = _support_change(repo, heavy, "tests/db_pg/conftest.py")
    assert scope == SAMPLE


def test_nested_conftest_selects_only_its_own_subtree(repo: Path, support_base: str) -> None:
    scope, tests, _ = _support_change(repo, support_base, "tests/x/y/conftest.py")
    assert scope == IMPACTED
    assert "tests/x/y/test_y.py" in tests
    assert "tests/x/test_x.py" not in tests


def test_connector_conftest_selects_the_connector_tests(repo: Path, support_base: str) -> None:
    scope, tests, _ = _support_change(repo, support_base, "connectors/jira/tests/conftest.py")
    assert scope == IMPACTED
    assert "connectors/jira/tests/test_jira.py" in tests
    assert "tests/x/y/test_y.py" not in tests


def test_package_init_selects_its_subtree(repo: Path, support_base: str) -> None:
    scope, tests, _ = _support_change(repo, support_base, "tests/db_pg/__init__.py")
    assert scope == IMPACTED
    assert {"tests/db_pg/test_a_pg.py", "tests/db_pg/test_b_pg.py", "tests/test_imports_db_pg.py"} <= set(tests)


def test_test_helper_selects_the_tests_importing_it(repo: Path, support_base: str) -> None:
    scope, tests, _ = _support_change(repo, support_base, "tests/x/helpers.py")
    assert scope == IMPACTED
    assert {"tests/test_uses_helper.py", "tests/test_via_reexport.py"} <= set(tests)
    assert "tests/x/y/test_y.py" not in tests


def test_unnamed_fixture_data_selects_the_nearest_tests(repo: Path, support_base: str) -> None:
    scope, tests, _ = _support_change(repo, support_base, "tests/x/y/data/sample.json")
    assert scope == IMPACTED
    assert "tests/x/y/test_y.py" in tests
    assert "tests/x/test_x.py" not in tests


@pytest.fixture
def areas_base(repo: Path, impacted_base: str) -> str:
    files = {f"tests/test_{area}_{i}.py": "" for area in ("billing", "users") for i in range(10)}
    durations = json.loads((repo / ".test_durations").read_text())
    durations.update({f"{path}::test_t": 1.0 for path in files})
    return _commit(repo, {**files, ".test_durations": _durations(durations)}, "areas")


def _area_files(tests: list[str], area: str) -> list[str]:
    return [path for path in tests if path.startswith(f"tests/test_{area}_")]


@pytest.mark.parametrize(
    ("change", "billing", "users"),
    [
        ({"src/db.py": "SCHEMA = 2\n"}, 3, 3),
        ({"config/users_limits.yaml": "a: 1\n"}, 0, 3),
        ({"migrations/versions/0001_x.py": "X = 1\n"}, 3, 3),
        ({"src/orders.py": "X = 2\n", "config/billing.yaml": "a: 1\n"}, 3, 0),
    ],
)
def test_the_sample_takes_a_third_of_each_touched_area_and_repeats_per_head(
    repo: Path, areas_base: str, change: dict[str, str], billing: int, users: int
) -> None:
    head = _commit(repo, change, "sampled")
    scope, tests, _ = decide(repo, areas_base, head, impacted=True)
    assert scope == SAMPLE
    assert (len(_area_files(tests, "billing")), len(_area_files(tests, "users"))) == (billing, users)
    assert decide(repo, areas_base, head, impacted=True)[1] == tests


def test_a_sampled_diff_always_runs_the_test_files_it_changed(repo: Path, areas_base: str) -> None:
    head = _commit(repo, {"src/db.py": "SCHEMA = 2\n", "tests/test_users_0.py": "X = 1\n"}, "db and test")
    scope, tests, _ = decide(repo, areas_base, head, impacted=True)
    assert scope == SAMPLE
    assert "tests/test_users_0.py" in tests


def test_a_sampled_diff_runs_the_tests_of_other_areas_that_name_a_changed_file(repo: Path, areas_base: str) -> None:
    start = _commit(repo, {"tests/test_admin_reads_config.py": 'PATH = "config/users.yaml"\n'}, "admin reads it")
    head = _commit(repo, {"config/users.yaml": "a: 2\n"}, "config")
    scope, tests, _ = decide(repo, start, head, impacted=True)
    assert scope == SAMPLE
    assert "tests/test_admin_reads_config.py" in tests


@pytest.mark.parametrize(
    "weights",
    [[70.0, 30.0], [99.0, 1.0], [95.0, 1.0, 1.0, 1.0, 1.0, 1.0], [1.0] * 10, [5.0]],
    ids=["two-files", "one-dominant", "dominant-and-tiny", "even", "single"],
)
@pytest.mark.parametrize("head", ["a" * 40, "b" * 40, "c" * 40])
def test_an_area_sample_never_falls_far_below_its_share(weights: list[float], head: str) -> None:
    files = [f"tests/test_area_{i}.py" for i in range(len(weights))]
    weight_of = dict(zip(files, weights, strict=True))
    chosen = sample_area(files, weight_of, head)
    assert sum(weight_of[path] for path in chosen) >= SAMPLE_MIN_SHARE * sum(weights)
    assert sample_area(files, weight_of, head) == chosen


def test_an_empty_diff_on_a_pull_request_runs_the_smoke_set(repo: Path, impacted_base: str) -> None:
    scope, tests, _ = decide(repo, impacted_base, impacted_base, impacted=True)
    assert (scope, set(tests)) == (IMPACTED, {*ALWAYS_RUN, *REPO_WIDE_GATES})


def test_markdown_read_at_runtime_runs_a_sample_on_a_pull_request(repo: Path, impacted_base: str) -> None:
    start = _commit(repo, {"app/web/router.py": 'GUIDE = ROOT / "docs" / "api-reference.md"\n'}, "router")
    head = _commit(repo, {"docs/api-reference.md": "# API\n"}, "api guide")
    assert decide(repo, start, head, impacted=True)[0] == SAMPLE


COVERAGE_SOURCE = "def total(rows):\n    return sum(rows)\n\n\ndef count(rows):\n    return len(rows)\n"


@pytest.fixture
def coverage_base(repo: Path, tmp_path: Path) -> tuple[str, Path]:
    base = _commit(
        repo,
        {
            "src/report.py": COVERAGE_SOURCE,
            "tests/test_report.py": "def test_total(): pass\n\n\ndef test_count(): pass\n",
            "tests/db_pg/test_report_pg.py": "def test_pg(): pass\n",
            ".test_durations": _durations(
                {
                    "tests/test_report.py::test_total": 2.0,
                    "tests/test_report.py::test_count": 6.0,
                    "tests/db_pg/test_report_pg.py::test_pg": 2.0,
                }
            ),
        },
        "init",
    )
    coverage_map = {
        "version": 1,
        "commit": "abc",
        "created": "2026-10-17T00:00:00+00:00",
        "tests": ["tests/test_report.py::test_total", "tests/test_report.py::test_count"],
        "files": {"src/report.py": {"<module>": [], "total": [0], "count": [1]}},
    }
    path = tmp_path / "coverage-map.json.gz"
    path.write_bytes(gzip.compress(json.dumps(coverage_map).encode()))
    return base, path


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("", "impacted"),
        ("impacted", "impacted"),
        ("unknown", "impacted"),
        ("coverage", "coverage"),
        ("Coverage", "impacted"),
    ],
)
def test_only_the_coverage_value_switches_the_selector(value: str, expected: str) -> None:
    assert selected_selector(value) == expected


def test_the_coverage_selector_runs_test_ids_and_sizes_the_shards_from_them(
    repo: Path, coverage_base: tuple[str, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    base, map_path = coverage_base
    head = _commit(repo, {"src/report.py": COVERAGE_SOURCE.replace("sum(rows)", "sum(rows) + 1")}, "total")
    result = plan(
        repo, base, head, impacted=True, main_shards=4, pg_shards=4, selector="coverage", coverage_map=map_path
    )
    assert result.scope == IMPACTED
    assert "tests/test_report.py::test_total" in result.tests
    assert not any("test_count" in entry for entry in result.tests)
    assert result.main_groups == [1]
    assert result.selector == "coverage" and "1 test ids" in result.summary
    monkeypatch.setattr(ci_scope, "TESTS_ARG_MAX_BYTES", len(" ".join(result.tests)) - 1)
    widened = plan(
        repo, base, head, impacted=True, main_shards=4, pg_shards=4, selector="coverage", coverage_map=map_path
    )
    assert "tests/test_report.py" in widened.tests
    assert not any("::" in entry for entry in widened.tests)
    monkeypatch.setattr(ci_scope, "TESTS_ARG_MAX_BYTES", 5)
    overflowing = plan(
        repo, base, head, impacted=True, main_shards=4, pg_shards=4, selector="coverage", coverage_map=map_path
    )
    assert (overflowing.scope, overflowing.tests) == (FULL, [])


def test_the_coverage_selector_without_a_map_still_applies_the_rules(
    repo: Path, coverage_base: tuple[str, Path]
) -> None:
    base, _ = coverage_base
    head = _commit(repo, {"uv.lock": "x\n"}, "lock")
    result = plan(repo, base, head, impacted=True, main_shards=4, pg_shards=4, selector="coverage")
    assert (result.scope, result.selector) == (FULL, "coverage")


def test_an_unset_selector_keeps_the_impacted_lane_even_when_a_map_is_passed(
    repo: Path, coverage_base: tuple[str, Path]
) -> None:
    base, map_path = coverage_base
    head = _commit(repo, {"src/report.py": COVERAGE_SOURCE.replace("sum(rows)", "sum(rows) + 1")}, "total")
    kept = plan(repo, base, head, impacted=True, main_shards=4, pg_shards=4)
    same = plan(
        repo,
        base,
        head,
        impacted=True,
        main_shards=4,
        pg_shards=4,
        selector=selected_selector(""),
        coverage_map=map_path,
    )
    assert kept == same
    assert kept.selector == "impacted"


def _queue_outputs(
    base: str, head: str, percent: int, capsys: pytest.CaptureFixture[str], queue_scope: str = "selected"
) -> dict[str, str]:
    argv = ["--main-shards", "4", "--pg-shards", "3", "--queue-scope", queue_scope]
    argv += ["--cq-plus-percent", str(percent), base, head]
    assert main(argv) == 0
    return dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines() if not line.startswith("#"))


def test_a_selected_queue_entry_in_the_cq_plus_share_also_plans_the_full_suite(
    repo: Path, impacted_base: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    monkeypatch.chdir(repo)
    chosen = _queue_outputs(impacted_base, head, 100, capsys)
    assert chosen["scope"] == IMPACTED
    assert (chosen["cq_plus"], chosen["cq_plus_main_groups"], chosen["cq_plus_pg_groups"]) == (
        "true",
        "[1,2,3,4]",
        "[1,2,3]",
    )
    skipped = _queue_outputs(impacted_base, head, 0, capsys)
    assert (skipped["cq_plus"], skipped["cq_plus_main_groups"], skipped["cq_plus_pg_groups"]) == ("false", "[]", "[]")


def test_a_full_scope_queue_entry_never_adds_a_cq_plus_run(
    repo: Path, impacted_base: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head = _commit(repo, {"uv.lock": "pinned\n"}, "lock")
    monkeypatch.chdir(repo)
    outputs = _queue_outputs(impacted_base, head, 100, capsys)
    assert (outputs["scope"], outputs["cq_plus"]) == (FULL, "false")


@pytest.mark.parametrize("queue_scope", ["", "full", "Selected", "impacted"])
def test_the_merge_queue_runs_the_full_suite_unless_the_variable_says_selected(
    repo: Path,
    impacted_base: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    queue_scope: str,
) -> None:
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    monkeypatch.chdir(repo)
    outputs = _queue_outputs(impacted_base, head, 100, capsys, queue_scope)
    assert (outputs["scope"], outputs["cq_plus"], outputs["main_groups"]) == (FULL, "false", "[1,2,3,4]")


def test_the_cq_plus_share_follows_the_head_hash_and_the_percentage() -> None:
    heads = [f"{number:040x}" for number in range(2000)]
    picked = [head for head in heads if in_cq_plus(head, 15)]
    assert 0.10 * len(heads) < len(picked) < 0.20 * len(heads)
    assert picked == [head for head in heads if in_cq_plus(head, 15)]
    assert set(picked) <= {head for head in heads if in_cq_plus(head, 30)}
    assert not any(in_cq_plus(head, 0) for head in heads)
    assert all(in_cq_plus(head, 100) for head in heads)


def _queue_only(repo: Path, base: str, head: str, **options: object):
    return plan(repo, base, head, impacted=True, main_shards=4, pg_shards=4, queue_only=True, **options)


def _share(repo: Path, tests: list[str]) -> float:
    return selection_share(json.loads((repo / ".test_durations").read_text()), tests)


@pytest.mark.parametrize(
    ("value", "expected"), [("", False), ("full", False), ("Queue-Only", False), ("queue-only", True)]
)
def test_only_the_queue_only_value_takes_the_full_suite_off_pull_requests(value: str, expected: bool) -> None:
    assert full_suite_in_queue_only(value) is expected


def test_a_diff_that_cannot_be_classified_runs_the_smoke_set_when_the_full_suite_is_queue_only(
    repo: Path, impacted_base: str
) -> None:
    assert _plan(repo, impacted_base, "0" * 40).scope == FULL
    result = _queue_only(repo, impacted_base, "0" * 40)
    assert result.scope == IMPACTED
    assert set(result.tests) == set(ALWAYS_RUN) | set(REPO_WIDE_GATES)
    assert (result.main_groups, result.pg_groups) == ([1], [1])
    assert result.rule


def test_a_full_suite_trigger_runs_what_the_selector_chose_for_the_rest_of_the_diff(
    repo: Path, coverage_base: tuple[str, Path]
) -> None:
    base, map_path = coverage_base
    change = {"uv.lock": "x\n", "src/report.py": COVERAGE_SOURCE.replace("sum(rows)", "sum(rows) + 1")}
    head = _commit(repo, change, "lock and total")
    options = {"selector": "coverage", "coverage_map": map_path}
    assert plan(repo, base, head, impacted=True, main_shards=4, pg_shards=4, **options).scope == FULL
    result = _queue_only(repo, base, head, **options)
    assert result.scope == IMPACTED
    assert "tests/test_report.py::test_total" in result.tests
    assert not any("test_count" in entry for entry in result.tests)
    assert _share(repo, result.tests) <= PR_SELECTION_CAP
    assert result.rule


def test_a_selection_over_the_cap_is_cut_to_the_smoke_set_the_changed_tests_and_a_seeded_sample(
    repo: Path, impacted_base: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ci_scope, "PR_SELECTION_CAP", 0.12)
    monkeypatch.setattr(ci_scope, "SAMPLE_TIME_SHARE", 0.11)
    named = {"tests/test_orders.py", "tests/db_pg/test_orders_pg.py"}
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    uncapped = _plan(repo, impacted_base, head)
    assert named <= set(uncapped.tests) and _share(repo, uncapped.tests) > 0.12
    result = _queue_only(repo, impacted_base, head)
    assert result.scope == IMPACTED and result.rule
    assert set(REPO_WIDE_GATES) <= set(result.tests)
    assert len(named & set(result.tests)) == 1
    assert _share(repo, result.tests) <= 0.12
    assert result.tests == _queue_only(repo, impacted_base, head).tests
    edited = _commit(repo, {"tests/test_orders.py": "from src.orders import total  # noqa\n"}, "edit the test")
    kept = _queue_only(repo, impacted_base, edited)
    assert named & set(kept.tests) == {"tests/test_orders.py"}
    assert _share(repo, kept.tests) <= 0.12


def test_the_files_the_merge_queue_left_failed_always_run_or_the_full_suite_does(
    repo: Path, impacted_base: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    monkeypatch.setattr(ci_scope, "PR_SELECTION_CAP", 0.5)
    sampled = _queue_only(repo, impacted_base, head, also=["tests/test_unrelated.py"])
    assert sampled.scope == IMPACTED and "tests/test_unrelated.py" in sampled.tests
    assert _share(repo, sampled.tests) <= 0.5
    too_many = _queue_only(repo, impacted_base, head, also=["tests/test_unrelated.py", "tests/db_pg/test_other_pg.py"])
    assert (too_many.scope, too_many.main_groups, too_many.pg_groups) == (FULL, [1, 2, 3, 4], [1, 2, 3, 4])
    unsized = _commit(repo, {".test_durations": "not json"}, "broken durations")
    unknown = _queue_only(repo, impacted_base, unsized, also=["tests/test_unrelated.py"])
    assert (unknown.scope, unknown.main_groups) == (FULL, [1, 2, 3, 4])


def test_a_full_suite_trigger_beside_a_hot_function_keeps_the_functions_tests(
    repo: Path, coverage_base: tuple[str, Path]
) -> None:
    base, map_path = coverage_base
    change = {"uv.lock": "x\n", "src/report.py": COVERAGE_SOURCE.replace("sum(rows)", "sum(rows) + 1")}
    head = _commit(repo, change, "lock and total")
    result = _queue_only(repo, base, head, selector="coverage", coverage_map=map_path, sample_hot_scopes=True)
    assert result.scope == IMPACTED
    assert any(entry.startswith("tests/test_report.py") for entry in result.tests)


def test_a_selection_under_the_cap_is_the_same_with_and_without_the_full_suite_on_pull_requests(
    repo: Path, impacted_base: str
) -> None:
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    kept = _plan(repo, impacted_base, head)
    result = _queue_only(repo, impacted_base, head)
    assert result._replace(rule="") == kept
    assert result.rule
    docs = _commit(repo, {"docs/guide.md": "# g\n"}, "docs")
    assert _queue_only(repo, head, docs) == _plan(repo, head, docs)


def test_unreadable_durations_run_the_smoke_set_when_the_full_suite_is_queue_only(
    repo: Path, impacted_base: str
) -> None:
    start = _commit(repo, {".test_durations": "not json"}, "broken durations")
    head = _commit(repo, {"src/orders.py": "def total():\n    return 2\n"}, "orders")
    result = _queue_only(repo, start, head)
    assert result.scope == IMPACTED
    assert set(result.tests) == set(ALWAYS_RUN) | set(REPO_WIDE_GATES)
    assert (result.main_groups, result.pg_groups) == ([1], [1])


def test_main_applies_the_queue_only_rule_to_pull_requests_and_never_to_the_merge_queue(
    repo: Path, impacted_base: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(repo)
    shards = ["--main-shards", "4", "--pg-shards", "4", "--pr-full-suite", "queue-only"]

    def outputs(*argv: str) -> tuple[dict[str, str], int]:
        assert main([*shards, *argv, impacted_base, "0" * 40]) == 0
        lines = capsys.readouterr().out.splitlines()
        values = dict(line.split("=", 1) for line in lines if not line.startswith("#"))
        return values, sum(line.startswith("# pull-request rule:") for line in lines)

    pull_request, rules = outputs("--impacted")
    assert (pull_request["scope"], pull_request["main_groups"], rules) == (IMPACTED, "[1]", 1)
    queue, rules = outputs("--queue-scope", "")
    assert (queue["scope"], queue["main_groups"], rules) == (FULL, "[1,2,3,4]", 0)
