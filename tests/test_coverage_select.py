from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.ci.coverage_select import Repo, Selection, Selector, main
from scripts.ci.selection_rules import load_rules, rule_tests

SOURCE = """LIMIT = 5


def total(rows):
    return sum(rows[:LIMIT])


def render(request):
    return templates.TemplateResponse(request, "page.html", {})
"""

TESTS = [
    "tests/test_total.py::test_total",
    "tests/test_page.py::test_page",
]

MAP = {
    "version": 1,
    "commit": "abc",
    "created": "2026-10-17T00:00:00+00:00",
    "tests": TESTS,
    "files": {"src/report.py": {"<module>": [], "total": [0], "render": [1]}},
}


def _git(repo_dir: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo_dir), *args], capture_output=True, text=True, check=False)
    assert result.returncode == 0, f"git {args} failed: {result.stderr}"
    return result.stdout.strip()


def _commit(repo_dir: Path, paths: dict[str, str]) -> str:
    for relative_path, content in paths.items():
        full_path = repo_dir / relative_path
        full_path.parent.mkdir(parents=True, exist_ok=True)
        full_path.write_text(content)
        _git(repo_dir, "add", relative_path)
    _git(repo_dir, "commit", "-q", "-m", "change")
    return _git(repo_dir, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> tuple[Path, str]:
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    base = _commit(
        repo_dir,
        {
            "src/report.py": SOURCE,
            "app/web/templates/page.html": '{% include "_footer.html" %}\n',
            "app/web/templates/_footer.html": "<footer></footer>\n",
            "tests/test_total.py": "def test_total(): pass\n",
            "tests/test_page.py": "def test_page(): pass\n",
        },
    )
    return repo_dir, base


def _select(repo_dir: Path, base: str, head: str, coverage_map: dict | None = MAP):
    return Selector(Repo(repo_dir, base, head), coverage_map).run()


def test_a_function_change_selects_only_the_tests_covering_that_function(repo):
    repo_dir, base = repo
    head = _commit(repo_dir, {"src/report.py": SOURCE.replace("sum(rows[:LIMIT])", "sum(rows[:LIMIT]) + 1")})
    selection = _select(repo_dir, base, head)
    assert selection.tests == {"tests/test_total.py::test_total"}
    assert not selection.full


def test_a_data_file_only_a_test_helper_reads_selects_the_tests_importing_that_helper(repo):
    repo_dir, _ = repo
    base = _commit(
        repo_dir,
        {
            "config/prompt_template.txt": "Hello {{ name }}\n",
            "tests/e2e/eval_harness.py": 'TEMPLATE = "config" + "/prompt_template.txt"\n',
            "tests/test_eval.py": "from tests.e2e.eval_harness import TEMPLATE\n\ndef test_eval(): pass\n",
        },
    )
    head = _commit(repo_dir, {"config/prompt_template.txt": "Hello {{ name }} {{ extra }}\n"})
    assert "tests/test_eval.py" in _select(repo_dir, base, head, None).files

    _git(repo_dir, "mv", "config/prompt_template.txt", "config/renamed_prompt.txt")
    _git(repo_dir, "commit", "-q", "-m", "rename")
    renamed = _git(repo_dir, "rev-parse", "HEAD")
    assert "tests/test_eval.py" in _select(repo_dir, head, renamed, None).files


def test_a_module_level_binding_change_selects_the_tests_of_the_functions_using_it(repo):
    repo_dir, base = repo
    base = _commit(
        repo_dir,
        {
            "tests/test_registry.py": 'import importlib\n\n\ndef test_registry():\n    assert importlib.import_module("src." + "report").LIMIT\n'
        },
    )
    head = _commit(repo_dir, {"src/report.py": SOURCE.replace("LIMIT = 5", "LIMIT = 6")})
    selection = _select(repo_dir, base, head, {**MAP, "tests": [*TESTS, "tests/test_registry.py::test_registry"]})
    assert selection.tests == {"tests/test_total.py::test_total"}
    assert "tests/test_registry.py" in selection.files


@pytest.mark.parametrize("statement", ["register(LIMIT)", "ROUTE = router.add(LIMIT)"])
def test_a_module_level_statement_with_a_side_effect_widens_to_every_test_covering_the_file(repo, statement):
    repo_dir, base = repo
    head = _commit(repo_dir, {"src/report.py": SOURCE.replace("LIMIT = 5", f"LIMIT = 5\n{statement}")})
    assert _select(repo_dir, base, head).tests == set(TESTS)


def test_a_new_function_selects_the_tests_of_its_callers_not_the_whole_file(repo):
    repo_dir, base = repo
    head = _commit(
        repo_dir,
        {
            "src/report.py": SOURCE.replace("sum(rows[:LIMIT])", "clip(rows)")
            + "\n\ndef clip(rows):\n    return sum(rows[:LIMIT])\n"
        },
    )
    assert _select(repo_dir, base, head).tests == {"tests/test_total.py::test_total"}


def test_a_class_attribute_change_selects_the_methods_using_it_and_a_header_change_the_whole_class(tmp_path):
    repo_dir = tmp_path / "classes"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    source = (
        "class Box:\n    size = 1\n    twice = size * 2\n\n    def area(self):\n        return self.twice\n\n"
        "    def label(self):\n        return 'box'\n"
    )
    base = _commit(repo_dir, {"src/box.py": source, "tests/test_box.py": "def test_area(): pass\n"})
    coverage_map = {
        **MAP,
        "tests": ["tests/test_box.py::test_area", "tests/test_box.py::test_label"],
        "files": {"src/box.py": {"<module>": [], "Box.<class>": [], "Box.area": [0], "Box.label": [1]}},
    }
    head = _commit(repo_dir, {"src/box.py": source.replace("size = 1", "size = 2")})
    assert _select(repo_dir, base, head, coverage_map).tests == {"tests/test_box.py::test_area"}
    header = _commit(repo_dir, {"src/box.py": source.replace("class Box:", "class Box(dict):")})
    assert _select(repo_dir, base, header, coverage_map).tests == {
        "tests/test_box.py::test_area",
        "tests/test_box.py::test_label",
    }


@pytest.mark.parametrize("module", ["src/report.py", "src/report/__init__.py"])
def test_a_changed_module_constant_reaches_the_functions_of_the_modules_importing_it(tmp_path, module):
    repo_dir = tmp_path / "importers"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    view = "from src.report import LIMIT as CAP\n\n\ndef show():\n    return CAP\n\n\ndef hide():\n    return 0\n"
    base = _commit(
        repo_dir,
        {
            module: SOURCE,
            "src/view.py": view,
            "tests/test_show.py": "def test_show(): pass\n",
            "tests/test_hide.py": "def test_hide(): pass\n",
        },
    )
    tests = [*TESTS, "tests/test_show.py::test_show", "tests/test_hide.py::test_hide"]
    files = {module: MAP["files"]["src/report.py"], "src/view.py": {"<module>": [], "show": [2], "hide": [3]}}
    head = _commit(repo_dir, {module: SOURCE.replace("LIMIT = 5", "LIMIT = 6")})
    selected = _select(repo_dir, base, head, {**MAP, "tests": tests, "files": files}).tests
    assert selected == {"tests/test_total.py::test_total", "tests/test_show.py::test_show"}


def test_an_included_template_reaches_the_tests_covering_its_render_site(repo):
    repo_dir, base = repo
    head = _commit(repo_dir, {"app/web/templates/_footer.html": "<footer>v2</footer>\n"})
    assert _select(repo_dir, base, head).tests == {"tests/test_page.py::test_page"}


def test_a_dependency_manifest_or_an_unknown_file_type_asks_for_the_full_suite(repo):
    repo_dir, base = repo
    head = _commit(repo_dir, {"pyproject.toml": "[project]\n", "data/blob.parquet": "x"})
    full = _select(repo_dir, base, head).full
    assert len(full) == 2
    assert any("pyproject.toml" in reason for reason in full)


def test_only_a_manifest_section_every_test_depends_on_asks_for_the_full_suite(tmp_path):
    repo_dir = tmp_path / "manifest"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    manifest = '[project]\nname = "x"\ndependencies = ["a"]\n\n[tool.ruff]\nline-length = 100\n'
    base = _commit(repo_dir, {"pyproject.toml": manifest, ".test_durations": "{}", "scripts/ci/tool.py": "X = 1\n"})
    ruff = _commit(repo_dir, {"pyproject.toml": manifest.replace("100", "120"), ".test_durations": '{"a": 1}'})
    assert not _select(repo_dir, base, ruff, None).full
    deps = _commit(repo_dir, {"pyproject.toml": manifest.replace('["a"]', '["a", "b"]')})
    assert any("pyproject.toml" in reason for reason in _select(repo_dir, ruff, deps, None).full)
    script = _commit(repo_dir, {"scripts/ci/tool.py": "X = 2\n"})
    assert not _select(repo_dir, deps, script, None).full
    harness = _commit(repo_dir, {"scripts/ci/quarantine.py": "X = 1\n"})
    assert _select(repo_dir, script, harness, None).full


def test_a_path_rule_selects_the_whole_surface_tests_without_a_map(tmp_path):
    repo_dir = tmp_path / "rules"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    base = _commit(
        repo_dir,
        {
            "app/api/widgets.py": "from fastapi import APIRouter\n\nrouter = APIRouter(prefix='/api/widgets')\n",
            "tests/test_openapi_snapshot.py": "def test_snapshot(): pass\n",
            "tests/test_widget_calls.py": "def test_call(client):\n    client.get('/api/widgets/42/history')\n",
            "tests/test_unrelated.py": "def test_other(): pass\n",
        },
    )
    head = _commit(
        repo_dir,
        {
            "app/api/widgets.py": "from fastapi import APIRouter\n\nrouter = APIRouter(prefix='/api/widgets')\n\n\n"
            "@router.get('/{widget_id}/history')\ndef history(widget_id):\n    return []\n"
        },
    )
    selection = _select(repo_dir, base, head, None)
    assert {"tests/test_openapi_snapshot.py", "tests/test_widget_calls.py"} <= selection.files
    assert "tests/test_unrelated.py" not in selection.files
    assert not selection.full


def test_a_desktop_cli_producer_change_selects_the_desktop_contract_test():
    contract = "tests/db_pg/test_desktop_cli_goldens.py"
    for producer in ("cli/commands/library.py", "app/api/notifications_inbox.py", "tests/fixtures/desktop_cli/a.json"):
        assert contract in rule_tests([contract], [producer])["desktop CLI contract"]
    assert "desktop CLI contract" not in rule_tests([contract], ["cli/commands/query.py"])


def test_pytest_args_run_whole_files_only_where_a_rule_selects_the_file():
    selection = Selection(
        tests={"tests/test_a.py::test_one", "tests/test_b.py::test_two"},
        files={"tests/test_a.py"},
    )
    assert selection.pytest_args() == ["tests/test_a.py", "tests/test_b.py::test_two"]


def test_a_test_named_file_outside_the_suite_is_never_selected(repo):
    repo_dir, base = repo
    head = _commit(repo_dir, {"app/api/admin_test.py": "def test_connection(): pass\n"})
    selection = _select(repo_dir, base, head)
    assert "app/api/admin_test.py" not in selection.files
    assert not any(t.startswith("app/") for t in selection.pytest_args())


def test_a_full_suite_change_prints_the_whole_suite_not_the_partial_selection(repo, capsys):
    repo_dir, base = repo
    head = _commit(repo_dir, {"pyproject.toml": "[project]\n"})
    common = ["--base", base, "--head", head, "--repo", str(repo_dir)]
    assert main([*common, "--print-pytest-args"]) == 0
    assert capsys.readouterr().out.split() == ["tests/", "connectors/"]
    assert main([*common, "--print-files"]) == 0
    assert capsys.readouterr().out.split() == ["tests/test_page.py", "tests/test_total.py"]


def test_references_are_read_from_the_head_revision_not_the_checkout(repo):
    repo_dir, base = repo
    head = _commit(repo_dir, {"app/web/templates/_footer.html": "<footer>v2</footer>\n"})
    _commit(
        repo_dir,
        {
            "app/web/templates/page.html": "<main></main>\n",
            "src/report.py": "\n\n\n\n" + SOURCE,
        },
    )
    assert _select(repo_dir, base, head).tests == {"tests/test_page.py::test_page"}


def test_route_callers_are_found_in_the_head_revision_not_the_checkout(tmp_path):
    repo_dir = tmp_path / "routes"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    base = _commit(
        repo_dir,
        {
            "app/api/widgets.py": "from fastapi import APIRouter\n\nrouter = APIRouter(prefix='/api/widgets')\n",
            "tests/test_widget_calls.py": "def test_call(client):\n    client.get('/api/widgets/42/history')\n",
        },
    )
    head = _commit(
        repo_dir,
        {
            "app/api/widgets.py": "from fastapi import APIRouter\n\nrouter = APIRouter(prefix='/api/widgets')\n\n\n"
            "@router.get('/{widget_id}/history')\ndef history(widget_id):\n    return []\n"
        },
    )
    _commit(repo_dir, {"tests/test_widget_calls.py": "def test_call(client):\n    pass\n"})
    assert "tests/test_widget_calls.py" in _select(repo_dir, base, head, None).files


def _routes_module(count: int, extra_param: bool) -> str:
    lines = ["from fastapi import APIRouter", "", "router = APIRouter(prefix='/api/widgets')", ""]
    for number in range(count):
        signature = "flag=None, extra=None" if extra_param and number == 3 else "flag=None"
        lines += ["", f"@router.get('/kind{number}/list')", f"def kind{number}({signature}):", "    return []", ""]
    return "\n".join(lines)


def test_a_changed_route_of_a_file_with_many_routes_selects_the_tests_calling_that_route(tmp_path):
    repo_dir = tmp_path / "many_routes"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    base = _commit(
        repo_dir,
        {
            "app/api/widgets.py": _routes_module(14, False),
            "tests/test_kind_three.py": "def test_it(client):\n    client.get('/api/widgets/kind3/list')\n",
            "tests/test_kind_five.py": "def test_it(client):\n    client.get('/api/widgets/kind5/list')\n",
        },
    )
    head = _commit(repo_dir, {"app/api/widgets.py": _routes_module(14, True)})
    files = _select(repo_dir, base, head, None).files
    assert "tests/test_kind_three.py" in files
    assert "tests/test_kind_five.py" not in files


def test_a_deletion_only_edit_of_a_route_in_a_large_router_selects_the_tests_calling_it(tmp_path):
    repo_dir = tmp_path / "deleted_lines"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    base = _commit(
        repo_dir,
        {
            "app/api/widgets.py": _routes_module(14, False),
            "tests/test_kind_three.py": "def test_it(client):\n    client.get('/api/widgets/kind3/list')\n",
            "tests/test_kind_five.py": "def test_it(client):\n    client.get('/api/widgets/kind5/list')\n",
        },
    )
    source = _routes_module(14, False)
    deleted = _commit(
        repo_dir,
        {
            "app/api/widgets.py": source.replace(
                "@router.get('/kind3/list')\ndef kind3(flag=None):\n    return []\n", ""
            )
        },
    )
    assert "tests/test_kind_three.py" in _select(repo_dir, base, deleted, None).files
    assert "tests/test_kind_five.py" not in _select(repo_dir, base, deleted, None).files


def _pg_repo(tmp_path: Path) -> tuple[Path, str]:
    repo_dir = tmp_path / "pg"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    base = _commit(
        repo_dir,
        {
            "migrations/versions/0001_a.py": "def upgrade():\n    pass\n",
            "tests/db_pg/test_widgets_pg.py": "def test_w(): run('SELECT 1 FROM widgets')\n",
            "tests/db_pg/test_gadgets_pg.py": "def test_g(): run('SELECT 1 FROM gadgets')\n",
        },
    )
    return repo_dir, base


def test_a_migration_selects_the_tests_naming_its_tables_not_the_whole_postgres_tier(tmp_path):
    repo_dir, base = _pg_repo(tmp_path)
    migration = 'def upgrade():\n    op.add_column("widgets", sa.Column("size", sa.Integer()))\n'
    head = _commit(repo_dir, {"migrations/versions/0002_b.py": migration})
    files = _select(repo_dir, base, head, None).files
    assert "tests/db_pg/test_widgets_pg.py" in files
    assert "tests/db_pg/test_gadgets_pg.py" not in files


@pytest.mark.parametrize(
    "body",
    ["    op.execute(statement)\n", '    op.add_column("widgets", column)\n    op.drop_table(table)\n'],
)
def test_a_migration_whose_tables_cannot_all_be_read_runs_the_whole_postgres_tier(tmp_path, body):
    repo_dir, base = _pg_repo(tmp_path)
    head = _commit(repo_dir, {"migrations/versions/0002_b.py": f"def upgrade():\n{body}"})
    files = _select(repo_dir, base, head, None).files
    assert {"tests/db_pg/test_widgets_pg.py", "tests/db_pg/test_gadgets_pg.py"} <= files


def test_a_migration_on_a_table_named_by_many_tests_selects_every_test_naming_it_not_the_whole_postgres_tier(tmp_path):
    repo_dir, base = _pg_repo(tmp_path)
    crowd = {f"tests/test_crowd_{n}.py": "def test_c(): run('SELECT 1 FROM widgets')\n" for n in range(45)}
    base = _commit(repo_dir, {**crowd, "tests/db_pg/test_widgets_detach_api_pg.py": "def test_d(): repo().detach()\n"})
    migration = 'def upgrade():\n    op.add_column("widgets", sa.Column("size", sa.Integer()))\n'
    head = _commit(repo_dir, {"migrations/versions/0002_b.py": migration})
    selection = _select(repo_dir, base, head, None)
    assert "tests/db_pg/test_widgets_pg.py" in selection.files
    assert "tests/db_pg/test_gadgets_pg.py" not in selection.files
    assert set(crowd) <= selection.files
    assert "tests/db_pg/test_widgets_detach_api_pg.py" in selection.files


def test_test_data_selects_the_tests_naming_it_and_its_directory_only_when_none_does(repo):
    repo_dir, _ = repo
    base = _commit(
        repo_dir,
        {
            "tests/cases/test_reads.py": "def test_reads(): open('totals.csv')\n",
            "tests/cases/test_other.py": "def test_other(): pass\n",
        },
    )
    head = _commit(repo_dir, {"tests/cases/totals.csv": "a,b\n"})
    files = _select(repo_dir, base, head, None).files
    assert "tests/cases/test_reads.py" in files
    assert "tests/cases/test_other.py" not in files
    head = _commit(repo_dir, {"tests/cases/unnamed.csv": "a,b\n"})
    assert {"tests/cases/test_reads.py", "tests/cases/test_other.py"} <= _select(
        repo_dir, head + "~1", head, None
    ).files
    loaded = _commit(repo_dir, {"tests/cases/conftest.py": "ROWS = open('totals.csv')\n"})
    head = _commit(repo_dir, {"tests/cases/totals.csv": "a,b\n1,2\n"})
    assert {"tests/cases/test_reads.py", "tests/cases/test_other.py"} <= _select(repo_dir, loaded, head, None).files


QUARANTINE = """{{
  "default_owner": "owner",
  "entries": [{entries}]
}}
"""


def _entry(test: str) -> str:
    return f'{{"test": "{test}", "reason": "flaky", "added": "2026-10-16", "issue": "#1"}}'


def test_a_harness_file_in_the_tests_root_selects_only_the_tests_that_name_it(repo):
    repo_dir, _ = repo
    base = _commit(
        repo_dir,
        {
            "tests/test_value_ratchet_frozen.json": "{}\n",
            "tests/test_ratchet.py": 'FROZEN = "tests/test_value_ratchet_frozen.json"\n\n\ndef test_ratchet(): pass\n',
        },
    )
    head = _commit(repo_dir, {"tests/test_value_ratchet_frozen.json": '{"a": 1}\n'})
    selection = _select(repo_dir, base, head, None)
    assert "tests/test_ratchet.py" in selection.files
    assert not {"tests/test_total.py", "tests/test_page.py"} & selection.files
    assert not selection.full
    _git(repo_dir, "mv", "tests/test_value_ratchet_frozen.json", "tests/ratchet_baseline.json")
    _git(repo_dir, "commit", "-q", "-m", "rename")
    renamed = _git(repo_dir, "rev-parse", "HEAD")
    assert "tests/test_ratchet.py" in _select(repo_dir, head, renamed, None).files


def test_removing_a_quarantine_entry_selects_the_test_file_it_held(repo):
    repo_dir, _ = repo
    held = "tests/test_page.py::test_page"
    kept = "tests/test_kept.py::test_kept"
    base = _commit(
        repo_dir,
        {
            "tests/quarantine.json": QUARANTINE.format(entries=f"{_entry(held)}, {_entry(kept)}"),
            "tests/test_kept.py": "def test_kept(): pass\n",
        },
    )
    head = _commit(repo_dir, {"tests/quarantine.json": QUARANTINE.format(entries=_entry(kept))})
    selection = _select(repo_dir, base, head, None)
    assert "tests/test_page.py" in selection.files
    assert not {"tests/test_kept.py", "tests/test_total.py"} & selection.files


def test_a_data_file_in_a_test_subdirectory_still_selects_its_directory(repo):
    repo_dir, _ = repo
    base = _commit(
        repo_dir,
        {
            "tests/fixtures/sample.csv": "a\n",
            "tests/fixtures/test_sample.py": "def test_sample(): pass\n",
        },
    )
    head = _commit(repo_dir, {"tests/fixtures/sample.csv": "a\n1\n"})
    selection = _select(repo_dir, base, head, None)
    assert "tests/fixtures/test_sample.py" in selection.files
    assert "tests/test_total.py" not in selection.files


def test_a_hot_scope_runs_its_close_tests_and_one_sampled_test_per_area_only_in_the_pull_request_lane(
    tmp_path, monkeypatch
):
    monkeypatch.setitem(load_rules()["hot_scopes"], "close_footprint", 1)
    repo_dir = tmp_path / "hot"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    source = "def hub(value):\n    return value\n\n\ndef leaf(value):\n    return hub(value)\n"
    far = [f"tests/test_{area}.py::test_{area}_{n}" for area in ("alpha", "beta") for n in range(10)]
    tests = ["tests/test_hub.py::test_direct", "tests/test_gamma.py::test_unit", *far]
    base = _commit(
        repo_dir,
        {
            "src/hub.py": source,
            "tests/test_hub.py": "from src.hub import hub\n\n\ndef test_direct():\n    assert hub(1) == 1\n",
            "tests/test_gamma.py": "def test_unit(): pass\n",
            "tests/test_alpha.py": "".join(f"def test_alpha_{n}(): pass\n" for n in range(10)),
            "tests/test_beta.py": "".join(f"def test_beta_{n}(): pass\n" for n in range(10)),
        },
    )
    coverage_map = {
        **MAP,
        "tests": tests,
        "files": {"src/hub.py": {"<module>": [], "hub": list(range(len(tests))), "leaf": [0, *range(2, len(tests))]}},
    }
    head = _commit(repo_dir, {"src/hub.py": source.replace("return value", "return value + 0")})

    whole = Selector(Repo(repo_dir, base, head), coverage_map).run()
    sampled = Selector(Repo(repo_dir, base, head), coverage_map, sample_hot_scopes=True).run()

    assert whole.tests == set(tests)
    assert {"tests/test_hub.py::test_direct", "tests/test_gamma.py::test_unit"} <= sampled.tests
    assert sorted(t.split("::", 1)[0] for t in sampled.tests & set(far)) == [
        "tests/test_alpha.py",
        "tests/test_beta.py",
    ]
    assert sampled.hot == {"src/hub.py::hub": {"covering": len(tests), "close": 2}}
    again = Selector(Repo(repo_dir, base, head), coverage_map, sample_hot_scopes=True).run()
    assert again.tests == sampled.tests
    _git(repo_dir, "rm", "-q", "src/hub.py")
    _git(repo_dir, "commit", "-q", "-m", "delete")
    deleted = Selector(Repo(repo_dir, base, _git(repo_dir, "rev-parse", "HEAD")), coverage_map, True).run()
    assert deleted.tests == set(tests)


def test_map_filter_drops_hub_scopes_and_names_the_phase():
    from scripts.ci.coverage_map import context_phase, drop_hub_scopes

    assert context_phase("tests/test_a.py::test_x|setup") == "setup"
    assert context_phase("tests/test_a.py::test_x") == ""
    tests = [f"tests/test_{index}.py::test_a" for index in range(20)]
    files = {"src/mod.py": {"hub": list(range(20)), "rare": [1, 2], "<module>": []}}
    assert drop_hub_scopes(files, tests, 0.10) == 1
    assert files["src/mod.py"] == {"hub": [], "rare": [1, 2], "<module>": []}


def test_a_python_change_selects_the_named_whole_tree_guards_and_no_other_source_scanner(tmp_path):
    repo_dir = tmp_path / "guards"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    base = _commit(
        repo_dir,
        {
            "src/mod.py": "X = 1\n",
            "tests/test_backend_split_guard.py": "def test_guard(): pass\n",
            "tests/test_other_scanner.py": "def test_scan():\n    list(Path('.').rglob('*.py'))\n",
            "tests/test_cli_auth_status.py": "def test_the_server_and_cli_literal_cannot_silently_drift(): pass\n\n\n"
            "def test_status(): pass\n",
        },
    )
    head = _commit(repo_dir, {"src/mod.py": "X = 2\n"})
    selection = _select(repo_dir, base, head, None)
    assert "tests/test_backend_split_guard.py" in selection.files
    assert "tests/test_other_scanner.py" not in selection.files
    assert (
        "tests/test_cli_auth_status.py::test_the_server_and_cli_literal_cannot_silently_drift"
        in selection.pytest_args()
    )
    assert "tests/test_cli_auth_status.py" not in selection.files


def test_the_pairwise_roundtrip_runs_only_when_a_migration_changes(tmp_path):
    repo_dir = tmp_path / "roundtrip"
    repo_dir.mkdir()
    _git(repo_dir, "init", "-q", "-b", "main")
    _git(repo_dir, "config", "user.email", "ci@example.com")
    _git(repo_dir, "config", "user.name", "CI Test")
    roundtrip = "tests/db_pg/test_alembic_roundtrip.py"
    base = _commit(
        repo_dir,
        {
            "src/db_pg.py": "X = 1\n",
            "migrations/versions/0001_a.py": "def upgrade():\n    pass\n",
            roundtrip: "def test_full_chain_roundtrip(): pass\n\n\ndef test_pairwise_roundtrip(): pass\n",
        },
    )
    model = _commit(repo_dir, {"src/db_pg.py": "X = 2\n"})
    held = _select(repo_dir, base, model, None)
    assert held.pytest_args() == [f"{roundtrip}::test_full_chain_roundtrip"]
    migration = _commit(repo_dir, {"migrations/versions/0002_b.py": "def upgrade():\n    pass\n"})
    assert roundtrip in _select(repo_dir, model, migration, None).files
