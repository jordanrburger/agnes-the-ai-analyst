from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.dev import feature_coverage as fc

FILES = {
    "app/api/widgets.py": """
from fastapi import APIRouter

router = APIRouter(prefix="/api/widgets")


@router.get("")
def list_widgets():
    return helper()


@router.post("/{widget_id}/archive")
def archive(widget_id: str):
    return widget_id


def helper():
    return []
""",
    "app/api/models.py": "class Widget:\n    def label(self):\n        return 'w'\n",
    "app/api/_private.py": "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/x')\ndef x():\n    return 1\n",
    "app/api/mcp/foundation_tools.py": """
def register_foundation_tools(mcp):
    tool = mcp.tool

    @tool(read_only=True)
    async def widget_search(q: str):
        return q

    @tool(name="widget_get")
    async def get_widget(widget_id: str):
        return widget_id

    async def _helper():
        return None
""",
    "app/web/server_routes.py": """
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter()


@router.get("/widgets", response_class=HTMLResponse)
def widgets_page():
    return ""


@router.post("/widgets", response_class=HTMLResponse)
def widgets_post():
    return ""


@router.get("/healthz")
def healthz():
    return {}
""",
    "web/pages/admin.widgets.{widget_id}.json": json.dumps(
        {"path": "/admin/widgets/{widget_id}", "route": {"spa": True}}
    ),
    "web/pages/widgets.json": json.dumps({"path": "/widgets", "route": {"spa": False}}),
    "web/pages/healthz.json": json.dumps({"path": "/healthz", "gate": {}}),
    "web/src/routes/admin/widgets_.$widget_id.tsx": "export const Route = null\n",
    "app/worker/kinds.py": """
def _run_sync(payload):
    from app.worker.kinds_sync import run_sync

    return run_sync(payload)


register_kind(JobKind(name="widget-sync", handler=_run_sync))
""",
    "app/worker/kinds_sync.py": "def run_sync(payload):\n    return payload\n",
    "cli/main.py": """
import typer

from cli.commands.ping import ping
from cli.commands.widget import widget_app

app = typer.Typer()
app.add_typer(widget_app, name="widget")
app.add_typer(widget_app, name="widgets", hidden=True)
app.command("ping")(ping)
""",
    "cli/commands/widget.py": """
import typer

widget_app = typer.Typer()


@widget_app.command("list")
def list_cmd():
    return format_row()


def format_row():
    return ""
""",
    "cli/commands/ping.py": "def ping():\n    return 'pong'\n",
    "cli/commands/helpers.py": "def shared():\n    return 1\n",
    "connectors/acme/__init__.py": "",
    "connectors/acme/client.py": "def fetch():\n    return []\n",
    "connectors/acme/tests/test_client.py": "def test_fetch():\n    assert True\n",
    "tests/test_widgets_api.py": 'def test_archive(client):\n    client.post("/api/widgets/w1/archive")\n',
    "tests/test_cli_ping.py": 'def test_ping(runner, app):\n    runner.invoke(app, ["ping"])\n',
    "tests/test_mcp_widgets.py": 'def test_search(mcp):\n    mcp.call("widget_search")\n',
    "tests/test_jobs.py": 'def test_sync(queue):\n    queue.enqueue("widget-sync")\n',
    "tests/test_sweep.py": 'NAMES = ["/api/widgets", "/widgets", "/admin/widgets/{widget_id}", "/api/widgets/{id}/archive", "widget-sync"]\n',
}

NAMES = [
    "api: widgets",
    "cli: agnes widget",
    "cli: agnes ping",
    "connector: acme",
    "mcp: widget_get",
    "mcp: widget_search",
    "page: /admin/widgets/{widget_id}",
    "page: /widgets",
    "job: widget-sync",
]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for rel, text in FILES.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text)
    monkeypatch.setattr(fc, "PROXY_SWEEP_LIMIT", 3)
    return tmp_path


@pytest.mark.parametrize(
    ("name", "files", "entries", "functions"),
    [
        (
            "api: widgets",
            ["app/api/widgets.py"],
            ["app/api/widgets.py::archive", "app/api/widgets.py::list_widgets"],
            ["app/api/widgets.py::archive", "app/api/widgets.py::helper", "app/api/widgets.py::list_widgets"],
        ),
        (
            "cli: agnes widget",
            ["cli/commands/widget.py"],
            ["cli/commands/widget.py::list_cmd"],
            ["cli/commands/widget.py::format_row", "cli/commands/widget.py::list_cmd"],
        ),
        ("cli: agnes ping", ["cli/commands/ping.py"], ["cli/commands/ping.py::ping"], ["cli/commands/ping.py::ping"]),
        (
            "connector: acme",
            ["connectors/acme/__init__.py", "connectors/acme/client.py"],
            [],
            ["connectors/acme/client.py::fetch"],
        ),
        (
            "mcp: widget_get",
            ["app/api/mcp/foundation_tools.py"],
            [],
            ["app/api/mcp/foundation_tools.py::register_foundation_tools.<locals>.get_widget"],
        ),
        ("page: /widgets", ["app/web/server_routes.py", "web/pages/widgets.json"], [], ["app/web/server_routes.py::widgets_page"]),
        (
            "page: /admin/widgets/{widget_id}",
            ["web/pages/admin.widgets.{widget_id}.json", "web/src/routes/admin/widgets_.$widget_id.tsx"],
            [],
            [],
        ),
        (
            "job: widget-sync",
            ["app/worker/kinds.py", "app/worker/kinds_sync.py"],
            [],
            ["app/worker/kinds.py::_run_sync", "app/worker/kinds_sync.py::run_sync"],
        ),
    ],
)
def test_registry_is_derived_from_the_code(
    repo: Path, name: str, files: list[str], entries: list[str], functions: list[str]
) -> None:
    features = {f.name: f for f in fc.build_registry(repo)}

    assert sorted(features) == sorted(NAMES)
    assert (features[name].files, features[name].entries, features[name].functions) == (files, entries, functions)


def _trace(repo: Path, *functions: str) -> set[str]:
    path = repo / "traces/feature-trace-main-1/feature-trace.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"functions": list(functions), "count": len(functions)}))
    traced, count = fc.load_traces(repo / "traces")
    assert count == 1
    return traced


@pytest.mark.parametrize(
    ("traced", "expected"),
    [
        (
            None,
            {
                "api: widgets": (True, "proxy"),
                "cli: agnes widget": (False, "proxy"),
                "cli: agnes ping": (True, "proxy"),
                "connector: acme": (True, "proxy"),
                "mcp: widget_get": (False, "proxy"),
                "mcp: widget_search": (True, "proxy"),
                "page: /admin/widgets/{widget_id}": (False, "proxy"),
                "page: /widgets": (False, "proxy"),
                "job: widget-sync": (True, "proxy"),
            },
        ),
        (
            [
                "app/api/widgets.py::helper",
                "cli/commands/ping.py::ping",
                "connectors/acme/client.py::fetch",
                "app/api/mcp/foundation_tools.py::register_foundation_tools.<locals>.get_widget",
                "app/worker/kinds_sync.py::run_sync",
            ],
            {
                "api: widgets": (False, "precise"),
                "cli: agnes widget": (False, "precise"),
                "cli: agnes ping": (True, "precise"),
                "connector: acme": (True, "precise"),
                "mcp: widget_get": (True, "precise"),
                "mcp: widget_search": (False, "precise"),
                "page: /admin/widgets/{widget_id}": (False, "proxy"),
                "page: /widgets": (False, "precise"),
                "job: widget-sync": (True, "precise"),
            },
        ),
    ],
)
def test_coverage_from_trace_or_proxy(repo: Path, traced: list[str] | None, expected: dict) -> None:
    report = fc.coverage_report(repo, None if traced is None else _trace(repo, *traced))

    assert {f["name"]: (f["covered"], f["method"]) for f in report["features"]} == expected
    assert (report["summary"]["features"], report["summary"]["covered"]) == (9, 5 if traced is None else 4)


def test_route_counts_and_partial_traces(repo: Path) -> None:
    report = fc.coverage_report(repo, _trace(repo, "app/api/widgets.py::list_widgets"), traces=1, expected=2)
    widgets = next(f for f in report["features"] if f["name"] == "api: widgets")

    assert (widgets["covered"], widgets["functions_ran"], widgets["routes_ran"], widgets["routes_total"]) == (
        True,
        1,
        1,
        2,
    )
    assert "Partial: 1 of 2 shard traces were found." in fc.render_summary(report)


def test_feature_answer_by_path(repo: Path) -> None:
    lines, _ = fc.answer(
        repo,
        ["app/api/widgets.py", "cli/commands/widget.py", "web/src/routes/admin/widgets_.$widget_id.tsx"],
        False,
        False,
    )

    assert lines == [
        f"source: static proxy ({fc.PROXY_RULE}); no coverage artifact: --proxy was given",
        "api: widgets",
        "  covered (proxy: tests/test_widgets_api.py)",
        f"  {fc.ADVICE_COVERED}",
        "cli: agnes widget",
        "  not covered (proxy: no test file names it)",
        f"  {fc.ADVICE_UNCOVERED}",
        "page: /admin/widgets/{widget_id}",
        "  not covered (proxy: no test file names it)",
        f"  {fc.ADVICE_UNCOVERED}",
    ]


TRACE_PROJECT = {
    "pytest.ini": "[pytest]\n",
    "app/__init__.py": "",
    "app/widget.py": "def double(x):\n    return 2 * x\n",
    "test_widget.py": "from app.widget import double\n\n\ndef test_double():\n    assert double(2) == 4\n",
}


@pytest.mark.parametrize(
    ("conftest", "trace_path", "error"),
    [
        pytest.param("", "out/trace.json", None, id="writes-trace"),
        pytest.param("", "blocker/trace.json", "writing", id="unwritable-trace-path"),
        pytest.param(
            "import sys\nfor tool in (3, 4):\n    sys.monitoring.use_tool_id(tool, 'other')\n",
            "out/trace.json",
            "sys.monitoring tool ids are all taken",
            id="tool-ids-taken",
        ),
    ],
)
def test_feature_trace_never_changes_the_test_outcome(
    tmp_path: Path, conftest: str, trace_path: str, error: str | None
) -> None:
    for name, text in {**TRACE_PROJECT, "conftest.py": conftest}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    (tmp_path / "blocker").write_text("")
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "GITHUB_ACTIONS", "PYTEST_ADDOPTS"}}
    env.update(AGNES_FEATURE_TRACE=str(tmp_path / trace_path), PYTHONPATH=str(Path(__file__).resolve().parents[1]))

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "scripts.dev.feature_trace", "-n", "1", "-p", "no:cacheprovider", "-q"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert (result.returncode, "1 passed" in result.stdout) == (0, True), result.stdout + result.stderr
    trace = tmp_path / trace_path
    if error is None:
        assert json.loads(trace.read_text())["functions"] == ["app/widget.py::double"]
        assert "agnes-feature-trace" not in result.stderr
    else:
        assert not trace.exists()
        assert "agnes-feature-trace:" in result.stderr and error in result.stderr
