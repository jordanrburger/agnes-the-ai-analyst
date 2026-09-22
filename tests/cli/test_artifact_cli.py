"""`agnes artifact` / `agnes design-system` / `agnes admin artifacts` CLI.

No `respx` in dev deps (`grep respx pyproject.toml` comes up empty — same gap
documented in `tests/test_data_apps_proxy.py` and `tests/test_teams_sigverify.py`).
:class:`FakeAPI` plays the same role a respx router would: a (METHOD, path)
routing table of canned `httpx.Response`s, with every call recorded for
assertions. It replaces the `api_get/api_post/api_put/api_delete` names each
CLI module imported at load time (same pattern as
`tests/test_cli_admin_news.py`), so no HTTP socket, app, or database is ever
touched — these are pure CLI-shaping tests; server behavior is covered by
`tests/test_artifacts_api.py` and friends.
"""

from __future__ import annotations

import json

import httpx
import pytest
from typer.testing import CliRunner

import cli.commands.admin_artifacts as admin_artifacts_mod
import cli.commands.artifact as artifact_mod
import cli.commands.design_system as design_system_mod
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

    def patch(self, path, **kw):
        return self._dispatch("PATCH", path, **kw)


@pytest.fixture
def api(monkeypatch) -> FakeAPI:
    fake = FakeAPI()
    for mod in (artifact_mod, design_system_mod, admin_artifacts_mod):
        monkeypatch.setattr(mod, "api_get", fake.get, raising=False)
        monkeypatch.setattr(mod, "api_post", fake.post, raising=False)
        monkeypatch.setattr(mod, "api_put", fake.put, raising=False)
        monkeypatch.setattr(mod, "api_delete", fake.delete, raising=False)
    monkeypatch.setattr(artifact_mod, "api_patch", fake.patch, raising=False)
    return fake


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


# ---------------------------------------------------------------------------
# artifact
# ---------------------------------------------------------------------------
def test_create_from_markdown_prints_url(runner, api, tmp_path):
    md = tmp_path / "r.md"
    md.write_text("# R")
    api.route(
        "POST",
        "/api/artifacts",
        httpx.Response(
            201, json={"id": "p1", "url": "https://hub.agnes.example.com/p/p1", "head_version": 1, "title": "R"}
        ),
    )
    result = runner.invoke(app, ["artifact", "create", "--markdown", str(md)])
    assert result.exit_code == 0, result.output
    assert "https://hub.agnes.example.com/p/p1" in result.output


def test_create_requires_exactly_one_of_html_or_markdown(runner, api, tmp_path):
    result = runner.invoke(app, ["artifact", "create"])
    assert result.exit_code == 2
    assert "exactly one" in result.output


def test_show_not_found_hints(runner, api):
    api.route(
        "GET",
        "/api/artifacts/nope",
        httpx.Response(404, json={"detail": {"error": "not_found", "message": "no such publication"}}),
    )
    result = runner.invoke(app, ["artifact", "show", "nope"])
    assert result.exit_code == 1
    assert "agnes artifact list" in result.output


def test_list_prints_table(runner, api):
    api.route(
        "GET",
        "/api/artifacts",
        httpx.Response(
            200,
            json={
                "data": [
                    {"id": "p1", "title": "Runbook", "status": "draft", "visibility": "instance", "head_version": 1}
                ]
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "list"])
    assert result.exit_code == 0, result.output
    assert "p1" in result.output
    assert "Runbook" in result.output


def test_list_json(runner, api):
    api.route("GET", "/api/artifacts", httpx.Response(200, json={"data": [{"id": "p1"}]}))
    result = runner.invoke(app, ["artifact", "list", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == [{"id": "p1"}]


def test_update_prints_version_state(runner, api, tmp_path):
    html = tmp_path / "r.html"
    html.write_text("<h1>hi</h1>")
    api.route(
        "POST",
        "/api/artifacts/p1/versions",
        httpx.Response(201, json={"number": 2, "state": "proposed", "url": "https://hub.agnes.example.com/p/p1"}),
    )
    result = runner.invoke(app, ["artifact", "update", "p1", "--html", str(html), "--base-version", "1"])
    assert result.exit_code == 0, result.output
    assert "v2 — proposed" in result.output


def test_promote(runner, api):
    api.route("POST", "/api/artifacts/p1/versions/2/promote", httpx.Response(200, json={"head_version": 2}))
    result = runner.invoke(app, ["artifact", "promote", "p1", "2"])
    assert result.exit_code == 0, result.output
    assert "head_version=2" in result.output


def test_head_latest(runner, api):
    api.route("PUT", "/api/artifacts/p1/head", httpx.Response(200, json={"head_version": 3}))
    result = runner.invoke(app, ["artifact", "head", "p1", "latest"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"mode": "latest"}


def test_head_pinned(runner, api):
    api.route("PUT", "/api/artifacts/p1/head", httpx.Response(200, json={"head_version": 2}))
    result = runner.invoke(app, ["artifact", "head", "p1", "2"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"mode": "pinned", "number": 2}


def test_diff_prints_raw_body(runner, api):
    api.route("GET", "/api/artifacts/p1/diff/1..2", httpx.Response(200, text="--- v1\n+++ v2\n"))
    result = runner.invoke(app, ["artifact", "diff", "p1", "1..2"])
    assert result.exit_code == 0, result.output
    assert "--- v1" in result.output


def test_comment_opens_thread(runner, api):
    api.route("POST", "/api/artifacts/p1/comments", httpx.Response(201, json={"id": "pct_1"}))
    result = runner.invoke(
        app,
        [
            "artifact",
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
    api.route("POST", "/api/artifacts/p1/comments/pct_1/replies", httpx.Response(201, json={"id": "pcr_1"}))
    result = runner.invoke(app, ["artifact", "comment", "p1", "--thread", "pct_1", "--body", "+1"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"body": "+1"}


def test_comment_delete_thread(runner, api):
    api.route("DELETE", "/api/artifacts/p1/comments/pct_1", httpx.Response(204))
    result = runner.invoke(app, ["artifact", "comment", "p1", "--thread", "pct_1", "--delete"])
    assert result.exit_code == 0, result.output
    assert "thread pct_1 deleted" in result.output


def test_resolve_thread(runner, api):
    api.route("POST", "/api/artifacts/p1/comments/pct_1/resolve", httpx.Response(200, json={"id": "pct_1"}))
    result = runner.invoke(app, ["artifact", "resolve", "p1", "pct_1"])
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
    result = runner.invoke(app, ["artifact", "share", "p1", "--group", "g1", "--level", "read"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"group_ids": ["g1"], "levels": {}}


def test_share_grants_manage_level(runner, api):
    api.route("GET", "/api/sharing/publication/p1", httpx.Response(200, json={"group_ids": [], "levels": {}}))
    api.route(
        "PUT",
        "/api/sharing/publication/p1",
        httpx.Response(200, json={"group_ids": ["g1"], "levels": {"g1": "manage"}}),
    )
    result = runner.invoke(app, ["artifact", "share", "p1", "--group", "g1", "--level", "manage"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"group_ids": ["g1"], "levels": {"g1": "manage"}}


def test_purge_requires_yes(runner, api):
    result = runner.invoke(app, ["artifact", "purge", "p1"])
    assert result.exit_code == 2
    assert "--yes" in result.output


def test_purge_with_yes(runner, api):
    api.route("DELETE", "/api/artifacts/p1/purge", httpx.Response(204))
    result = runner.invoke(app, ["artifact", "purge", "p1", "--yes"])
    assert result.exit_code == 0, result.output
    assert "purged" in result.output


def test_invite_prints_guest_url_once(runner, api):
    api.route(
        "POST",
        "/api/artifacts/p1/invitations",
        httpx.Response(
            201,
            json={"id": "pin_1", "guest_url": "https://hub.agnes.example.com/p/xyz/review/frame#invite=pin_1.secret"},
        ),
    )
    result = runner.invoke(app, ["artifact", "invite", "p1", "--name", "Reviewer"])
    assert result.exit_code == 0, result.output
    assert "#invite=pin_1.secret" in result.output
    assert "shown once" in result.output


def test_501_prints_message(runner, api):
    api.route(
        "GET",
        "/api/artifacts",
        httpx.Response(
            501,
            json={
                "detail": "Publications needs Postgres",
                "error": "requires_postgres_backend",
                "feature": "publications",
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "list"])
    assert result.exit_code == 1
    assert "requires Postgres" in result.output or "Publications needs Postgres" in result.output


# ---------------------------------------------------------------------------
# wave 2 — live data, readership, webhooks, guest proposals (Task 7)
# ---------------------------------------------------------------------------
def test_create_with_queries_file(runner, api, tmp_path):
    md = tmp_path / "r.md"
    md.write_text("# R")
    q = tmp_path / "queries.json"
    q.write_text(json.dumps({"schema": 1, "queries": [{"name": "rev", "sql": "SELECT 1"}]}))
    api.route("POST", "/api/artifacts", httpx.Response(201, json={"id": "p1", "url": "https://hub/p1"}))
    result = runner.invoke(app, ["artifact", "create", "--markdown", str(md), "--queries", str(q)])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"]["queries"] == [{"name": "rev", "sql": "SELECT 1"}]


def test_update_with_queries_file(runner, api, tmp_path):
    html = tmp_path / "r.html"
    html.write_text("<h1>hi</h1>")
    q = tmp_path / "queries.json"
    q.write_text(json.dumps([{"name": "rev", "sql": "SELECT 1"}]))
    api.route("POST", "/api/artifacts/p1/versions", httpx.Response(201, json={"number": 2, "state": "live"}))
    result = runner.invoke(
        app, ["artifact", "update", "p1", "--html", str(html), "--base-version", "1", "--queries", str(q)]
    )
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"]["queries"] == [{"name": "rev", "sql": "SELECT 1"}]


def test_data_shows_manifest(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1/data",
        httpx.Response(
            200,
            # The real GET /data shape: the manifest calls it ``mode``
            # (``data_mode`` is the data-settings route's name).
            json={
                "mode": "shared",
                "queries": [{"name": "rev"}],
                "snapshots": {"rev": {"refreshed_at": "2026-09-22T00:00:00Z", "row_count": 3}},
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "data", "p1"])
    assert result.exit_code == 0, result.output
    assert "data_mode=shared" in result.output
    assert "rev" in result.output


def test_data_refresh_enqueues_then_shows(runner, api):
    api.route("POST", "/api/artifacts/p1/data/refresh", httpx.Response(202, json={"job_id": "job1"}))
    api.route("GET", "/api/artifacts/p1/data", httpx.Response(200, json={"data_mode": "shared", "queries": []}))
    result = runner.invoke(app, ["artifact", "data", "p1", "--refresh"])
    assert result.exit_code == 0, result.output
    assert "job1" in result.output


def test_data_settings_get(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1/data-settings",
        httpx.Response(
            200,
            json={
                "data_mode": "none",
                "data_identity_user_id": None,
                "refresh_min_interval_s": 3600,
                "remote_allowed": False,
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "data-settings", "p1"])
    assert result.exit_code == 0, result.output
    assert "data_mode=none" in result.output
    assert api.calls[-1][0] == "GET"


def test_data_settings_update(runner, api):
    api.route(
        "PUT",
        "/api/artifacts/p1/data-settings",
        httpx.Response(
            200,
            json={
                "data_mode": "shared",
                "data_identity_user_id": "svc1",
                "refresh_min_interval_s": 60,
                "remote_allowed": True,
            },
        ),
    )
    result = runner.invoke(
        app,
        ["artifact", "data-settings", "p1", "--mode", "shared", "--identity", "svc1", "--cadence", "60", "--remote"],
    )
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {
        "data_mode": "shared",
        "data_identity_user_id": "svc1",
        "refresh_min_interval_s": 60,
        "remote_allowed": True,
    }


def test_data_settings_public_snapshot_switch(runner, api):
    api.route(
        "PUT",
        "/api/artifacts/p1/data-settings",
        httpx.Response(200, json={"data_mode": "shared", "public_snapshot_allowed": False}),
    )
    result = runner.invoke(app, ["artifact", "data-settings", "p1", "--no-public-snapshot"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"public_snapshot_allowed": False}
    assert "public_snapshot_allowed=False" in result.output


def test_reads_summary(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1/reads",
        httpx.Response(
            200,
            json={
                "summary": {"total": 5, "unique_readers": 2},
                "recent": [{"read_at": "2026-09-22T00:00:00Z", "version_number": 1, "user_id": "u1", "source": "page"}],
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "reads", "p1"])
    assert result.exit_code == 0, result.output
    assert "total=5" in result.output
    assert "u1" in result.output


def test_webhook_add(runner, api):
    api.route(
        "POST",
        "/api/artifacts/p1/webhooks",
        httpx.Response(201, json={"id": "wh1", "url": "https://receiver.example.com/hook", "secret": "s3cr3t"}),
    )
    result = runner.invoke(app, ["artifact", "webhook", "add", "p1", "--url", "https://receiver.example.com/hook"])
    assert result.exit_code == 0, result.output
    assert "s3cr3t" in result.output
    assert api.calls[-1][2]["json"]["events"] == ["read", "version", "comment", "proposal"]


def test_webhook_list(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1/webhooks",
        httpx.Response(200, json={"data": [{"id": "wh1", "url": "https://x", "events": ["read"]}]}),
    )
    result = runner.invoke(app, ["artifact", "webhook", "list", "p1"])
    assert result.exit_code == 0, result.output
    assert "wh1" in result.output


def test_webhook_remove(runner, api):
    api.route("DELETE", "/api/artifacts/p1/webhooks/wh1", httpx.Response(204))
    result = runner.invoke(app, ["artifact", "webhook", "remove", "p1", "wh1"])
    assert result.exit_code == 0, result.output
    assert "removed" in result.output


def test_webhook_test_reports_the_receiver_status(runner, api):
    api.route(
        "POST",
        "/api/artifacts/p1/webhooks/wh1/test",
        httpx.Response(200, json={"status_code": 204, "ok": True, "error": None, "duration_ms": 31}),
    )
    result = runner.invoke(app, ["artifact", "webhook", "test", "p1", "wh1"])
    assert result.exit_code == 0, result.output
    assert "HTTP 204" in result.output


def test_webhook_test_exits_nonzero_when_the_receiver_fails(runner, api):
    api.route(
        "POST",
        "/api/artifacts/p1/webhooks/wh1/test",
        httpx.Response(
            200, json={"status_code": 500, "ok": False, "error": "the receiver answered HTTP 500", "duration_ms": 9}
        ),
    )
    result = runner.invoke(app, ["artifact", "webhook", "test", "p1", "wh1"])
    assert result.exit_code == 1
    assert "HTTP 500" in result.output


def test_invite_no_propose(runner, api):
    api.route(
        "POST",
        "/api/artifacts/p1/invitations",
        httpx.Response(201, json={"id": "pin_1", "guest_url": "https://hub/invite"}),
    )
    result = runner.invoke(app, ["artifact", "invite", "p1", "--name", "Guest", "--no-propose"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"name": "Guest", "may_propose": False}


def test_invitation_update(runner, api):
    api.route(
        "PATCH",
        "/api/artifacts/p1/invitations/pin_1",
        httpx.Response(200, json={"id": "pin_1", "may_propose": False}),
    )
    result = runner.invoke(app, ["artifact", "invitation-update", "p1", "pin_1", "--no-may-propose"])
    assert result.exit_code == 0, result.output
    assert "may_propose=False" in result.output
    assert api.calls[-1][2]["json"] == {"may_propose": False}


def test_admin_artifacts_audience_set(runner, api):
    api.route(
        "PUT",
        "/api/admin/service-accounts/svc1/artifact-audience",
        httpx.Response(200, json={"service_account_id": "svc1", "group_ids": ["g1", "g2"]}),
    )
    result = runner.invoke(app, ["admin", "artifacts", "audience", "svc1", "--groups", "g1,g2"])
    assert result.exit_code == 0, result.output
    assert "g1" in result.output
    assert api.calls[-1][2]["json"] == {"group_ids": ["g1", "g2"]}


def test_admin_artifacts_audience_clear(runner, api):
    api.route(
        "PUT",
        "/api/admin/service-accounts/svc1/artifact-audience",
        httpx.Response(200, json={"service_account_id": "svc1", "group_ids": None}),
    )
    result = runner.invoke(app, ["admin", "artifacts", "audience", "svc1", "--clear"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"group_ids": None}


def test_admin_artifacts_audience_requires_one_of_groups_or_clear(runner, api):
    result = runner.invoke(app, ["admin", "artifacts", "audience", "svc1"])
    assert result.exit_code == 2


def test_publish_alias_prints_deprecation_notice(runner, api, tmp_path):
    md = tmp_path / "r.md"
    md.write_text("# R")
    api.route("POST", "/api/artifacts", httpx.Response(201, json={"id": "p1", "url": "https://hub/p1"}))
    result = runner.invoke(app, ["publish", "create", "--markdown", str(md)])
    assert result.exit_code == 0, result.output
    assert "agnes publish create` is now `agnes artifact create`" in result.output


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
# admin artifacts
# ---------------------------------------------------------------------------
def test_admin_publications_usage(runner, api):
    api.route(
        "GET",
        "/api/admin/artifacts/usage",
        httpx.Response(
            200,
            json={
                "bucket": "agnes-pub",
                "owners": [{"owner_user_id": "u1", "publications": 2, "versions": 3, "bytes": 4096}],
                "instance": {"publications": 2, "versions": 3, "bytes": 4096},
            },
        ),
    )
    result = runner.invoke(app, ["admin", "artifacts", "usage"])
    assert result.exit_code == 0, result.output
    assert "agnes-pub" in result.output
    assert "u1" in result.output


def test_admin_publications_transfer(runner, api):
    api.route(
        "POST",
        "/api/admin/artifacts/p1/transfer-ownership",
        httpx.Response(200, json={"id": "p1", "owner_user_id": "u2"}),
    )
    result = runner.invoke(app, ["admin", "artifacts", "transfer", "p1", "--to", "u2"])
    assert result.exit_code == 0, result.output
    assert "u2" in result.output


def test_admin_publications_gc(runner, api):
    api.route(
        "POST",
        "/api/admin/artifacts/gc",
        httpx.Response(202, json={"status": "queued", "jobs": {"publications-blob-delete": "job1"}}),
    )
    result = runner.invoke(app, ["admin", "artifacts", "gc"])
    assert result.exit_code == 0, result.output
    assert "queued" in result.output


def test_admin_publications_gc_skipped(runner, api):
    api.route(
        "POST",
        "/api/admin/artifacts/gc",
        httpx.Response(202, json={"status": "skipped", "reason": "publications_disabled"}),
    )
    result = runner.invoke(app, ["admin", "artifacts", "gc"])
    assert result.exit_code == 0, result.output
    assert "skipped" in result.output


# ---------------------------------------------------------------------------
# list views, search, personal tags
# ---------------------------------------------------------------------------


def test_list_forwards_view_search_tag_and_labels_origin(runner, api):
    api.route(
        "GET",
        "/api/artifacts",
        httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "p1",
                        "title": "Runbook",
                        "status": "final",
                        "owner_name": "Bob",
                        "opens_total": 7,
                        "updated_at": "2026-09-20T10:00:00+00:00",
                        "my_tags": ["board", "q3"],
                    }
                ],
                "total": 3,
            },
        ),
    )
    result = runner.invoke(
        app, ["artifact", "list", "runbook", "--view", "shared", "--tag", "board", "--sort", "opens", "--limit", "1"]
    )
    assert result.exit_code == 0, result.output
    _method, _path, kwargs = api.calls[-1]
    assert kwargs["params"] == {"limit": 1, "view": "shared", "sort": "opens", "q": "runbook", "tag": "board"}
    assert "Bob" in result.output and "[board, q3]" in result.output and "7" in result.output
    assert "of 3" in result.output and "--offset 1" in result.output
    assert result.output.rstrip().endswith("source: server")


def test_list_rejects_unknown_view(runner, api):
    result = runner.invoke(app, ["artifact", "list", "--view", "everything"])
    assert result.exit_code == 2
    assert not api.calls


def test_list_empty_shared_view_says_so(runner, api):
    api.route("GET", "/api/artifacts", httpx.Response(200, json={"data": [], "total": 0}))
    result = runner.invoke(app, ["artifact", "list", "--view", "shared"])
    assert result.exit_code == 0, result.output
    assert "Nothing shared with you yet." in result.output


def test_tag_add_remove(runner, api):
    api.route("PUT", "/api/artifacts/p1/tags", httpx.Response(200, json={"publication_id": "p1", "tags": ["board"]}))
    result = runner.invoke(app, ["artifact", "tag", "p1", "--add", "Board", "--remove", "old"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"add": ["Board"], "remove": ["old"]}
    assert "tags: board" in result.output


def test_tag_clear_replaces_with_empty_set(runner, api):
    api.route("PUT", "/api/artifacts/p1/tags", httpx.Response(200, json={"publication_id": "p1", "tags": []}))
    result = runner.invoke(app, ["artifact", "tag", "p1", "--clear"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"add": [], "remove": [], "tags": []}
    assert "tags: (none)" in result.output


def test_tag_needs_an_action(runner, api):
    result = runner.invoke(app, ["artifact", "tag", "p1"])
    assert result.exit_code == 2
    assert not api.calls


def test_tag_on_unreadable_artifact_fails(runner, api):
    api.route(
        "PUT",
        "/api/artifacts/nope/tags",
        httpx.Response(404, json={"detail": {"error": "publication_not_found"}}),
    )
    result = runner.invoke(app, ["artifact", "tag", "nope", "--add", "x"])
    assert result.exit_code == 1


def test_tags_lists_counts(runner, api):
    api.route("GET", "/api/artifacts/tags", httpx.Response(200, json={"data": [{"tag": "board", "count": 4}]}))
    result = runner.invoke(app, ["artifact", "tags"])
    assert result.exit_code == 0, result.output
    assert "4  board" in result.output
