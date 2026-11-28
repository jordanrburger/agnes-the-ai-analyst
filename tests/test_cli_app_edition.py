from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import click
import httpx
import pytest
import typer
from click.testing import CliRunner
from typer.main import get_command

from cli.commands.notifications import notifications_app
from cli.main import main
from tests._cli import app_edition_exclusions_blocked


@pytest.fixture
def app_bundle(tmp_path, monkeypatch):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "agnes-app-bundle.json").write_text(json.dumps({"edition": "app"}), encoding="utf-8")
    monkeypatch.setattr(sys, "prefix", str(bundle))
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    return bundle


def _run_main(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["agnes", *argv])
    try:
        main()
    except SystemExit as exc:
        code = exc.code or 0
    else:
        code = 0
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _command_tree(command, path=()):
    yield list(path), command
    if isinstance(command, click.Group):
        context = click.Context(command, info_name="agnes")
        for name in command.list_commands(context):
            child = command.get_command(context, name)
            if child is not None:
                yield from _command_tree(child, (*path, name))


def test_help_for_the_whole_command_tree_needs_none_of_the_packages_the_app_edition_leaves_out(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")

    with app_edition_exclusions_blocked(fresh_modules=True, only_current_thread=True) as attempts:
        import cli.main as fresh_main

        root = get_command(fresh_main.app)
        failures = []
        for path, _ in _command_tree(root):
            result = CliRunner().invoke(root, [*path, "--help"])
            if result.exit_code != 0:
                failures.append((path, repr(result.exception)))

    assert not attempts, "\n".join(f"{package} imported via {chain}" for chain, package in attempts)
    assert not failures


@pytest.mark.parametrize(
    "argv, command, as_json",
    [
        (["query", "select 1", "--json"], "query", True),
        (["query", "select 1", "--format", "json"], "query", True),
        (["query", "select 1", "-f", "json"], "query", True),
        (["admin", "group", "list", "--json"], "admin group list", True),
        (["profile", "remove", "work", "--json"], "profile remove", True),
        (["query", "--", "--json"], "query", False),
    ],
)
def test_a_command_outside_the_app_cli_fails_with_a_typed_error_before_it_runs(
    app_bundle, monkeypatch, capsys, argv, command, as_json
):
    code, out, err = _run_main(monkeypatch, capsys, *argv)

    assert code == 1
    if as_json:
        body = json.loads(out)
        assert body["error"] == "command_unavailable_in_app"
        assert body["command"] == command
    else:
        assert not out
        assert command in err


def test_the_stdio_mcp_fast_path_never_serves_from_the_app_cli(app_bundle, monkeypatch):
    import cli.mcp.server  # noqa: F401
    from cli import main as cli_main

    monkeypatch.setattr(sys, "argv", ["agnes", "mcp"])
    served: list[int] = []
    monkeypatch.setattr("cli.mcp.server.run", lambda: served.append(1))

    assert cli_main._stdio_server_fast_path() is False
    assert served == []


def test_the_commands_the_app_runs_and_every_help_page_are_not_refused(app_bundle, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("AGNES_TOKEN", raising=False)
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(tmp_path))

    code, out, _ = _run_main(monkeypatch, capsys, "status", "--json")
    assert code == 0
    assert json.loads(out)["signed_in"] is False

    code, out, _ = _run_main(monkeypatch, capsys, "profile", "list", "--json")
    assert code == 0
    assert "profiles" in json.loads(out)

    code, _, _ = _run_main(monkeypatch, capsys, "query", "--help")
    assert code == 0


@pytest.fixture
def probe_importing_an_excluded_package():
    @notifications_app.command("probe")
    def probe(as_json: bool = typer.Option(False, "--json")):
        import pyarrow  # noqa: F401

    yield
    notifications_app.registered_commands[:] = [
        c for c in notifications_app.registered_commands if c.callback is not probe
    ]


def test_a_missing_excluded_module_in_a_supported_command_is_reported_as_a_packaging_defect(
    app_bundle, probe_importing_an_excluded_package, monkeypatch, capsys
):
    with app_edition_exclusions_blocked(only_current_thread=True):
        code, out, _ = _run_main(monkeypatch, capsys, "notifications", "probe", "--json")

    assert code == 1
    body = json.loads(out)
    assert body["error"] == "app_bundle_incomplete"
    assert body["command"] == "notifications probe"


def _route_cli_through(monkeypatch, target):
    real_send = httpx.Client.send

    def forward_to_app(request):
        reply = target.request(request.method, str(request.url), headers=request.headers, content=request.read())
        headers = [
            (name, value)
            for name, value in reply.headers.multi_items()
            if name.lower() not in ("content-encoding", "content-length")
        ]
        return httpx.Response(reply.status_code, headers=headers, content=reply.content, request=request)

    def send(self, request, **kwargs):
        if isinstance(target, httpx.Client):
            return real_send(target, request, **kwargs)
        response = forward_to_app(request)
        if not kwargs.get("stream"):
            response.read()
        return response

    monkeypatch.setattr(httpx.Client, "send", send)


def _last_error_log():
    root = Path(os.environ["AGNES_CONFIG_DIR"])
    return "\n".join(path.read_text(encoding="utf-8") for path in sorted(root.rglob("last-error.log")))


def _run_desktop_form(monkeypatch, capsys, *argv):
    with app_edition_exclusions_blocked(only_current_thread=True) as attempts:
        code, out, err = _run_main(monkeypatch, capsys, *argv)
    assert not attempts, "\n".join(f"{package} imported via {chain}" for chain, package in attempts)
    assert code == 0, f"agnes {' '.join(argv)} exited {code}: {out}{err}\n{_last_error_log()}"
    return out


def test_the_desktops_server_workflows_complete_against_the_real_app_without_the_excluded_packages(
    app_bundle, seeded_app, tmp_path, monkeypatch, capsys
):
    client = seeded_app["client"]
    admin = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    _route_cli_through(monkeypatch, client)
    monkeypatch.setenv("AGNES_SERVER", "http://testserver")
    monkeypatch.setenv("AGNES_TOKEN", seeded_app["admin_token"])
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    monkeypatch.setenv("AGNES_LOCAL_DIR", str(workspace))
    created = client.post("/api/v1/agents", json={"name": "Support Bot", "slug": "support-bot"}, headers=admin)
    assert created.status_code == 201, created.text
    notes = tmp_path / "pricing-notes.txt"
    notes.write_text("quarterly pricing notes\n", encoding="utf-8")
    roadmap = tmp_path / "roadmap.txt"
    roadmap.write_text("next quarter roadmap\n", encoding="utf-8")

    def desktop(*argv):
        return json.loads(_run_desktop_form(monkeypatch, capsys, *argv))

    me = desktop("whoami", "--json")
    assert me["source"] == "server"
    assert me["email"] == "admin@test.com"
    assert desktop("auth", "status", "--json")["verified"] is True

    empty = desktop("status", "--json")
    assert empty["initialized"] is False
    assert empty["parquet_tables"] == 0
    assert empty["signed_in"] is True

    assert "support-bot" in [row["slug"] for row in desktop("agent", "list", "--json")]

    uploaded = desktop("library", "upload", str(notes), "--json")
    assert uploaded["row"]["kind"] == "files"
    assert uploaded["row"]["name"] == "pricing-notes"
    desktop("library", "upload", str(roadmap), "--json")

    first_page = desktop("library", "list", "--limit", "1", "--json")
    first_rows = [row for tab in first_page["tabs"] for section in tab["sections"] for row in section["rows"]]
    assert len(first_rows) == 1
    assert first_page["next_cursor"]
    second_page = desktop("library", "list", "--limit", "1", "--cursor", first_page["next_cursor"], "--json")
    second_rows = [row for tab in second_page["tabs"] for section in tab["sections"] for row in section["rows"]]
    assert second_rows
    assert second_rows[0]["key"] != first_rows[0]["key"]

    shown = desktop("library", "show", "files", uploaded["row"]["id"], "--json")
    assert shown["row"]["id"] == uploaded["row"]["id"]

    assert desktop("search", "--limit", "5", "--json", "--", "pricing")["source"] == "server"

    (workspace / "server" / "parquet").mkdir(parents=True)
    (workspace / "server" / "parquet" / "orders.parquet").write_bytes(b"PAR1")
    (workspace / "user" / "duckdb").mkdir(parents=True)
    (workspace / "user" / "duckdb" / "analytics.duckdb").write_bytes(b"duckdb")
    (workspace / ".claude").mkdir()
    (workspace / ".claude" / "init-complete").write_text("", encoding="utf-8")
    synced = desktop("status", "--json")
    assert synced["initialized"] is True
    assert synced["parquet_tables"] == 1
    assert synced["duckdb_exists"] is True
    assert synced["last_synced"]


def test_the_desktops_file_and_inbox_workflows_complete_without_the_excluded_packages(
    app_bundle, tmp_path, monkeypatch, capsys
):
    report = b"region,total\nnorth,10\n" * 20000
    posted = []

    def server(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/notifications/unread-count":
            return httpx.Response(200, json={"count": 3, "needs_you": 1, "needs_you_new": 1, "updates_unread": 2})
        if request.url.path == "/api/chat/suggestions":
            return httpx.Response(200, json={"items": [{"label": "Show revenue", "description": "Last quarter"}]})
        if request.url.path == "/api/chat/sessions/chat-1/files/download":
            assert request.url.params["path"] == "reports/q3.csv"
            return httpx.Response(200, content=report, headers={"content-type": "text/csv"})
        if request.url.path == "/api/v1/chat-channel-threads/thread-1/messages" and request.method == "POST":
            posted.append(json.loads(request.content))
            return httpx.Response(201, json={"message": {"id": "msg-1", "seq": 4}, "turn": None})
        return httpx.Response(404, json={"detail": f"unexpected {request.method} {request.url.path}"})

    _route_cli_through(monkeypatch, httpx.Client(transport=httpx.MockTransport(server), base_url="http://testserver"))
    monkeypatch.setenv("AGNES_SERVER", "http://testserver")
    monkeypatch.setenv("AGNES_TOKEN", "token-for-tests")

    counts = json.loads(_run_desktop_form(monkeypatch, capsys, "notifications", "count", "--json"))
    assert counts["count"] == 3
    assert counts["source"] == "server"

    suggestions = json.loads(_run_desktop_form(monkeypatch, capsys, "chat", "suggestions", "--json"))
    assert suggestions["items"][0]["label"] == "Show revenue"

    destination = tmp_path / "q3.csv"
    _run_desktop_form(
        monkeypatch,
        capsys,
        "chat",
        "sessions",
        "files",
        "download",
        "chat-1",
        "reports/q3.csv",
        "--to",
        str(destination),
        "--force",
    )
    assert destination.read_bytes() == report

    message = tmp_path / "message.txt"
    message.write_text("Please summarise the Q3 report.", encoding="utf-8")
    sent = json.loads(
        _run_desktop_form(monkeypatch, capsys, "channel", "post", "--file", str(message), "--json", "--", "thread-1")
    )
    assert sent["message"]["id"] == "msg-1"
    assert posted == [{"text": "Please summarise the Q3 report.", "mention_agent": False}]
