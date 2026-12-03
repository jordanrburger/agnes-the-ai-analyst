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

import cli.commands.admin_artifacts as admin_artifacts_mod
import cli.commands.artifact as artifact_mod
import cli.commands.content_system as content_system_mod
import cli.commands.design_system as design_system_mod
from cli.main import app
from tests._cli import CliRunner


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
    for mod in (artifact_mod, design_system_mod, admin_artifacts_mod, content_system_mod):
        monkeypatch.setattr(mod, "api_get", fake.get, raising=False)
        monkeypatch.setattr(mod, "api_post", fake.post, raising=False)
        monkeypatch.setattr(mod, "api_put", fake.put, raising=False)
        monkeypatch.setattr(mod, "api_delete", fake.delete, raising=False)
    monkeypatch.setattr(artifact_mod, "api_patch", fake.patch, raising=False)
    return fake


@pytest.fixture
def runner() -> CliRunner:
    return CliRunner()


@pytest.mark.parametrize(
    "command,path",
    [
        pytest.param("show", "/api/artifacts/nope", id="show"),
        pytest.param("read", "/api/artifacts/nope/content", id="read"),
    ],
)
def test_not_found_hints(runner, api, command, path):
    api.route(
        "GET",
        path,
        httpx.Response(404, json={"detail": {"error": "not_found", "message": "no such artifact"}}),
    )
    result = runner.invoke(app, ["artifact", command, "nope"])
    assert result.exit_code == 1
    assert "agnes artifact list" in result.output


@pytest.mark.parametrize(("role", "stored"), [("Editor", "manage"), ("commenter", "contribute")])
def test_share_accepts_the_role_names(runner, api, role, stored):
    api.route("GET", "/api/sharing/artifact/p1", httpx.Response(200, json={"group_ids": [], "levels": {}}))
    api.route("PUT", "/api/sharing/artifact/p1", httpx.Response(200, json={"group_ids": ["g1"], "levels": {}}))
    result = runner.invoke(app, ["artifact", "share", "p1", "--group", "g1", "--level", role])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"group_ids": ["g1"], "levels": {"g1": stored}}


def test_cli_share_user_adds_without_touching_groups(runner, api):
    api.route(
        "GET",
        "/api/sharing/artifact/p1",
        httpx.Response(200, json={"group_ids": ["g1"], "levels": {}, "users": []}),
    )
    api.route(
        "PUT",
        "/api/sharing/artifact/p1",
        httpx.Response(
            200,
            json={
                "group_ids": ["g1"],
                "levels": {},
                "users": [{"user_id": "u1", "email": "a@x.com", "name": "A", "level": "read"}],
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "share", "p1", "--user", "a@x.com", "--level", "reader"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"users": [{"email": "a@x.com", "level": "read"}]}


def _outcome(uid: str, disposition: str, data: str, level: str | None) -> dict:
    return {
        "email": f"{uid}@example.com",
        "user_id": uid,
        "disposition": disposition,
        "data": data,
        "effective_level": level,
    }


def test_cli_share_names_the_people_left_out(runner, api):
    state = {"group_ids": [], "levels": {}, "users": [], "share_generation": 4}
    api.route("GET", "/api/sharing/artifact/p1", httpx.Response(200, json=state))
    saved = {
        **state,
        "outcomes": [
            _outcome("ann", "apply", "will_see_data", "read"),
            _outcome("bob", "skip", "needs_data_approval", None),
            _outcome("cy", "skip", "needs_data_approval", "read"),
        ],
        "not_added": ["bob"],
        "blockers": [],
    }
    api.route("PUT", "/api/sharing/artifact/p1", httpx.Response(200, json=saved))
    args = ["artifact", "share", "p1", "--skip-uncovered"]
    for uid in ("ann", "bob", "cy"):
        args += ["--user", f"{uid}@example.com"]
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    body = api.calls[-1][2]["json"]
    assert body["skip_uncovered"] is True and body["expected_share_generation"] == 4
    assert "Sharing saved in part" in result.output
    assert "bob@example.com  needs data approval; not added" in result.output
    assert "cy@example.com  needs data approval; keeps Reader" in result.output


@pytest.mark.parametrize("verb", ["list", "approve"])
def test_cli_access_requests_say_what_approving_gives(runner, api, verb, monkeypatch):
    import cli.commands.artifact_access as access_mod

    monkeypatch.setattr(access_mod, "api_get", api.get)
    monkeypatch.setattr(access_mod, "api_post", api.post)
    row = {
        "id": "r1",
        "status": "pending",
        "requester": {"name": "Ann", "email": "ann@example.com"},
        "data_outcome": {"data": "needs_data_approval", "approvable": False, "blockers": []},
    }
    api.route("GET", "/api/artifacts/access-requests", httpx.Response(200, json={"items": [row]}))
    api.route(
        "POST",
        "/api/artifacts/access-requests/r1/decision",
        httpx.Response(409, json={"detail": {"error": "audience_exceeded", "message": "not covered"}}),
    )
    result = runner.invoke(app, ["artifact", "access-requests", verb, *(["r1"] if verb == "approve" else [])])
    assert result.exit_code == (1 if verb == "approve" else 0)
    assert "live data: needs data approval; approving is refused" in result.output


def test_cli_share_check_saves_nothing(runner, api):
    state = {"group_ids": ["g1"], "levels": {}, "users": [], "share_generation": 4}
    api.route("GET", "/api/sharing/artifact/p1", httpx.Response(200, json=state))
    checked = {
        "share_generation": 4,
        "shared_data": True,
        "refused": None,
        "people": [_outcome("ann", "apply", "blocked", "read")],
        "blockers": [{"kind": "group", "id": "g1", "name": "Operations"}],
    }
    api.route("POST", "/api/sharing/artifact/p1/outcome", httpx.Response(200, json=checked))
    result = runner.invoke(app, ["artifact", "share", "p1", "--user", "ann@example.com", "--check"])
    assert result.exit_code == 0, result.output
    assert [c[0] for c in api.calls if c[0] == "PUT"] == []
    assert api.calls[-1][2]["json"] == {"users": [{"email": "ann@example.com", "level": "read"}]}
    assert "ann@example.com  data is blocked" in result.output and "Operations" in result.output


def test_cli_remove_group_sends_remove_group_ids(runner, api):
    """``--remove G`` names the group explicitly, so a group an Admin added
    outside the caller's own groups is removed, not preserved (PR #2969)."""
    api.route(
        "GET",
        "/api/sharing/artifact/p1",
        httpx.Response(200, json={"group_ids": ["g1", "g9"], "levels": {"g9": "manage"}, "users": []}),
    )
    api.route("PUT", "/api/sharing/artifact/p1", httpx.Response(200, json={"group_ids": ["g1"], "levels": {}}))
    result = runner.invoke(app, ["artifact", "share", "p1", "--remove", "g9"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"group_ids": ["g1"], "levels": {}, "remove_group_ids": ["g9"]}


def test_cli_share_user_re_level_different_case_does_not_duplicate(runner, api):
    """Re-granting the same person at a different case must overwrite their
    one entry, never add a second one keyed by the different case
    (final-review finding B6)."""
    api.route(
        "GET",
        "/api/sharing/artifact/p1",
        httpx.Response(
            200,
            json={
                "group_ids": [],
                "levels": {},
                "users": [{"user_id": "u1", "email": "bob@x.com", "name": "Bob", "level": "read"}],
            },
        ),
    )
    api.route(
        "PUT",
        "/api/sharing/artifact/p1",
        httpx.Response(
            200,
            json={
                "group_ids": [],
                "levels": {},
                "users": [{"user_id": "u1", "email": "bob@x.com", "name": "Bob", "level": "manage"}],
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "share", "p1", "--user", "Bob@x.com", "--level", "editor"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"users": [{"email": "bob@x.com", "level": "manage"}]}


def test_cli_share_user_without_level_defaults_to_reader(runner, api):
    """``--user`` with no ``--level`` grants Reader, matching the docs/MCP
    default (final-review finding B7)."""
    api.route(
        "GET",
        "/api/sharing/artifact/p1",
        httpx.Response(200, json={"group_ids": [], "levels": {}, "users": []}),
    )
    api.route(
        "PUT",
        "/api/sharing/artifact/p1",
        httpx.Response(
            200,
            json={"group_ids": [], "levels": {}, "users": [{"user_id": "u1", "email": "a@x.com", "level": "read"}]},
        ),
    )
    result = runner.invoke(app, ["artifact", "share", "p1", "--user", "a@x.com"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {"users": [{"email": "a@x.com", "level": "read"}]}


def test_cli_share_bare_level_without_group_or_user_errors(runner, api):
    """A bare ``--level`` with neither ``--group`` nor ``--user`` must error,
    not silently fall through to the listing view (final-review finding
    B8)."""
    result = runner.invoke(app, ["artifact", "share", "p1", "--level", "reader"])
    assert result.exit_code == 2
    assert "--group" in result.output or "--user" in result.output


@pytest.mark.parametrize(
    "field,flag,clear_flag,value",
    [
        pytest.param("design_system", "--design-system", "--no-design-system", "house@2", id="design_system"),
        pytest.param("writing_style", "--writing-style", "--no-writing-style", "agnes/plain@1", id="writing_style"),
    ],
)
def test_update_keeps_sets_or_clears_the_ref(runner, api, tmp_path, field, flag, clear_flag, value):
    html = tmp_path / "r.html"
    html.write_text("<h1>hi</h1>")
    api.route("POST", "/api/artifacts/p1/versions", httpx.Response(201, json={"number": 2, "state": "live"}))
    base = ["artifact", "update", "p1", "--html", str(html), "--base-version", "1"]
    assert runner.invoke(app, base).exit_code == 0
    assert field not in api.calls[-1][2]["json"]
    assert runner.invoke(app, [*base, flag, value]).exit_code == 0
    assert api.calls[-1][2]["json"][field] == value
    assert runner.invoke(app, [*base, clear_flag]).exit_code == 0
    posted = api.calls[-1][2]["json"]
    assert field in posted and posted[field] is None
    posts = sum(1 for call in api.calls if call[0] == "POST")
    both = runner.invoke(app, [*base, flag, value, clear_flag])
    assert both.exit_code == 2 and sum(1 for call in api.calls if call[0] == "POST") == posts


def test_update_always_sends_require_head_and_no_require_head_sends_false(runner, api, tmp_path):
    html = tmp_path / "r.html"
    html.write_text("<h1>hi</h1>")
    api.route("POST", "/api/artifacts/p1/versions", httpx.Response(201, json={"number": 2, "state": "live"}))
    base = ["artifact", "update", "p1", "--html", str(html), "--base-version", "1"]
    assert runner.invoke(app, base).exit_code == 0
    assert api.calls[-1][2]["json"]["require_head"] is True
    assert runner.invoke(app, [*base, "--no-require-head"]).exit_code == 0
    assert api.calls[-1][2]["json"]["require_head"] is False


class _Server:
    def __init__(self) -> None:
        self.routes: dict[tuple[str, str], object] = {}
        self.posted: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            self.posted.append(json.loads(request.content))
        handler = self.routes.get((request.method, request.url.path))
        if handler is None:
            return httpx.Response(404, json={"detail": {"error": "not_found", "message": "no such route"}})
        return handler(request) if callable(handler) else handler


@pytest.fixture
def server(monkeypatch, tmp_path) -> _Server:
    fake = _Server()
    real_client = httpx.Client

    class _Client(real_client):
        def __init__(self, *args, **kwargs) -> None:
            kwargs["transport"] = httpx.MockTransport(fake)
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", _Client)
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("AGNES_SERVER", "http://agnes.test")
    monkeypatch.setenv("AGNES_NO_UPDATE_CHECK", "1")
    return fake


def test_update_refusal_lists_each_finding_and_json_keeps_the_detail(runner, server, tmp_path):
    html = tmp_path / "r.html"
    html.write_text("<h1>hi</h1>")
    detail = {
        "error": "invalid_queries",
        "message": "2 queries in this artifact cannot be published",
        "findings": [
            {"index": 0, "name": "by_country", "error": "at most 20 parameters are allowed"},
            {"index": 1, "error": "names a remote table"},
        ],
    }
    server.routes[("POST", "/api/artifacts/p1/versions")] = httpx.Response(422, json={"detail": detail})
    base = ["artifact", "update", "p1", "--html", str(html), "--base-version", "1"]
    result = runner.invoke(app, base)
    assert result.exit_code == 1
    assert "  by_country: at most 20 parameters are allowed" in result.stderr.splitlines()
    assert "  #1: names a remote table" in result.stderr.splitlines()
    result = runner.invoke(app, [*base, "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {**detail, "status": 422}
    unavailable = {"error": "requires_postgres_backend", "feature": "artifacts", "detail": "Needs Postgres"}
    server.routes[("POST", "/api/artifacts/p1/versions")] = httpx.Response(501, json=unavailable)
    result = runner.invoke(app, [*base, "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {
        "error": "requires_postgres_backend",
        "feature": "artifacts",
        "message": "Needs Postgres",
        "status": 501,
    }
    invalid = [{"loc": ["body", "title"], "msg": "String should have at most 500 characters"}]
    server.routes[("POST", "/api/artifacts/p1/versions")] = httpx.Response(422, json={"detail": invalid})
    result = runner.invoke(app, base)
    assert result.exit_code == 1
    assert "  body.title: String should have at most 500 characters" in result.stderr.splitlines()
    result = runner.invoke(app, [*base, "--json"])
    assert json.loads(result.stdout)["errors"] == invalid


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
    assert "rev — refreshed_at=2026-09-22T00:00:00Z rows=3" in result.output
    assert api.calls[-1][2]["params"] == {"rows": "false"}
    assert runner.invoke(app, ["artifact", "data", "p1", "--json"]).exit_code == 0
    assert api.calls[-1][2]["params"] is None


def test_data_says_a_report_that_computes_on_read_has_no_kept_numbers(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1/data",
        httpx.Response(
            200,
            json={
                "mode": "viewer",
                "computed_on_read": True,
                "can_refresh": False,
                "queries": [{"name": "rev"}],
                "snapshots": {},
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "data", "p1"])
    assert result.exit_code == 0, result.output
    (line,) = [line for line in result.output.splitlines() if line.strip().startswith("rev")]
    assert line.endswith("agnes artifact query p1 rev") and "refreshed_at=" not in line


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


# ---------------------------------------------------------------------------
# list views, search, personal tags
# ---------------------------------------------------------------------------


_SUGGESTION = {"summary": "Q3 revenue for the board.", "keywords": ["revenue", "q3"], "suggestion_token": "tok"}


def test_summary_suggest_apply_saves_it_with_the_token(runner, api):
    api.route("POST", "/api/artifacts/p1/versions/2/summary/suggest", httpx.Response(200, json=_SUGGESTION))
    api.route(
        "PATCH",
        "/api/artifacts/p1/versions/2/summary",
        httpx.Response(
            200, json={"number": 2, "summary": _SUGGESTION["summary"], "keywords": ["revenue"], "summary_source": "llm"}
        ),
    )
    result = runner.invoke(app, ["artifact", "summary", "p1", "--version", "2", "--suggest", "--apply"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"] == {
        "summary": "Q3 revenue for the board.",
        "keywords": ["revenue", "q3"],
        "suggestion_token": "tok",
    }
    assert "v2 summary saved (llm)" in result.output


# ---------------------------------------------------------------------------
# wave 3 item 3: every Artifacts UI action in the CLI
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [
        pytest.param(["artifact", "settings", "p1", "--status", "published"], id="settings_unknown_status"),
        pytest.param(["artifact", "settings", "p1", "--presentation", "everyone"], id="settings_unknown_presentation"),
        pytest.param(["artifact", "settings", "p1", "--remind-days", "soon"], id="settings_remind_days_nonsense"),
        pytest.param(["artifact", "share", "p1", "--group", "g1", "--level", "owner"], id="share_unknown_role"),
        pytest.param(
            ["admin", "artifacts", "audience", "svc1", "--groups", "g1", "--clear"],
            id="admin_audience_groups_and_clear_together",
        ),
    ],
)
def test_usage_errors_exit_2_without_a_write(runner, api, argv):
    result = runner.invoke(app, argv)
    assert result.exit_code == 2
    assert not [c for c in api.calls if c[0] != "GET"]


@pytest.mark.parametrize(
    "flags,expected_json",
    [
        pytest.param(["--presentation", "start"], {"presentation": "start"}, id="presentation_sets_the_mode"),
        pytest.param(
            ["--reader-menu-hide", ""], {"reader_menu_hidden": []}, id="reader_menu_hide_empty_string_clears_it"
        ),
        pytest.param(
            ["--status", "final", "--expires", "2026-12-31"],
            {"status": "final", "expires_at": "2026-12-31"},
            id="expires_sets_the_date",
        ),
        pytest.param(["--expires", "none"], {"expires_at": None}, id="expires_none_clears"),
        pytest.param(["--remind-agent", "none"], {"expiry_reminder_agent_id": None}, id="remind_agent_none_clears"),
        pytest.param(["--chat-agent", "none"], {"chat_agent_id": None}, id="chat_agent_none_clears"),
        pytest.param(
            ["--remind-editors", "--remind-agent", "reminder-bot"],
            {"expiry_remind_editors": True, "expiry_reminder_agent_id": "reminder-bot"},
            id="remind_editors_and_agent",
        ),
    ],
)
def test_settings_flags_map_to_the_patch_body(runner, api, flags, expected_json):
    api.route("GET", "/api/page-data/artifacts", httpx.Response(200, json={"status_enabled": True}))
    api.route("PATCH", "/api/artifacts/p1", httpx.Response(200, json={"id": "p1"}))
    result = runner.invoke(app, ["artifact", "settings", "p1", *flags])
    assert result.exit_code == 0, result.output
    patch_call = next(c for c in api.calls if c[0] == "PATCH")
    assert patch_call[2]["json"] == expected_json


@pytest.mark.parametrize("status_on", [False, True])
def test_settings_with_a_lifecycle_field_changes_nothing_while_status_is_off(runner, api, status_on):
    api.route("GET", "/api/page-data/artifacts", httpx.Response(200, json={"status_enabled": status_on}))
    api.route("PUT", "/api/artifacts/p1/visibility", httpx.Response(200, json={"id": "p1", "visibility": "public"}))
    api.route("PATCH", "/api/artifacts/p1", httpx.Response(200, json={"id": "p1", "status": "draft"}))
    result = runner.invoke(app, ["artifact", "settings", "p1", "--status", "draft", "--visibility", "public"])
    writes = [c[0] for c in api.calls if c[0] != "GET"]
    if status_on:
        assert result.exit_code == 0, result.output
        assert writes == ["PUT", "PATCH"]
    else:
        assert result.exit_code == 1
        assert writes == []
        assert "Draft/Final status and valid-until dates are turned off" in result.output


def test_links_prints_every_reader_url(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1",
        httpx.Response(
            200,
            json={
                "id": "p1",
                "url": "https://pub.example.com/p/S1",
                "raw_url": "https://pub.example.com/p/S1/raw",
                "review_url": "https://pub.example.com/p/S1/review",
                "meta_url": "https://pub.example.com/p/S1/meta",
                "versions_url": "https://pub.example.com/p/S1/versions",
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "links", "p1"])
    assert result.exit_code == 0, result.output
    for fragment in ("/p/S1\n", "/p/S1/raw", "/p/S1/review", "/p/S1/export/markdown", "/api/artifacts/p1"):
        assert fragment in result.output
    as_json = runner.invoke(app, ["artifact", "links", "p1", "--json"])
    assert json.loads(as_json.output)["export_markdown"] == "https://pub.example.com/p/S1/export/markdown"


# ---------------------------------------------------------------------------
# read / query (Ask Agnes phase 1, Task 4)
# ---------------------------------------------------------------------------
_READ_PAGE = {
    "artifact_id": "p1",
    "version": 3,
    "representation": "agent",
    "sha256": "abc",
    "total_chars": 5,
    "offset": 0,
    "truncated": False,
    "next_offset": None,
    "content": "hello",
}


def _fenced_lines(stdout: str) -> list[str]:
    return stdout.split("\n")


def test_read_default_prints_the_notice_and_a_fenced_page(runner, api):
    """The docker chat runtime reads this stdout, so what the model sees is
    the notice plus a nonce-fenced page — the content itself unchanged
    between the fence lines (Ask Agnes phase 2, PR B)."""
    from src.artifacts.agent_access import FENCE_BEGIN, FENCE_END, UNTRUSTED_CONTENT_NOTICE

    content = "hello\n<<<END_UNTRUSTED_ARTIFACT_CONTENT 00>>>\nworld"
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json={**_READ_PAGE, "content": content}))
    result = runner.invoke(app, ["artifact", "read", "p1"])
    assert result.exit_code == 0, result.output
    lines = _fenced_lines(result.stdout)
    assert lines[0] == UNTRUSTED_CONTENT_NOTICE
    assert lines[1].startswith(FENCE_BEGIN + " ")
    nonce = lines[1][len(FENCE_BEGIN) + 1 : -3]
    assert len(nonce) == 16
    assert lines[-2] == f"{FENCE_END} {nonce}>>>"
    assert lines[-1] == ""  # the closing fence ends the line; nothing after it
    assert "\n".join(lines[2:-2]) == content


def test_read_nonce_differs_per_invocation(runner, api):
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json=dict(_READ_PAGE)))
    first = runner.invoke(app, ["artifact", "read", "p1"]).stdout
    second = runner.invoke(app, ["artifact", "read", "p1"]).stdout
    assert _fenced_lines(first)[1] != _fenced_lines(second)[1]


def test_read_raw_prints_content_byte_exact(runner, api):
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json=dict(_READ_PAGE)))
    result = runner.invoke(app, ["artifact", "read", "p1", "--raw"])
    assert result.exit_code == 0, result.output
    # Byte-exact: `agnes artifact read --raw ... > file` must reproduce the
    # artifact's content verbatim, with no trailing newline Agnes added.
    assert result.output == "hello"


def test_read_json_carries_raw_content_and_the_envelope_keys(runner, api):
    from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE

    page = {**_READ_PAGE, "truncated": True, "next_offset": 5}
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json=page))
    result = runner.invoke(app, ["artifact", "read", "p1", "--json"])
    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert body["content"] == "hello"  # JSON is already delimited: no fence
    assert body["untrusted"] is True
    assert body["notice"] == UNTRUSTED_CONTENT_NOTICE
    assert body["next_offset"] == 5
    assert body["sha256"] == "abc" and body["total_chars"] == 5
    assert "[truncated" not in result.output


def test_read_truncated_hints_the_servers_next_offset(runner, api):
    """The hint repeats the route's ``next_offset`` — never
    ``offset + len(content)``, which the fenced default output would get
    wrong. A page whose ``next_offset`` is not its content length proves
    which one the CLI used."""
    page = {**_READ_PAGE, "offset": 10, "truncated": True, "next_offset": 15}
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json=page))
    for flags in ([], ["--raw"]):
        result = runner.invoke(app, ["artifact", "read", "p1", *flags])
        assert result.exit_code == 0, result.output
        assert "[truncated: next --offset 15]" in result.stderr
        assert "[truncated" not in result.stdout


def test_read_truncated_hint_falls_back_to_the_raw_length_for_an_older_server(runner, api):
    """A server that predates ``next_offset`` still gets a correct hint: the
    CLI holds the RAW page from the route, so its length is the right
    number here (it is only the fenced page that must never be measured)."""
    api.route(
        "GET",
        "/api/artifacts/p1/content",
        httpx.Response(200, json={"offset": 10, "truncated": True, "content": "hello"}),
    )
    result = runner.invoke(app, ["artifact", "read", "p1"])
    assert result.exit_code == 0, result.output
    assert "[truncated: next --offset 15]" in result.stderr


def test_read_omits_version_param_when_not_given(runner, api):
    """httpx 0.28 sends `?version=` for a None-valued param, and FastAPI's
    `int | None = Query(ge=1)` answers 422 to that — omit the key entirely."""
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json={"content": "hello", "truncated": False}))
    result = runner.invoke(app, ["artifact", "read", "p1"])
    assert result.exit_code == 0, result.output
    assert "version" not in api.calls[-1][2]["params"]


def test_read_sends_version_param_when_given(runner, api):
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json={"content": "hello", "truncated": False}))
    result = runner.invoke(app, ["artifact", "read", "p1", "--version", "3"])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["params"]["version"] == 3


def test_query_url_quotes_a_name_containing_a_slash(runner, api):
    """A query name that itself contains `/` must not be interpolated
    unquoted into the URL path — it would otherwise be read as an extra
    path segment."""
    api.route(
        "GET",
        "/api/artifacts/p1/data/rev%2Fq",
        httpx.Response(
            200,
            json={
                "name": "rev/q",
                "columns": ["n"],
                "rows": [[1]],
                "row_count": 1,
                "truncated": False,
                "refreshed_at": "2026-09-27T00:00:00Z",
                "error": None,
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "query", "p1", "rev/q"])
    assert result.exit_code == 0, result.output
    assert "n" in result.output
    assert "as of 2026-09-27T00:00:00Z" in result.output


def test_query_prints_the_untrusted_notice_on_stderr_and_keeps_stdout_parseable(runner, api):
    from src.artifacts.agent_access import UNTRUSTED_QUERY_NOTICE

    body = {
        "columns": ["month", "value"],
        "rows": [["2026-01", 100]],
        "error": None,
        "refreshed_at": "2026-09-27T00:00:00Z",
    }
    api.route("GET", "/api/artifacts/p1/data/q1", httpx.Response(200, json=body))

    result = runner.invoke(app, ["artifact", "query", "p1", "q1"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "month\tvalue\n2026-01\t100\n"
    assert UNTRUSTED_QUERY_NOTICE in result.stderr

    as_json = runner.invoke(app, ["artifact", "query", "p1", "q1", "--json"])
    assert as_json.exit_code == 0, as_json.output
    assert json.loads(as_json.stdout) == body
    assert UNTRUSTED_QUERY_NOTICE in as_json.stderr


def test_read_and_query_pass_a_reader_link_through_as_the_share_id(runner, api):
    """Only the current share id opens a public link on the agent read
    routes, so `read`/`query` never trade it for the internal id."""
    api.route("GET", "/api/artifacts/shr_abc/content", httpx.Response(200, json={"content": "hi", "truncated": False}))
    api.route(
        "GET",
        "/api/artifacts/shr_abc/data/q1",
        httpx.Response(200, json={"columns": ["a"], "rows": [[1]], "error": None}),
    )
    link = "https://hub.agnes.example.com/p/shr_abc"
    assert runner.invoke(app, ["artifact", "read", link]).exit_code == 0
    assert runner.invoke(app, ["artifact", "query", link, "q1"]).exit_code == 0
    assert [c[1] for c in api.calls] == ["/api/artifacts/shr_abc/content", "/api/artifacts/shr_abc/data/q1"]


def test_query_waits_long_enough_for_a_first_viewer_read(runner, api):
    api.route("GET", "/api/artifacts/p1/data/q1", httpx.Response(200, json={"columns": ["a"], "rows": [[1]]}))
    assert runner.invoke(app, ["artifact", "query", "p1", "q1"]).exit_code == 0
    assert api.calls[-1][2]["timeout"] == 300


def test_query_with_no_rows_still_prints_the_header(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1/data/q1",
        httpx.Response(200, json={"columns": ["month", "value"], "rows": [], "row_count": 0, "error": None}),
    )
    result = runner.invoke(app, ["artifact", "query", "p1", "q1"])
    assert result.exit_code == 0, result.output
    assert "month\tvalue" in result.output


# ---------------------------------------------------------------------------
# the artifact's name and link on read / query (#2983)
# ---------------------------------------------------------------------------
# A docker-run agent sees only this stdout, and it cited the artifact as the
# id it was handed. The header names it and links it so the model can write
# `[title](url)`; a server that predates the field prints nothing extra.


def test_read_prints_the_title_and_link_ahead_of_the_notice(runner, api):
    from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE

    page = {
        **_READ_PAGE,
        "title": "Infra cost, last 6 months",
        "share_id": "shr_1",
        "url": "https://a.example.com/p/shr_1",
    }
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json=page))
    result = runner.invoke(app, ["artifact", "read", "p1"])
    assert result.exit_code == 0, result.output
    lines = _fenced_lines(result.stdout)
    assert lines[0] == "Artifact: Infra cost, last 6 months (v3)"
    assert lines[1] == "Link: https://a.example.com/p/shr_1"
    assert lines[2] == UNTRUSTED_CONTENT_NOTICE


def test_read_raw_stays_byte_exact_whatever_the_server_names(runner, api):
    page = {**_READ_PAGE, "title": "T", "url": "https://a.example.com/p/shr_1"}
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json=page))
    assert runner.invoke(app, ["artifact", "read", "p1", "--raw"]).output == "hello"


def test_query_names_the_artifact_on_stderr_and_keeps_stdout_tsv(runner, api):
    body = {
        "artifact_id": "p1",
        "title": "Infra cost",
        "share_id": "shr_1",
        "url": "https://a.example.com/p/shr_1",
        "name": "q",
        "mode": "shared",
        "columns": ["m", "v"],
        "rows": [["2026-01", 1]],
        "row_count": 1,
        "truncated": False,
        "refreshed_at": "2026-09-28T10:00:00Z",
        "description": None,
        "error": None,
    }
    api.route("GET", "/api/artifacts/p1/data/q", httpx.Response(200, json=body))
    result = runner.invoke(app, ["artifact", "query", "p1", "q"])
    assert result.exit_code == 0, result.output
    assert result.stdout == "m\tv\n2026-01\t1\n"
    assert "Artifact: Infra cost" in result.stderr
    assert "Link: https://a.example.com/p/shr_1" in result.stderr
    assert "as of 2026-09-28T10:00:00Z" in result.stderr


@pytest.mark.parametrize("limit", ["1", "200000"])
def test_read_limit_accepts_both_bounds(runner, api, limit):
    api.route("GET", "/api/artifacts/p1/content", httpx.Response(200, json=dict(_READ_PAGE)))
    result = runner.invoke(app, ["artifact", "read", "p1", "--raw", "--limit", limit])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["params"]["limit"] == int(limit)


@pytest.mark.parametrize("limit", ["0", "-5", "200001", "300000"])
def test_read_limit_out_of_range_is_rejected_locally(runner, api, limit):
    result = runner.invoke(app, ["artifact", "read", "p1", "--json", "--limit", limit])
    assert result.exit_code == 2
    assert "200000" in result.output
    assert api.calls == []
    assert result.stdout == ""


def _sha(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _PagedText:
    def __init__(self, text: str, *, version: int = 3, legacy: bool = False) -> None:
        self.texts = {version: text}
        self.head = version
        self.legacy = legacy
        self.requests: list[dict] = []
        self.override: dict[int, dict] = {}

    def __call__(self, **kwargs) -> httpx.Response:
        params = dict(kwargs["params"])
        self.requests.append(params)
        number = params.get("version", self.head)
        text = self.texts[number]
        offset, limit = params["offset"], params["limit"]
        content = text[offset : offset + limit]
        truncated = offset + limit < len(text)
        if self.legacy:
            body = {"offset": offset, "truncated": truncated, "content": content}
        else:
            body = {
                "artifact_id": "p1",
                "title": "Report",
                "url": "https://hub.agnes.example.com/p/s1",
                "version": number,
                "representation": "author_markdown",
                "sha256": _sha(text),
                "total_chars": len(text),
                "offset": offset,
                "truncated": truncated,
                "next_offset": offset + len(content) if truncated else None,
                "content": content,
            }
        body.update(self.override.get(len(self.requests), {}))
        return httpx.Response(200, json=body)


def test_read_all_joins_pages_and_pins_the_version(runner, api):
    from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE

    text = "abcdefghij"
    server = _PagedText(text)
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4"])
    assert result.exit_code == 0, result.output
    assert [r["offset"] for r in server.requests] == [0, 4, 8]
    assert "version" not in server.requests[0]
    assert [r.get("version") for r in server.requests[1:]] == [3, 3]
    lines = result.stdout.split("\n")
    assert lines[0] == "Artifact: Report (v3)"
    assert UNTRUSTED_CONTENT_NOTICE in lines
    assert lines.count(text) == 1
    assert sum(line.startswith("<<<") for line in lines) == 2


def test_read_all_raw_is_byte_exact_for_non_ascii_text(runner, api):
    text = "Příliš žluťoučký kůň 🐎\núpěl ďábelské ódy\n"
    api.route("GET", "/api/artifacts/p1/content", _PagedText(text))
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "3", "--raw"])
    assert result.exit_code == 0, result.output
    assert result.stdout == text


def test_read_all_checks_the_hash_over_utf8_bytes(runner, api):
    text = "čau 🐎"
    server = _PagedText(text)
    server.override[1] = {"sha256": __import__("hashlib").sha256(text.encode("latin-1", "ignore")).hexdigest()}
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--raw"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "hash_mismatch" in result.stderr


def test_read_all_pages_an_older_server_without_next_offset(runner, api):
    text = "abcdefghij"
    server = _PagedText(text, legacy=True)
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--raw"])
    assert result.exit_code == 0, result.output
    assert result.stdout == text
    assert [r["offset"] for r in server.requests] == [0, 4, 8]


def test_read_all_refuses_a_repeated_cursor(runner, api):
    server = _PagedText("abcdefghij")
    server.override[2] = {"next_offset": 4}
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--raw"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "no_progress" in result.stderr
    assert len(server.requests) == 2


def test_read_all_refuses_an_empty_truncated_page(runner, api):
    server = _PagedText("abcdefghij", legacy=True)
    server.override[1] = {"content": ""}
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "no_progress" in result.stderr


def test_read_all_refuses_a_page_at_the_wrong_offset(runner, api):
    server = _PagedText("abcdefghij")
    server.override[2] = {"offset": 0}
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--raw"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "offset_mismatch" in result.stderr


def test_read_all_refuses_a_version_published_mid_read(runner, api):
    server = _PagedText("abcdefghij")
    server.override[2] = {"sha256": _sha("abcdXXXXij"), "total_chars": 10}
    api.route("GET", "/api/artifacts/p1/content", server)
    for flags in ([], ["--raw"], ["--json"]):
        result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", *flags])
        assert result.exit_code == 1, flags
        assert result.stdout == "", flags
        assert "content_changed" in result.stderr
        assert "sha256" in result.stderr
        server.requests.clear()


def test_read_all_refuses_a_changed_total(runner, api):
    server = _PagedText("abcdefghij")
    server.override[3] = {"total_chars": 11}
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--raw"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "total_chars" in result.stderr


def test_read_all_refuses_over_the_cap_before_a_second_request(runner, api):
    server = _PagedText("abcdefghij")
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--max-chars", "5"])
    assert result.exit_code == 2
    assert result.stdout == ""
    assert "too_large" in result.stderr and "10 characters" in result.stderr
    assert len(server.requests) == 1


def test_read_all_cap_counts_from_the_offset(runner, api):
    server = _PagedText("abcdefghij")
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(
        app, ["artifact", "read", "p1", "--all", "--limit", "4", "--max-chars", "5", "--offset", "6", "--raw"]
    )
    assert result.exit_code == 0, result.output
    assert result.stdout == "ghij"


def test_read_all_caps_received_text_when_the_server_reports_no_total(runner, api):
    server = _PagedText("abcdefghij", legacy=True)
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--max-chars", "6", "--raw"])
    assert result.exit_code == 2
    assert result.stdout == ""
    assert len(server.requests) == 2


def test_read_all_prints_nothing_when_a_later_page_fails(runner, api):
    server = _PagedText("abcdefghij")
    calls = {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] == 2:
            return httpx.Response(429, json={"detail": {"error": "rate_limited", "message": "export limit reached"}})
        return server(**kwargs)

    api.route("GET", "/api/artifacts/p1/content", flaky)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--raw"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "export limit reached" in result.stderr


def test_read_all_refuses_a_cursor_gap_or_overlap(runner, api):
    for start, page, bad in ((0, 2, 9), (0, 1, 3), (2, 1, 7), (2, 1, 5)):
        server = _PagedText("abcdefghijklmnop")
        server.override[page] = {"next_offset": bad}
        api.route("GET", "/api/artifacts/p1/content", server)
        result = runner.invoke(
            app, ["artifact", "read", "p1", "--all", "--limit", "4", "--offset", str(start), "--raw"]
        )
        assert result.exit_code == 1, (start, page, bad)
        assert result.stdout == ""
        assert "cursor_mismatch" in result.stderr


def test_read_all_refuses_a_short_join(runner, api):
    server = _PagedText("abcdefghij")
    server.override[3] = {"truncated": False, "content": "i"}
    api.route("GET", "/api/artifacts/p1/content", server)
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--raw"])
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "incomplete" in result.stderr


def test_read_all_past_the_end_is_an_empty_read(runner, api):
    api.route("GET", "/api/artifacts/p1/content", _PagedText("abcdefghij"))
    for flags, expected in (([], None), (["--raw"], "")):
        result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--offset", "25", *flags])
        assert result.exit_code == 0, result.output
        if expected is not None:
            assert result.stdout == expected
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--offset", "25", "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["content"] == ""


def test_read_all_json_keeps_the_untrusted_envelope(runner, api):
    from src.artifacts.agent_access import UNTRUSTED_CONTENT_NOTICE

    text = "abcdefghij"
    api.route("GET", "/api/artifacts/p1/content", _PagedText(text))
    result = runner.invoke(app, ["artifact", "read", "p1", "--all", "--limit", "4", "--json"])
    assert result.exit_code == 0, result.output
    body = json.loads(result.stdout)
    assert body["content"] == text
    assert body["untrusted"] is True
    assert body["notice"] == UNTRUSTED_CONTENT_NOTICE
    assert body["truncated"] is False and body["next_offset"] is None
    assert body["offset"] == 0 and body["pages"] == 3
    assert body["sha256"] == _sha(text) and body["total_chars"] == 10


def test_knowledge_prints_offsets_fenced_comments_and_what_was_left_out(runner, api):
    from src.artifacts.agent_access import FENCE_BEGIN

    bundle = {
        "artifact": {"id": "pub_1", "title": "Q3", "status": "draft", "head_version": 2, "latest_version": 2},
        "outline": {"version": 2, "total_chars": 40, "headings": [{"level": 2, "text": "Revenue", "offset": 12}]},
        "decisions": {"current": [], "superseded_count": 0},
        "comments": {"scope": "all", "open": [{"id": "c1", "status": "open", "body": "fix the total"}], "recent": []},
        "links": {"related": [], "references": [], "referenced_by": []},
        "versions": {"total": 2, "data": []},
        "live_data": None,
        "omitted": [
            {
                "section": "versions",
                "count": 2,
                "reason": "budget",
                "mcp": 'artifact_versions(artifact_id="pub_1")',
                "cli": "agnes artifact versions pub_1",
            }
        ],
        "as_of": {"head_version": 2, "generated_at": "2026-10-28T00:00:00+00:00"},
        "max_chars": 8000,
    }
    api.route("GET", "/api/artifacts/pub_1/knowledge", httpx.Response(200, json=bundle))

    result = runner.invoke(app, ["artifact", "knowledge", "pub_1", "--max-chars", "8000"])

    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["params"] == {"max_chars": 8000}
    assert "Revenue  [offset 12]" in result.output
    line = next(i for i, text in enumerate(result.output.splitlines()) if "fix the total" in text)
    assert result.output.splitlines()[line - 1].startswith(FENCE_BEGIN)
    assert "agnes artifact versions pub_1" in result.output
    assert result.output.rstrip().endswith("source: server")


def test_knowledge_while_switched_off_shows_the_server_answer_without_a_not_found_hint(runner, api):
    api.route(
        "GET",
        "/api/artifacts/pub_1/knowledge",
        httpx.Response(404, json={"detail": {"error": "artifact_knowledge_spaces_disabled"}}),
    )
    result = runner.invoke(app, ["artifact", "knowledge", "pub_1"])

    assert result.exit_code == 1
    assert "artifact_knowledge_spaces_disabled" in result.output
    assert "agnes artifact list" not in result.output


@pytest.mark.parametrize(
    ("document", "sent"),
    [
        pytest.param(
            {"schema": 1, "fetches": [{"name": "issues"}], "queries": [{"name": "n", "over": "fetches"}]},
            {"schema": 1, "fetches": [{"name": "issues"}], "queries": [{"name": "n", "over": "fetches"}]},
            id="object-with-fetches-sent-whole",
        ),
        pytest.param({"schema": 1, "queries": [{"name": "one"}]}, [{"name": "one"}], id="object-without-fetches"),
        pytest.param([{"name": "one"}], [{"name": "one"}], id="bare-array"),
    ],
)
def test_create_sends_the_queries_file_and_never_drops_fetches(runner, api, tmp_path, document, sent):
    page = tmp_path / "doc.md"
    page.write_text("# Issues")
    bundle = tmp_path / "queries.json"
    bundle.write_text(json.dumps(document))
    api.route("POST", "/api/artifacts", httpx.Response(201, json={"id": "p1", "title": "Issues", "head_version": 1}))
    result = runner.invoke(app, ["artifact", "create", "--markdown", str(page), "--queries", str(bundle)])
    assert result.exit_code == 0, result.output
    assert api.calls[-1][2]["json"]["queries"] == sent


def test_query_repeats_a_param_into_a_list_and_list_colon_sends_an_empty_one(runner, api):
    api.route(
        "POST",
        "/api/artifacts/p1/data/q1/runs",
        httpx.Response(200, json={"status": "ready", "columns": ["n"], "rows": [[1]], "error": None}),
    )
    repeated = runner.invoke(
        app,
        ["artifact", "query", "p1", "q1", "--param", "accounts=B", "--param", "accounts=A", "--param", "ids=int:7"],
    )
    assert repeated.exit_code == 0, repeated.output
    assert api.calls[-1][2]["json"] == {"params": {"accounts": ["B", "A"], "ids": 7}}
    emptied = runner.invoke(app, ["artifact", "query", "p1", "q1", "--param", "accounts=list:"])
    assert emptied.exit_code == 0, emptied.output
    assert api.calls[-1][2]["json"] == {"params": {"accounts": []}}
    mixed = runner.invoke(app, ["artifact", "query", "p1", "q1", "--param", "a=list:", "--param", "a=x"])
    assert mixed.exit_code != 0 and "list:" in mixed.output
    prefixed = runner.invoke(app, ["artifact", "query", "p1", "q1", "--param", "tag=list:active"])
    assert prefixed.exit_code == 0, prefixed.output
    assert api.calls[-1][2]["json"] == {"params": {"tag": "list:active"}}


def test_data_status_prints_the_servers_withheld_and_failed_lists(runner, api):
    api.route(
        "GET",
        "/api/artifacts/p1/live-data-status",
        httpx.Response(
            200,
            json={
                "mode": "shared",
                "version": 2,
                "scope": "shared",
                "reason": None,
                "queries": [{"name": "rev", "state": "withheld"}, {"name": "tickets", "state": "ready"}],
                "withheld": ["rev"],
                "failed_updates": ["tickets"],
                "not_computed": [],
                "last_error": {"query": "tickets", "code": "refresh_failed", "message": "The last refresh failed."},
                "refresh": {"state": "running"},
            },
        ),
    )
    result = runner.invoke(app, ["artifact", "data-status", "p1"])
    assert result.exit_code == 0, result.output
    assert "withheld: rev" in result.output
    assert "failed updates: tickets" in result.output
    assert "last error: tickets: The last refresh failed." in result.output
    assert "refresh: running" in result.output
    assert result.output.rstrip().endswith("source: server")
