"""``agnes admin sharepoint`` must only send requests a router actually serves.

``tests/test_cli_admin_sharepoint.py`` replaces ``api_get`` / ``api_patch`` /
``api_post`` at the module boundary, so the path a command sends is never
resolved against anything. Three commands (``acl map-site-group``,
``facts-config --cache-user-turn`` and its sibling levers, ``crawl-config
--schedule``) read the connection with ``GET /api/admin/sharepoint/connections/
{id}`` before their PATCH, and no router serves that path. The web router's
``GET /{full_path:path}`` catch-all answered it, so each command exited 1 with
"Page not found" while every mocked test stayed green.

Two layers, because the two failures are different:

* ``TestPreReadsAgainstTheRealApp`` runs those commands through ``CliRunner``
  against the real in-process app and asserts what ended up STORED, which is
  the only thing that proves the pre-read returned the current value rather
  than merely succeeding (a read that came back empty would exit 0 and wipe
  the override the command exists to preserve).
* ``TestEveryCliPathIsServed`` is the class-level guard: every path the module
  hands to an ``api_*`` helper must resolve to a real route.
"""

from __future__ import annotations

import ast
import difflib
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from starlette.routing import Match, Route
from typer.testing import CliRunner

from cli.main import app as cli_app

ROOT = Path(__file__).resolve().parents[1]
CLI_FILE = ROOT / "cli" / "commands" / "admin_sharepoint.py"

runner = CliRunner()


@pytest.fixture(autouse=True)
def _cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    # `admin_sharepoint`'s router, home of the acl-site-group-map PATCH, answers 409 `feature_disabled` without
    # it. `admin_extraction`'s, which serves facts-config and crawl-config, is deliberately ungated.
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")


@pytest.fixture
def admin_cli(seeded_app, monkeypatch):
    """The real ``agnes`` CLI, with every HTTP call answered by the real
    in-process app as the seeded admin.

    ``get_client`` is the seam ``api_get`` / ``api_patch`` / ``api_post`` all go
    through. The stand-in never enters the ``TestClient``: doing so would run the
    ASGI lifespan, which the shared app cannot do twice (see ``seeded_app``).
    """
    client = seeded_app["client"]
    client.headers["Authorization"] = f"Bearer {seeded_app['admin_token']}"

    class _InProcess:
        def __enter__(self):
            return client

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr("cli.client.get_client", lambda timeout=30.0: _InProcess())

    def run(*args: str):
        return runner.invoke(cli_app, ["admin", "sharepoint", *args])

    return SimpleNamespace(run=run, client=client)


def _make_connection(client, name: str) -> str:
    resp = client.post(
        "/api/admin/source-connections",
        json={"name": name, "source_type": "sharepoint", "config": {"tenant_id": "tenant-1", "client_id": "client-1"}},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _make_group(client, name: str) -> str:
    resp = client.post("/api/admin/groups", json={"name": name})
    assert resp.status_code == 201, resp.text
    return resp.json()["id"]


def _stored_config(connection_id: str) -> dict:
    from src.repositories import source_connections_repo

    return source_connections_repo().get(connection_id)["config"]


class TestPreReadsAgainstTheRealApp:
    def test_map_site_group_adds_to_the_map_instead_of_replacing_it(self, admin_cli):
        """The underlying PATCH replaces the WHOLE map, which is why the command reads it first."""
        conn = _make_connection(admin_cli.client, "acl-add")
        owners = _make_group(admin_cli.client, "owners-team")
        members = _make_group(admin_cli.client, "members-team")

        first = admin_cli.run("acl", "map-site-group", conn, "--site-group", "Owners", "--group", owners)
        second = admin_cli.run("acl", "map-site-group", conn, "--site-group", "Members", "--group", members)

        assert first.exit_code == 0, first.output
        assert second.exit_code == 0, second.output
        assert _stored_config(conn)["acl_site_group_map"] == {"Owners": [owners], "Members": [members]}

    def test_a_group_deleted_after_it_was_mapped_refuses_the_edit_and_writes_nothing(self, admin_cli):
        """Known limitation, tracked in keboola/agnes-the-ai-analyst#2921: deleting an Agnes group leaves its id in
        the connection's map, and the PATCH re-validates the WHOLE map, so an unrelated edit is refused. What this
        pins is that the refusal is clean: the command reports the error and the stored map is untouched, never
        half-written or wiped."""
        client = admin_cli.client
        conn = _make_connection(client, "acl-stale")
        gone = _make_group(client, "soon-gone-team")
        live = _make_group(client, "still-here-team")
        assert admin_cli.run("acl", "map-site-group", conn, "--site-group", "Owners", "--group", gone).exit_code == 0
        assert client.delete(f"/api/admin/groups/{gone}").status_code == 204

        result = admin_cli.run("acl", "map-site-group", conn, "--site-group", "Members", "--group", live)

        assert result.exit_code == 1
        assert "invalid_group_id" in result.output
        assert _stored_config(conn)["acl_site_group_map"] == {"Owners": [gone]}

    def test_facts_config_lever_only_calls_keep_the_retry_override(self, admin_cli):
        """``retry_mode`` means "omitted == cleared" on the endpoint, so a call that only sets
        or clears ``cache_user_turn`` must re-send the stored value it just read."""
        conn = _make_connection(admin_cli.client, "facts-cache")
        set_retry = admin_cli.run("facts-config", conn, "--retry-mode", "always")

        set_cache = admin_cli.run("facts-config", conn, "--cache-user-turn")
        after_set = _stored_config(conn)["extraction"]["facts"]
        clear_cache = admin_cli.run("facts-config", conn, "--clear-cache-user-turn")

        assert set_retry.exit_code == 0, set_retry.output
        assert set_cache.exit_code == 0, set_cache.output
        assert after_set == {"retry_mode": "always", "cache_user_turn": True}
        assert clear_cache.exit_code == 0, clear_cache.output
        assert _stored_config(conn)["extraction"]["facts"] == {"retry_mode": "always"}

    def test_crawl_config_schedule_only_call_keeps_the_min_modified_filter(self, admin_cli):
        """Same contract for ``min_modified``: a ``--schedule``-only call re-sends the stored filter."""
        conn = _make_connection(admin_cli.client, "crawl-schedule")
        set_filter = admin_cli.run("crawl-config", conn, "--min-modified", "2024-01-31")

        schedule_only = admin_cli.run("crawl-config", conn, "--schedule", "daily 03:00")

        assert set_filter.exit_code == 0, set_filter.output
        assert schedule_only.exit_code == 0, schedule_only.output
        assert _stored_config(conn)["extraction"]["crawl"] == {"min_modified": "2024-01-31", "schedule": "daily 03:00"}

    @pytest.mark.parametrize(
        "args",
        [
            ("acl", "map-site-group", "no-such-connection", "--site-group", "Members", "--group", "g1"),
            ("facts-config", "no-such-connection", "--cache-user-turn"),
            ("crawl-config", "no-such-connection", "--schedule", "off"),
        ],
        ids=["acl-map-site-group", "facts-config", "crawl-config"],
    )
    def test_an_unknown_connection_is_reported_as_one(self, admin_cli, args):
        """The pre-read is where an unknown id surfaces first, so what it prints is the
        user's only clue. "Page not found" says the route is missing, not the connection."""
        result = admin_cli.run(*args)

        assert result.exit_code == 1, result.output
        assert "connection_not_found" in result.output

    def test_the_read_returns_the_config_keys_the_pre_reads_index_into(self, admin_cli):
        """The contract the three pre-reads lean on: the row the read returns carries a
        decoded ``config`` holding exactly what the matching PATCH endpoints write."""
        client = admin_cli.client
        conn = _make_connection(client, "read-shape")
        group = _make_group(client, "shape-team")
        base = f"/api/admin/sharepoint/connections/{conn}"
        assert client.patch(f"{base}/extraction/facts-config", json={"retry_mode": "always"}).status_code == 200
        assert client.patch(f"{base}/extraction/crawl-config", json={"min_modified": "2024-01-31"}).status_code == 200
        assert client.patch(f"{base}/acl-site-group-map", json={"mapping": {"Members": [group]}}).status_code == 200

        resp = client.get(f"/api/admin/source-connections/{conn}")

        assert resp.status_code == 200, resp.text
        config = resp.json()["config"]
        assert config["extraction"]["facts"]["retry_mode"] == "always"
        assert config["extraction"]["crawl"]["min_modified"] == "2024-01-31"
        assert config["acl_site_group_map"] == {"Members": [group]}


# ---------------------------------------------------------------------------
# The class-level guard
# ---------------------------------------------------------------------------

#: What each ``cli.client`` helper sends.
_VERBS = {
    "api_get": "GET",
    "api_post": "POST",
    "api_patch": "PATCH",
    "api_put": "PUT",
    "api_delete": "DELETE",
    "api_post_sse": "POST",
}

#: Stands in for an interpolated path segment (``{connection_id}``).
_SEGMENT = "placeholder"


class _Call(NamedTuple):
    line: int
    method: str
    written: str  # as spelled in the source, interpolations kept: /api/x/{connection_id}/y
    path: str  # what to probe the router with


def _render_path(node: ast.expr | None) -> tuple[str, str] | None:
    """``(as written, what to probe with)`` for a string literal or f-string; else ``None``.

    An interpolation stands in for one path segment, except a trailing one that
    does not follow a ``/`` (``.../runs{qs}``): that is a query string, and the
    router never sees it.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, node.value
    if not isinstance(node, ast.JoinedStr):
        return None
    written: list[str] = []
    probe: list[str] = []
    for index, part in enumerate(node.values):
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            written.append(part.value)
            probe.append(part.value)
        elif isinstance(part, ast.FormattedValue):
            written.append("{" + ast.unparse(part.value) + "}")
            is_query_suffix = index == len(node.values) - 1 and not "".join(probe).endswith("/")
            probe.append("" if is_query_suffix else _SEGMENT)
        else:
            return None
    return "".join(written), "".join(probe)


def _api_calls(source: str) -> tuple[list[_Call], list[str]]:
    """Every ``(verb, path)`` the module hands to a ``cli.client.api_*`` helper, plus
    what could not be read.

    Fails closed. A call whose path is not a literal or f-string, or whose helper
    this table has no verb for, is REPORTED rather than skipped: nothing else
    checks that request either, so skipping it is how a dead path stays invisible.
    """
    tree = ast.parse(source)
    aliases = {
        (alias.asname or alias.name): alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "cli.client"
        for alias in node.names
    }
    calls: list[_Call] = []
    problems: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        name = aliases.get(name, name)
        if not (name or "").startswith("api_"):
            continue
        method = _VERBS.get(name)
        if method is None:
            problems.append(f"line {node.lineno}: {name}() is an api_* helper this guard has no verb for")
            continue
        arg = node.args[0] if node.args else next((kw.value for kw in node.keywords if kw.arg == "path"), None)
        rendered = _render_path(arg)
        if rendered is None or not rendered[1].startswith("/"):
            spelled = ast.unparse(arg) if arg is not None else "no path argument"
            problems.append(f"line {node.lineno}: {name}({spelled}) is not a string literal or f-string path")
            continue
        calls.append(_Call(node.lineno, method, *rendered))
    return sorted(calls), problems


def _serves(app, method: str, path: str) -> bool:
    """True iff a real route FULLY matches ``method`` + ``path`` (query string ignored).

    Only exact leaf routes count. A ``Mount`` matches by prefix and a ``{x:path}``
    route matches any tail, so either would accept a typo beneath its prefix; and the
    web router's ``GET /{full_path:path}`` catch-all FULLY matches every GET path,
    which is exactly what let a dead GET answer "Page not found" instead of failing to
    resolve. A call that genuinely targets a ``:path`` route is therefore reported, not
    waved through: a loud false alarm beats a guard that quietly stops checking.
    """
    scope = {"type": "http", "method": method, "path": urlsplit(path).path, "root_path": "", "headers": []}
    return any(
        isinstance(route, Route)
        and not route.path.startswith("/{")
        and ":path}" not in route.path
        and route.matches(scope)[0] is Match.FULL
        for route in app.routes
    )


def _suggest(app, method: str, written: str) -> str:
    """Served routes with the same verb and final segment, so the failure names the likely fix."""
    path = urlsplit(written).path
    same_tail = {
        route.path
        for route in app.routes
        if isinstance(route, Route)
        and not route.path.startswith("/{")
        and method in (route.methods or ())
        and route.path.rsplit("/", 1)[-1] == path.rsplit("/", 1)[-1]
    }
    near = difflib.get_close_matches(path, sorted(same_tail), n=3, cutoff=0.0)
    return f" (did you mean {', '.join(f'{method} {p}' for p in near)}?)" if near else ""


#: Modules that send a request without going through a ``cli.client.api_*`` helper.
_DIRECT_HTTP = ("httpx", "requests", "urllib3", "aiohttp", "urllib.request", "http.client", "socket")


def _imports(source: str) -> tuple[set[str], set[str]]:
    """``(every dotted module or name imported, the names imported from cli.client)``."""
    imported: set[str] = set()
    from_client: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            imported.update(f"{node.module}.{alias.name}" for alias in node.names)  # `from urllib import request`
            if node.module == "cli.client":
                from_client.update(alias.name for alias in node.names)
    return imported, from_client


def _direct_http(imported: set[str]) -> list[str]:
    return sorted(name for name in imported if any(name == mod or name.startswith(mod + ".") for mod in _DIRECT_HTTP))


class TestEveryCliPathIsServed:
    def test_every_path_admin_sharepoint_sends_is_a_route_the_app_serves(self, shared_app):
        calls, problems = _api_calls(CLI_FILE.read_text())

        assert not problems, "the route guard cannot read these calls, so nothing checks them:\n  " + "\n  ".join(
            problems
        )
        assert calls, f"read no api_* calls out of {CLI_FILE.name}: the guard would pass without checking anything"
        dead = [
            f"{CLI_FILE.relative_to(ROOT)}:{call.line}: {call.method} {call.written}"
            f"{_suggest(shared_app, call.method, call.written)}"
            for call in calls
            if not _serves(shared_app, call.method, call.path)
        ]
        assert not dead, (
            "`agnes admin sharepoint` sends requests no route serves, so the command behind each one always "
            'fails (a GET falls through to the web catch-all\'s "Page not found"):\n  ' + "\n  ".join(dead)
        )

    def test_the_module_reaches_the_server_only_through_api_helpers(self):
        """The guard reads ``api_*`` calls. A request made any other way is invisible to it."""
        imported, from_client = _imports(CLI_FILE.read_text())

        assert from_client, "the module imports nothing from cli.client: the route guard is reading the wrong calls"
        assert from_client <= set(_VERBS), (
            f"{sorted(from_client - set(_VERBS))} from cli.client is not an api_* helper: a request made through it "
            "is invisible to the route guard. Route it through api_get/api_post/api_patch or teach the guard."
        )
        assert not _direct_http(imported), (
            f"the module imports {_direct_http(imported)}, a way to send requests the route guard cannot see"
        )

    def test_direct_http_imports_are_recognised_however_they_are_spelled(self):
        """Controls for ``_direct_http``. This is a tripwire for the common ways to bypass the ``api_*``
        helpers, not a proof that nothing does."""
        for source in (
            "import httpx",
            "import requests.adapters",
            "import socket",
            "import urllib.request",
            "from urllib import request",
            "from urllib.request import urlopen",
            "from http.client import HTTPSConnection",
        ):
            assert _direct_http(_imports(source)[0]), source
        assert not _direct_http(_imports("import json\nimport typer\nfrom urllib.parse import quote")[0])

    def test_matcher_tells_a_served_route_from_a_missing_one(self, shared_app):
        """Controls for ``_serves``: a guard that can never say no guards nothing."""
        assert _serves(shared_app, "GET", "/api/admin/source-connections/placeholder")
        assert _serves(shared_app, "PATCH", "/api/admin/sharepoint/connections/placeholder/acl-site-group-map")
        # The query string is not part of the route.
        assert _serves(shared_app, "GET", "/api/admin/sharepoint/extraction/runs?all=1")
        # The bare-connection read this file used to send. The web catch-all must not rescue it.
        assert not _serves(shared_app, "GET", "/api/admin/sharepoint/connections/placeholder")
        assert not _serves(shared_app, "GET", "/api/admin/no-such-route")
        # A served path with the wrong verb is not a hit either.
        assert not _serves(shared_app, "GET", "/api/admin/sharepoint/connections/placeholder/acl-site-group-map")

    def test_a_path_converter_route_does_not_count_as_serving(self):
        """A ``{x:path}`` route answers any tail, so counting it would pass every typo under its prefix."""
        app = FastAPI()

        @app.get("/greedy/{rest:path}")
        def greedy(rest: str):
            return rest

        @app.get("/exact/{name}")
        def exact(name: str):
            return name

        assert not _serves(app, "GET", "/greedy/typo/here")
        assert _serves(app, "GET", "/exact/anything")

    def test_suggestion_points_at_the_real_read(self, shared_app):
        hint = _suggest(shared_app, "GET", "/api/admin/sharepoint/connections/{connection_id}")

        assert "GET /api/admin/source-connections/{connection_id}" in hint

    def test_extraction_reads_every_way_the_module_spells_a_call(self):
        source = '''
"""A docstring may quote api_get("/api/not/a/call") without being one."""
import cli.client as client
from cli.client import api_get, api_patch as _patch


def command(cid, qs):
    api_get("/api/plain")
    resp = _patch(
        f"/api/multi/{cid}/line",
        json={},
    )
    client.api_post(f"/api/attribute/{cid}")
    api_get(path=f"/api/keyword/{cid}")
    api_get(f"/api/runs{qs}")
    api_get(f"/api/with/{cid}?{qs}")
'''
        calls, problems = _api_calls(source)

        assert problems == []
        assert [(c.method, c.written, c.path) for c in calls] == [
            ("GET", "/api/plain", "/api/plain"),
            ("PATCH", "/api/multi/{cid}/line", "/api/multi/placeholder/line"),
            ("POST", "/api/attribute/{cid}", "/api/attribute/placeholder"),
            ("GET", "/api/keyword/{cid}", "/api/keyword/placeholder"),
            ("GET", "/api/runs{qs}", "/api/runs"),
            ("GET", "/api/with/{cid}?{qs}", "/api/with/placeholder?"),
        ]

    def test_a_call_it_cannot_read_is_reported_not_skipped(self):
        source = (
            "from cli.client import api_get, api_frobnicate\n"
            "def command(base, path):\n"
            "    api_get(base + '/x')\n"
            "    api_get(path)\n"
            "    api_get()\n"
            "    api_frobnicate('/y')\n"
            "    api_get('no-leading-slash')\n"
        )
        calls, problems = _api_calls(source)

        assert calls == []
        assert len(problems) == 5, problems
