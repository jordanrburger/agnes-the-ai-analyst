from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts.ci.coverage_select import Repo, Selection, Selector, main

SOURCE = """LIMIT = 5


def total(rows):
    return sum(rows)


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
    head = _commit(repo_dir, {"src/report.py": SOURCE.replace("sum(rows)", "sum(rows) + 1")})
    selection = _select(repo_dir, base, head)
    assert selection.tests == {"tests/test_total.py::test_total"}
    assert not selection.full


def test_a_module_level_change_widens_to_every_test_covering_the_file(repo):
    repo_dir, base = repo
    head = _commit(repo_dir, {"src/report.py": SOURCE.replace("LIMIT = 5", "LIMIT = 6")})
    assert _select(repo_dir, base, head).tests == set(TESTS)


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
