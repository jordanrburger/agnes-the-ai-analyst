"""`agnes publish` / `agnes design-system` / `agnes admin publications` CLI.

No `respx` in dev deps (`grep respx pyproject.toml` comes up empty — same gap
documented in `tests/test_data_apps_proxy.py` and `tests/test_teams_sigverify.py`).
:class:`FakeAPI` plays the same role a respx router would: a (METHOD, path)
routing table of canned `httpx.Response`s, with every call recorded for
assertions. It replaces the `api_get/api_post/api_put/api_delete` names each
CLI module imported at load time (same pattern as
`tests/test_cli_admin_news.py`), so no HTTP socket, app, or database is ever
touched — these are pure CLI-shaping tests; server behavior is covered by
`tests/test_publications_api.py` and friends.
"""

from __future__ import annotations

import json

import httpx
import pytest
from typer.testing import CliRunner

import cli.commands.admin_publications as admin_publications_mod
import cli.commands.design_system as design_system_mod
import cli.commands.publish as publish_mod
from cli.main import app


class FakeAPI:
    """(METHOD, path) -> httpx.Response routing table for `cli.client.api_*`."""

    def __init__(self) -> None:
        self._routes: dict[tuple[str, str], object] = {}
        self.calls: list[tuple[str, str, dict]] = []

    def route(self, method: str, path: str, response) -> None:
        self._routes[(method, path)] = response

    def _dispatch(self, method: str, path: str, **kwargs) -> httpx.Response:
        self.calls.append((method, path, kwargs))
        handler = self._routes.get((method, path))
        if handler is None:
            return httpx.Response(
                404, json={"detail": {"error": "not_found", "message": f"no fake route for {method} {path}"}}
            )
        return handler(**kwargs) if callable(handler) else handler

    def get(self, path, **kw):
        return self._dispatch("GET", path, **kw)

    def post(self, path, **kw):
        return self._dispatch("POST", path, **kw)

    def put(self, path, **kw):
        return self._dispatch("PUT", path, **kw)

    def delete(self, path, **kw):
        return self._dispatch("DELETE", path, **kw)


@pytest.fixture
def api(monkeypatch) -> FakeAPI:
    fake = FakeAPI()
    for mod in (publish_mod, design_system_mod, admin_publications_mod):
        monkeypatch.setattr(mod, "api_get", fake.get, raising=False)
        monkeypatch.setattr(mod, "api_post", fake.post, raising=False)
        monkeypatch.setattr(mod, "api_put", fake.put, raising=False)
        monkeypatch.setattr(mod, "api_delete", fake.delete, raising=False)
    return fake


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


# ---------------------------------------------------------------------------
# publish
# ---------------------------------------------------------------------------
def test_create_from_markdown_prints_url(runner, api, tmp_path):
    md = tmp_path / "r.md"
    md.write_text("# R")
    api.route(
        "POST",
        "/api/publications",
        httpx.Response(
            201, json={"id": "p1", "url": "https://hub.agnes.example.com/p/p1", "head_version": 1, "title": "R"}
        ),
    )
    result = runner.invoke(app, ["publish", "create", "--markdown", str(md)])
    assert result.exit_code == 0, result.output
    assert "https://hub.agnes.example.com/p/p1" in result.output


def test_create_requires_exactly_one_of_html_or_markdown(runner, api, tmp_path):
    result = runner.invoke(app, ["publish", "create"])
    assert result.exit_code == 2
    assert "exactly one" in result.output


def test_show_not_found_hints(runner, api):
    api.route(
        "GET",
        "/api/publications/nope",
        httpx.Response(404, json={"detail": {"error": "not_found", "message": "no such publication"}}),
    )
    result = runner.invoke(app, ["publish", "show", "nope"])
    assert result.exit_code == 1
    assert "agnes publish list" in result.output


def test_list_prints_table(runner, api):
    api.route(
        "GET",
        "/api/publications",
        httpx.Response(
            200,
            json={
                "data": [
                    {"id": "p1", "title": "Runbook", "status": "draft", "visibility": "instance", "head_version": 1}
                ]
            },
        ),
    )
    result = runner.invoke(app, ["publish", "list"])
    assert result.exit_code == 0, result.output
    assert "p1" in result.output
    assert "Runbook" in result.output


def test_list_json(runner, api):
    api.route("GET", "/api/publications", httpx.Response(200, json={"data": [{"id": "p1"}]}))
    result = runner.invoke(app, ["publish", "list", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == [{"id": "p1"}]


def test_update_prints_version_state(runner, api, tmp_path):
    html = tmp_path / "r.html"
    html.write_text("<h1>hi</h1>")
    api.route(
        "POST",
        "/api/publications/p1/versions",
        httpx.Response(201, json={"number": 2, "state": "proposed", "url": "https://hub.agnes.example.com/p/p1"}),
    )
    result = runner.invoke(app, ["publish", "update", "p1", "--html", str(html), "--base-version", "1"])
    assert result.exit_code == 0, result.output
    assert "v2 — proposed" in result.output


def test_promote(runner, api):
    api.route("POST", "/api/publications/p1/versions/2/promote", httpx.Response(200, json={"head_version": 2}))
    result = runner.invoke(app, ["publish", "promote", "p1", "2"])
    assert result.exit_code == 0, result.output
    assert "head_version=2" in result.output


def test_head_latest(runner, api):
    api.route("PUT", "/api/publications/p1/head", httpx.Response(200, json={"head_version": 3}))
    result = runner.invoke(app, ["publish", "head", "p1", "latest"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"mode": "latest"}


def test_head_pinned(runner, api):
    api.route("PUT", "/api/publications/p1/head", httpx.Response(200, json={"head_version": 2}))
    result = runner.invoke(app, ["publish", "head", "p1", "2"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"mode": "pinned", "number": 2}


def test_diff_prints_raw_body(runner, api):
    api.route("GET", "/api/publications/p1/diff/1..2", httpx.Response(200, text="--- v1\n+++ v2\n"))
    result = runner.invoke(app, ["publish", "diff", "p1", "1..2"])
    assert result.exit_code == 0, result.output
    assert "--- v1" in result.output


def test_comment_opens_thread(runner, api):
    api.route("POST", "/api/publications/p1/comments", httpx.Response(201, json={"id": "pct_1"}))
    result = runner.invoke(
        app,
        [
            "publish",
            "comment",
            "p1",
            "--version",
            "1",
            "--quote",
            "hello",
            "--body",
            "nice",
        ],
    )
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {
        "version": 1,
        "selector": {"exact": "hello", "prefix": "", "suffix": ""},
        "body": "nice",
    }


def test_comment_replies_to_thread(runner, api):
    api.route("POST", "/api/publications/p1/comments/pct_1/replies", httpx.Response(201, json={"id": "pcr_1"}))
    result = runner.invoke(app, ["publish", "comment", "p1", "--thread", "pct_1", "--body", "+1"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"body": "+1"}


def test_comment_delete_thread(runner, api):
    api.route("DELETE", "/api/publications/p1/comments/pct_1", httpx.Response(204))
    result = runner.invoke(app, ["publish", "comment", "p1", "--thread", "pct_1", "--delete"])
    assert result.exit_code == 0, result.output
    assert "thread pct_1 deleted" in result.output


def test_resolve_thread(runner, api):
    api.route("POST", "/api/publications/p1/comments/pct_1/resolve", httpx.Response(200, json={"id": "pct_1"}))
    result = runner.invoke(app, ["publish", "resolve", "p1", "pct_1"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"resolved": True}


def test_share_grants_a_group_read(runner, api):
    api.route(
        "GET",
        "/api/sharing/publication/p1",
        httpx.Response(200, json={"group_ids": [], "levels": {}}),
    )
    api.route(
        "PUT",
        "/api/sharing/publication/p1",
        httpx.Response(200, json={"group_ids": ["g1"], "levels": {}}),
    )
    result = runner.invoke(app, ["publish", "share", "p1", "--group", "g1", "--level", "read"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"group_ids": ["g1"], "levels": {}}


def test_share_grants_manage_level(runner, api):
    api.route("GET", "/api/sharing/publication/p1", httpx.Response(200, json={"group_ids": [], "levels": {}}))
    api.route(
        "PUT",
        "/api/sharing/publication/p1",
        httpx.Response(200, json={"group_ids": ["g1"], "levels": {"g1": "manage"}}),
    )
    result = runner.invoke(app, ["publish", "share", "p1", "--group", "g1", "--level", "manage"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"group_ids": ["g1"], "levels": {"g1": "manage"}}


def test_purge_requires_yes(runner, api):
    result = runner.invoke(app, ["publish", "purge", "p1"])
    assert result.exit_code == 2
    assert "--yes" in result.output


def test_purge_with_yes(runner, api):
    api.route("DELETE", "/api/publications/p1/purge", httpx.Response(204))
    result = runner.invoke(app, ["publish", "purge", "p1", "--yes"])
    assert result.exit_code == 0, result.output
    assert "purged" in result.output


def test_invite_prints_guest_url_once(runner, api):
    api.route(
        "POST",
        "/api/publications/p1/invitations",
        httpx.Response(
            201,
            json={"id": "pin_1", "guest_url": "https://hub.agnes.example.com/p/xyz/review/frame#invite=pin_1.secret"},
        ),
    )
    result = runner.invoke(app, ["publish", "invite", "p1", "--name", "Reviewer"])
    assert result.exit_code == 0, result.output
    assert "#invite=pin_1.secret" in result.output
    assert "shown once" in result.output


def test_501_prints_message(runner, api):
    api.route(
        "GET",
        "/api/publications",
        httpx.Response(
            501,
            json={
                "detail": "Publications needs Postgres",
                "error": "requires_postgres_backend",
                "feature": "publications",
            },
        ),
    )
    result = runner.invoke(app, ["publish", "list"])
    assert result.exit_code == 1
    assert "requires Postgres" in result.output or "Publications needs Postgres" in result.output


# ---------------------------------------------------------------------------
# design-system
# ---------------------------------------------------------------------------
def test_design_system_list(runner, api):
    api.route(
        "GET",
        "/api/design-systems",
        httpx.Response(
            200, json={"data": [{"id": "ds_1", "slug": "tech-docs", "name": "Tech Docs", "head_version": 1}]}
        ),
    )
    result = runner.invoke(app, ["design-system", "list"])
    assert result.exit_code == 0, result.output
    assert "tech-docs" in result.output


def test_design_system_show(runner, api):
    api.route(
        "GET",
        "/api/design-systems/tech-docs",
        httpx.Response(
            200, json={"id": "ds_1", "slug": "tech-docs", "name": "Tech Docs", "head_version": 1, "versions": []}
        ),
    )
    result = runner.invoke(app, ["design-system", "show", "tech-docs"])
    assert result.exit_code == 0, result.output
    assert "tech-docs" in result.output


def test_design_system_register(runner, api, tmp_path):
    doc = tmp_path / "tech-docs.json"
    doc.write_text(json.dumps({"slug": "tech-docs", "name": "Tech Docs", "bundle": {"tokens": {}}}))
    api.route("POST", "/api/design-systems", httpx.Response(201, json={"id": "ds_1", "slug": "tech-docs"}))
    api.route(
        "POST",
        "/api/design-systems/ds_1/versions",
        httpx.Response(201, json={"number": 1, "bundle_bytes": 42, "warnings": []}),
    )
    result = runner.invoke(app, ["design-system", "register", str(doc)])
    assert result.exit_code == 0, result.output
    assert "registered ds_1" in result.output


def test_design_system_fork(runner, api):
    api.route(
        "POST", "/api/design-systems/tech-docs/fork", httpx.Response(201, json={"id": "ds_2", "slug": "tech-docs-fork"})
    )
    result = runner.invoke(app, ["design-system", "fork", "tech-docs", "--slug", "tech-docs-fork", "--name", "Fork"])
    assert result.exit_code == 0, result.output
    assert "forked ds_2" in result.output


def test_design_system_delete_requires_yes_without_flag(runner, api, monkeypatch):
    # typer.confirm reads stdin; simulate "no" so this doesn't hang.
    result = runner.invoke(app, ["design-system", "delete", "tech-docs"], input="n\n")
    assert result.exit_code != 0


def test_design_system_delete_with_yes(runner, api):
    api.route("DELETE", "/api/design-systems/tech-docs", httpx.Response(204))
    result = runner.invoke(app, ["design-system", "delete", "tech-docs", "--yes"])
    assert result.exit_code == 0, result.output
    assert "deleted tech-docs" in result.output


# ---------------------------------------------------------------------------
# admin publications
# ---------------------------------------------------------------------------
def test_admin_publications_usage(runner, api):
    api.route(
        "GET",
        "/api/admin/publications/usage",
        httpx.Response(
            200,
            json={
                "bucket": "agnes-pub",
                "owners": [{"owner_user_id": "u1", "publications": 2, "versions": 3, "bytes": 4096}],
                "instance": {"publications": 2, "versions": 3, "bytes": 4096},
            },
        ),
    )
    result = runner.invoke(app, ["admin", "publications", "usage"])
    assert result.exit_code == 0, result.output
    assert "agnes-pub" in result.output
    assert "u1" in result.output


def test_admin_publications_transfer(runner, api):
    api.route(
        "POST",
        "/api/admin/publications/p1/transfer-ownership",
        httpx.Response(200, json={"id": "p1", "owner_user_id": "u2"}),
    )
    result = runner.invoke(app, ["admin", "publications", "transfer", "p1", "--to", "u2"])
    assert result.exit_code == 0, result.output
    assert "u2" in result.output


def test_admin_publications_gc(runner, api):
    api.route(
        "POST",
        "/api/admin/publications/gc",
        httpx.Response(202, json={"status": "queued", "jobs": {"publications-blob-delete": "job1"}}),
    )
    result = runner.invoke(app, ["admin", "publications", "gc"])
    assert result.exit_code == 0, result.output
    assert "queued" in result.output


def test_admin_publications_gc_skipped(runner, api):
    api.route(
        "POST",
        "/api/admin/publications/gc",
        httpx.Response(202, json={"status": "skipped", "reason": "publications_disabled"}),
    )
    result = runner.invoke(app, ["admin", "publications", "gc"])
    assert result.exit_code == 0, result.output
    assert "skipped" in result.output
