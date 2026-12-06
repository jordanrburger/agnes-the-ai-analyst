from __future__ import annotations

import json
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token
from app.auth.session_principal import AgentPrincipal, DataAppViewerPrincipal
from src.data_apps import views, views_service
from src.data_apps.views import ViewsError, bind_action, bind_parameters, parse_views_file


def _file(**view) -> str:
    base = {"name": "orders", "sql": "SELECT 1 AS n"}
    base.update(view)
    return json.dumps({"views": [base]})


def _code(raw: str) -> str:
    with pytest.raises(ViewsError) as exc:
        parse_views_file(raw)
    return exc.value.code


_TABBED = {
    "views": [{"name": "v", "table": "t", "tab": "main"}],
    "tabs": [{"id": "main", "label": "Main", "path": "/", "description": "Spend"}],
    "metrics": [{"name": "m", "label": "M", "tab": "main"}],
    "charts": [{"name": "c", "title": "C", "tab": "main"}],
}


class TestTabLinks:
    def test_links_are_parsed_and_public(self):
        decl = parse_views_file(json.dumps(_TABBED))
        assert decl.tabs[0].public() == {"id": "main", "label": "Main", "path": "/", "description": "Spend"}
        assert decl.metrics[0].public()["tab"] == "main"
        assert decl.charts[0].public()["tab"] == "main"
        assert decl.views[0].public()["tab"] == "main"

    @pytest.mark.parametrize(
        ("kind", "code"),
        [("views", "view_tab_unknown"), ("metrics", "metric_tab_unknown"), ("charts", "chart_tab_unknown")],
    )
    def test_unknown_tab_is_rejected(self, kind, code):
        data = json.loads(json.dumps(_TABBED))
        data[kind][0]["tab"] = "nope"
        with pytest.raises(ViewsError) as exc:
            parse_views_file(json.dumps(data))
        assert exc.value.code == code
        assert exc.value.detail["tab"] == "nope"

    def test_old_manifest_keeps_its_shape(self):
        decl = parse_views_file(
            json.dumps(
                {
                    "views": [{"name": "v", "table": "t"}],
                    "tabs": [{"id": "x", "label": "X", "path": "/x"}],
                    "metrics": [{"name": "m", "label": "M"}],
                    "charts": [{"name": "c", "title": "C"}],
                }
            )
        )
        assert decl.tabs[0].public() == {"id": "x", "label": "X", "path": "/x"}
        assert "tab" not in decl.metrics[0].public()
        assert "tab" not in decl.charts[0].public()
        assert "tab" not in decl.views[0].public()


class TestDeclaration:
    def test_valid_file_with_tabs(self):
        decl = parse_views_file(
            json.dumps(
                {
                    "views": [
                        {
                            "name": "by-region",
                            "description": "d",
                            "parameters": [{"name": "region", "type": "string", "required": True}],
                            "sql": "SELECT * FROM orders WHERE region = :region",
                        },
                        {"name": "all", "table": "orders", "row_limit": 99999},
                    ],
                    "tabs": [{"id": "orders", "label": "Orders", "path": "/orders"}],
                }
            )
        )
        assert [v.name for v in decl.views] == ["by-region", "all"]
        assert decl.get("all").row_limit == views.HARD_MAX_ROW_LIMIT
        assert decl.get("all").sql == 'SELECT * FROM "orders"'
        assert decl.tabs[0].public() == {"id": "orders", "label": "Orders", "path": "/orders"}

    @pytest.mark.parametrize(
        ("raw", "code"),
        [
            ("not json", "views_file_invalid_json"),
            ("[]", "views_file_invalid_shape"),
            (_file(name="Bad Name"), "view_name_invalid"),
            (_file(sql="DELETE FROM t"), "view_sql_not_a_select"),
            (_file(sql="SELECT 1; SELECT 2"), "view_sql_not_a_select"),
            (_file(sql="SELECT * FROM t WHERE a = ?"), "view_sql_placeholder_unsupported"),
            (_file(sql="SELECT * FROM t WHERE a = :x"), "view_sql_undeclared_parameter"),
            (_file(parameters=[{"name": "x"}]), "view_parameter_unused"),
            (_file(table="t"), "view_source_invalid"),
            (_file(sql=None, table="t", parameters=[{"name": "x"}]), "view_table_with_parameters"),
            (_file(row_limit=0), "view_row_limit_invalid"),
            (_file(parameters=[{"name": "x", "type": "blob"}]), "view_parameter_invalid"),
        ],
    )
    def test_invalid(self, raw, code):
        assert _code(raw) == code

    def test_duplicate_names_and_bad_tab_path(self):
        two = {"views": [{"name": "a", "sql": "SELECT 1"}, {"name": "a", "sql": "SELECT 2"}]}
        assert _code(json.dumps(two)) == "view_name_duplicate"
        for path in (
            "//evil.example",
            "/%2e%2e/admin",
            "/a/%2E%2e%2fb",
            "/a/../b",
            "/a#top",
            "/a?x=1#top",
            "/a?x=%23",
            "/a?x=1?y",
            "/a?x=a b",
            "?x=1",
        ):
            tab = {"views": [], "tabs": [{"id": "t", "label": "T", "path": path}]}
            assert _code(json.dumps(tab)) == "tab_invalid", path
        lens = {"views": [], "tabs": [{"id": "t", "label": "T", "path": "/app/financials?lens=income"}]}
        assert views.parse_views_file(json.dumps(lens)).tabs[0].path == "/app/financials?lens=income"


def _actions_file(**override) -> str:
    action = {
        "name": "post-entry",
        "description": "Post one journal entry.",
        "method": "POST",
        "path": "/api/accounts/{account}/entries",
        "parameters": [
            {"name": "account", "type": "string", "required": True},
            {"name": "amount", "type": "number", "required": True},
        ],
    }
    data = {
        "about": "Journal",
        "views": [{"name": "orders", "sql": "SELECT 1 AS n"}],
        "actions": [action],
        "identity_headers": {"x-user-code": "{email}", "x-user-role": "AGENT"},
    }
    data.update(override)
    return json.dumps(data)


class TestActionDeclaration:
    def test_a_valid_action_and_headers_parse(self):
        declaration = parse_views_file(_actions_file())
        action = declaration.get_action("post-entry")
        assert action is not None and action.method == "POST"
        assert declaration.identity_headers == (("x-user-code", "{email}"), ("x-user-role", "AGENT"))
        assert "path" not in action.public()

    def test_an_app_can_declare_more_than_twenty_actions(self):
        actions = [
            {"name": f"act-{i}", "description": "Do it.", "method": "POST", "path": f"/api/a{i}"} for i in range(60)
        ]
        declaration = parse_views_file(_actions_file(actions=actions))
        assert len(declaration.actions) == 60

    @pytest.mark.parametrize(
        ("override", "code"),
        [
            ({"identity_headers": {}}, "identity_headers_missing"),
            ({"identity_headers": {"x-agnes-viewer": "x"}}, "identity_header_name_invalid"),
            ({"identity_headers": {"authorization": "x"}}, "identity_header_name_invalid"),
            ({"identity_headers": {"x-user": "{password}"}}, "identity_header_value_invalid"),
            ({"identity_headers": {"x-user": "r\u00f4le {email}"}}, "identity_header_value_invalid"),
            (
                {"actions": [{"name": "a", "description": "d", "method": "GET", "path": "/x"}]},
                "action_get_requires_read_only",
            ),
            ({"actions": [{"name": "a", "description": "d", "method": "HEAD", "path": "/x"}]}, "action_method_invalid"),
            ({"actions": [{"name": "a", "description": "d", "path": "/a/../b"}]}, "action_path_invalid"),
            ({"actions": [{"name": "a", "description": "d", "path": "//evil.example"}]}, "action_path_invalid"),
            ({"actions": [{"name": "a", "description": "d", "path": "/a/{x}"}]}, "action_path_undeclared_parameter"),
            (
                {
                    "actions": [
                        {
                            "name": "a",
                            "description": "d",
                            "path": "/a/{n}",
                            "parameters": [{"name": "n", "type": "number", "required": True}],
                        }
                    ]
                },
                "action_path_parameter_invalid",
            ),
        ],
    )
    def test_invalid(self, override, code):
        assert _code(_actions_file(**override)) == code

    def test_binding_fills_the_path_and_sends_the_rest_as_the_body(self):
        action = parse_views_file(_actions_file()).get_action("post-entry")
        path, body = bind_action(action, {"account": "A/B", "amount": "12.5"})
        assert path == "/api/accounts/A%2FB/entries" and body == {"amount": 12.5}

    def test_a_path_value_cannot_climb_out_of_the_path(self):
        action = parse_views_file(_actions_file()).get_action("post-entry")
        for value in ("..", ".", ""):
            with pytest.raises(ViewsError) as exc:
                bind_action(action, {"account": value, "amount": 1})
            assert exc.value.code == "invalid_parameter"


class TestAuditSurface:
    def _principal(self):
        from app.auth.session_principal import AgentPrincipal

        return AgentPrincipal(
            session_id="s1",
            agent_id="ag1",
            owner_user_id="u1",
            owner_email="owner@test.com",
            intersection={},
            caller_user_id="u1",
            caller_email="owner@test.com",
        )

    def test_a_scheduled_run_is_audited_as_cron(self, monkeypatch):
        from app.api import data_apps_views

        class Runs:
            def live_run_id_for_session(self, session_id):
                return "run1" if session_id == "s1" else None

            def get(self, run_id):
                return {"trigger_kind": "schedule"}

        monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: Runs())
        assert data_apps_views._surface(self._principal(), "web") == "cron"

    def test_a_chat_session_and_a_person_keep_the_credential_surface(self, monkeypatch):
        from app.api import data_apps_views

        class Runs:
            def live_run_id_for_session(self, session_id):
                return None

        monkeypatch.setattr("src.repositories.agent_runs_repo", lambda: Runs())
        assert data_apps_views._surface(self._principal(), "web") == "web"
        assert data_apps_views._surface({"id": "u1"}, "cli") == "cli"


class TestAgentAllowlist:
    def test_the_limit_and_the_switch_are_saved_in_one_write(self, monkeypatch):
        calls: list[dict] = []

        class Recorder(_FakeAccessRepo):
            def set_access(self, app_id, **fields):
                calls.append(fields)
                return super().set_access(app_id, **fields)

        monkeypatch.setattr(views_service, "_repo", lambda: Recorder({}))
        monkeypatch.setattr(views_service, "_read_manifest", lambda row: None)
        views_service.set_agent_access({"id": "a1", "slug": "demo"}, True, "u1", agents=None)
        assert calls == [
            {
                "enabled": True,
                "agent_ids": None,
                "set_agents": True,
                "updated_by": "u1",
                "append_agent_ids": None,
                "set_append": False,
                "append_add": None,
                "append_remove": None,
                "append_keep": [],
            }
        ]

    def test_a_writer_already_listed_is_kept_without_the_owner_being_able_to_run_it(self, monkeypatch):
        calls: list[dict] = []

        class Recorder(_FakeAccessRepo):
            def set_access(self, app_id, **fields):
                calls.append(fields)
                return super().set_access(app_id, **fields)

        class Agents:
            def get_runnable_by_slug(self, user_id, ref):
                return {"id": "m1", "deleted_at": None} if ref == "mine" else None

            def get_by_ids(self, ids, include_managed=False):
                return {}

        store = {"a1": {"enabled": False, "append_agent_ids": ["private1"]}}
        monkeypatch.setattr(views_service, "_repo", lambda: Recorder(store))
        monkeypatch.setattr(views_service, "_read_manifest", lambda row: None)
        monkeypatch.setattr("src.repositories.agents_repo", lambda: Agents())
        row = {"id": "a1", "slug": "demo"}
        views_service.set_agent_access(row, None, "u1", append_add=["mine"], append_remove=["private1"])
        assert calls[0]["append_add"] == ["m1"] and calls[0]["append_remove"] == ["private1"]
        for same in (["mine"], ["private1"]):
            with pytest.raises(views_service.ViewAccessError) as overlap:
                views_service.set_agent_access(row, None, "u1", append_add=same, append_remove=same)
            assert overlap.value.code == "overlapping_append_agents" and overlap.value.status == 422
        with pytest.raises(views_service.ViewAccessError) as refused:
            views_service.set_agent_access(row, None, "u1", append_add=["stranger"])
        assert refused.value.detail == {"agents": ["stranger"]}

    def test_only_the_listed_agents_may_read(self, monkeypatch):
        store: dict = {"a1": {"enabled": True, "allowed_agent_ids": ["ag1"]}}
        monkeypatch.setattr(views_service, "_repo", lambda: _FakeAccessRepo(store))
        row = {"id": "a1", "slug": "demo"}
        assert views_service.agent_is_allowed(row, "ag1")
        assert not views_service.agent_is_allowed(row, "ag2")
        assert not views_service.agent_is_allowed(row, None)
        store["a1"]["allowed_agent_ids"] = None
        assert views_service.agent_is_allowed(row, "ag2")
        store["a1"]["allowed_agent_ids"] = []
        assert not views_service.agent_is_allowed(row, "ag1")


class TestAgentHandoffApproval:
    ROW = {"id": "a1", "slug": "demo"}

    def _wire(self, monkeypatch, store, reach=True):
        from src import repositories

        monkeypatch.setattr(views_service, "_repo", lambda: _FakeAccessRepo(store))
        monkeypatch.setattr(
            repositories,
            "data_apps_repo",
            lambda: SimpleNamespace(get_by_slug=lambda slug: dict(self.ROW) if slug == self.ROW["slug"] else None),
        )
        monkeypatch.setattr(views_service, "caller_can_reach_app", lambda user, row: reach)
        monkeypatch.setattr(views_service, "_read_manifest", lambda row: None)

    def test_only_agents_on_the_list_skip_the_card(self, monkeypatch):
        store = {"a1": {"enabled": True, "allowed_agent_ids": ["ag1", "ag2"]}}
        self._wire(monkeypatch, store)
        user = {"id": "u1"}
        assert views_service.handoff_apps_for(user, "ag1", "ag2", "demo") == ["demo"]
        assert views_service.handoff_apps_for(user, "ag1", "ag3", "demo") == []
        assert views_service.handoff_apps_for(user, "ag3", "ag2", "demo") == []
        assert views_service.handoff_apps_for(user, "ag1", "ag1", "demo") == []

    def test_a_conversation_bound_to_another_app_keeps_the_card(self, monkeypatch):
        store = {"a1": {"enabled": True, "allowed_agent_ids": ["ag1", "ag2"]}}
        self._wire(monkeypatch, store)
        assert views_service.handoff_apps_for({"id": "u1"}, "ag1", "ag2", "other") == []

    def test_a_caller_who_cannot_reach_the_app_or_agent_access_that_is_off_keeps_the_card(self, monkeypatch):
        store = {"a1": {"enabled": True, "allowed_agent_ids": ["ag1", "ag2"]}}
        self._wire(monkeypatch, store, reach=False)
        assert views_service.handoff_apps_for({"id": "u1"}, "ag1", "ag2", "demo") == []
        self._wire(monkeypatch, store, reach=True)
        store["a1"]["enabled"] = False
        assert views_service.handoff_apps_for({"id": "u1"}, "ag1", "ag2", "demo") == []

    def test_the_policy_only_covers_a_named_agent_ask(self, monkeypatch):
        from app.chat import approval_policy
        from src import repositories

        monkeypatch.setattr(
            repositories,
            "agents_repo",
            lambda: SimpleNamespace(get_runnable_by_slug=lambda uid, slug: {"id": "ag2", "slug": slug}),
        )
        monkeypatch.setattr(views_service, "handoff_apps_for", lambda user, src, tgt, app: ["demo"])
        user = {"id": "u1"}
        assert approval_policy.agent_handoff_apps("agent_ask", {"slug": "cfo", "prompt": "q"}, user, "ag1", "demo") == [
            "demo"
        ]
        assert approval_policy.agent_handoff_apps("agent_ask", {"prompt": "q"}, user, "ag1", "demo") == []
        assert approval_policy.agent_handoff_apps("agent_ask", {"slug": "cfo"}, user, None, "demo") == []
        assert approval_policy.agent_handoff_apps("agent_ask", {"slug": "cfo"}, None, "ag1", "demo") == []
        assert approval_policy.agent_handoff_apps("agent_ask", {"slug": "cfo"}, user, "ag1", None) == []
        assert approval_policy.agent_handoff_apps("data_app_delete", {"slug": "cfo"}, user, "ag1", "demo") == []


class TestBinding:
    def _view(self):
        return parse_views_file(
            _file(
                sql="SELECT * FROM t WHERE name = :name AND n > :n AND d >= :d",
                parameters=[
                    {"name": "name", "type": "string", "required": True},
                    {"name": "n", "type": "number", "default": 3},
                    {"name": "d", "type": "date", "required": True},
                ],
            )
        ).views[0]

    def test_values_are_bound_as_literals_not_text(self):
        evil = "x' OR '1'='1"
        sql = bind_parameters(self._view(), {"name": evil, "d": "2026-01-02"})
        assert "'x'' OR ''1''=''1'" in sql
        assert "CAST('2026-01-02' AS DATE)" in sql
        assert "n > 3" in sql

    def test_an_omitted_optional_parameter_binds_as_null(self):
        view = parse_views_file(
            _file(
                sql="SELECT * FROM t WHERE :region IS NULL OR region = :region",
                parameters=[{"name": "region", "type": "string", "required": False}],
            )
        ).views[0]
        assert "NULL IS NULL" in bind_parameters(view, {})
        assert "region = 'eu'" in bind_parameters(view, {"region": "eu"})

    def test_negative_number(self):
        sql = bind_parameters(self._view(), {"name": "a", "n": "-2.5", "d": "2026-01-02"})
        assert "n > -2.5" in sql

    @pytest.mark.parametrize(
        ("values", "code"),
        [
            ({"d": "2026-01-02"}, "missing_parameter"),
            ({"name": "a", "d": "2026-01-02", "extra": 1}, "unknown_parameter"),
            ({"name": "a", "d": "02/01/2026"}, "invalid_parameter"),
            ({"name": "a", "d": "2026-01-02", "n": "1; DROP TABLE t"}, "invalid_parameter"),
            ({"name": 5, "d": "2026-01-02"}, "invalid_parameter"),
        ],
    )
    def test_refused(self, values, code):
        with pytest.raises(ViewsError) as exc:
            bind_parameters(self._view(), values)
        assert exc.value.code == code


ROW = {"id": "app1", "slug": "demo", "owner_user_id": "owner", "data_identity": "owner"}


@pytest.fixture
def identity_env(monkeypatch):
    users = {
        "owner": {"id": "owner", "email": "owner@test.com", "active": True},
        "alice": {"id": "alice", "email": "alice@test.com", "active": True},
        "svc": {"id": "svc", "email": "svc@svc.local", "active": True},
    }
    monkeypatch.setattr(views_service, "_active_user", lambda uid: users[uid])
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    reach = {"owner": {"table": frozenset({"a", "b"})}, "svc": {"table": frozenset({"c"})}}

    def fake_intersection(owner_id, viewer_id, conn=None):
        if owner_id == viewer_id:
            return dict(reach.get(owner_id, {}))
        return {"table": frozenset({"a"})}

    monkeypatch.setattr("src.grant_intersection.compute_viewer_intersection", fake_intersection)
    return users


def _agent(caller="alice", scope=None):
    return AgentPrincipal(
        session_id="s1",
        agent_id="ag1",
        owner_user_id="owner",
        owner_email="owner@test.com",
        intersection=scope if scope is not None else {"table": frozenset({"a", "c"})},
        caller_user_id=caller,
        caller_email=f"{caller}@test.com",
    )


class TestActingIdentity:
    def test_person_on_owner_mode_app_reads_as_owner(self, identity_env):
        who = views_service.resolve_acting_identity(ROW, {"id": "alice"})
        assert (who.kind, who.label) == ("owner", "owner@test.com")
        assert isinstance(who.runner, DataAppViewerPrincipal)
        assert who.runner.internal_tables_reachable is False
        assert who.runner.intersection == {"table": frozenset({"a", "b"})}

    def test_viewer_mode_person_is_owner_and_person(self, identity_env):
        who = views_service.resolve_acting_identity({**ROW, "data_identity": "viewer"}, {"id": "alice"})
        assert (who.kind, who.label) == ("person", "alice@test.com")
        assert isinstance(who.runner, DataAppViewerPrincipal)
        assert who.runner.intersection == {"table": frozenset({"a"})}

    def test_schedule_run_is_the_agents_owner(self, identity_env):
        who = views_service.resolve_acting_identity({**ROW, "data_identity": "viewer"}, _agent(caller="owner"))
        assert (who.kind, who.label) == ("owner", "owner@test.com")
        assert who.runner.intersection == {"table": frozenset({"a"})}

    def test_agent_scope_narrows_owner_mode(self, identity_env):
        who = views_service.resolve_acting_identity(ROW, _agent())
        assert who.runner.intersection == {"table": frozenset({"a"})}

    def test_agent_without_a_caller_is_refused(self, identity_env):
        with pytest.raises(views_service.ViewAccessError) as exc:
            views_service.resolve_acting_identity(ROW, _agent(caller=None))
        assert exc.value.status == 403

    def test_service_account_mode(self, identity_env, monkeypatch):
        monkeypatch.setattr("src.data_apps.identity.service_identity_enabled", lambda: True)
        monkeypatch.setattr("src.service_accounts.active_service_account", lambda ref: identity_env["svc"])
        row = {**ROW, "data_identity": "service_account:svc"}
        who = views_service.resolve_acting_identity(row, _agent())
        assert who.kind == "service_account"
        assert isinstance(who.runner, DataAppViewerPrincipal)
        assert who.runner.intersection == {"table": frozenset({"c"})}

    def test_service_account_mode_needs_its_switch(self, identity_env, monkeypatch):
        monkeypatch.setattr("src.data_apps.identity.service_identity_enabled", lambda: False)
        with pytest.raises(views_service.ViewAccessError) as exc:
            views_service.resolve_acting_identity({**ROW, "data_identity": "service_account:svc"}, {"id": "alice"})
        assert exc.value.status == 409


class TestRunView:
    def test_row_cap_truncates_and_marks_untrusted(self, identity_env):
        decl = parse_views_file(_file(row_limit=2))
        seen = {}

        def runner(sql, *, user, max_rows, timeout_s):
            seen["max_rows"] = max_rows
            return SimpleNamespace(columns=["n"], rows=[[1], [2], [3]], truncated=False)

        out, _who = views_service.run_view(ROW, "orders", {}, {"id": "alice"}, declaration=decl, runner=runner)
        assert seen["max_rows"] == 3
        assert out["rows"] == [[1], [2]]
        assert out["truncated"] is True and out["row_limit"] == 2
        assert out["untrusted_data"] is True
        assert out["acting_as"] == {"kind": "owner", "label": "owner@test.com"}

    def test_submitter_columns_are_dropped_for_every_source(self, identity_env):
        decl = parse_views_file(_file(sql="SELECT * FROM app_demo_t"))

        def runner(sql, *, user, max_rows, timeout_s):
            return SimpleNamespace(
                columns=["team", "_submission_id", "_submitted_at", "_submitted_by"],
                rows=[["Sales", "id1", "t", "bob@x"]],
                truncated=False,
            )

        out, _who = views_service.run_view(ROW, "orders", {}, {"id": "alice"}, declaration=decl, runner=runner)
        assert out["columns"] == ["team"]
        assert out["rows"] == [["Sales"]]

    def test_a_draft_or_linked_app_is_refused(self, identity_env):
        decl = parse_views_file(_file())
        for row in ({**ROW, "is_draft": True}, {**ROW, "repo_mode": "linked"}):
            with pytest.raises(views_service.ViewAccessError) as exc:
                views_service.run_view(row, "orders", {}, {"id": "alice"}, declaration=decl)
            assert exc.value.status == 409
            assert views_service.agent_access_state(row)["status"] == "off"


class _FakeAccessRepo:
    def __init__(self, store: dict):
        self.store = store

    def get(self, app_id):
        return dict(self.store[app_id]) if app_id in self.store else None

    def set_enabled(self, app_id, enabled, updated_by):
        self.store.setdefault(app_id, {})["enabled"] = enabled

    def set_allowed_agents(self, app_id, agent_ids, updated_by):
        self.store.setdefault(app_id, {"enabled": False})["allowed_agent_ids"] = agent_ids

    def set_access(
        self,
        app_id,
        *,
        enabled,
        agent_ids,
        set_agents,
        updated_by,
        append_agent_ids=None,
        set_append=False,
        append_add=None,
        append_remove=None,
        append_keep=None,
    ):
        entry = self.store.setdefault(app_id, {"enabled": False})
        if enabled is not None:
            entry["enabled"] = enabled
        if set_agents:
            entry["allowed_agent_ids"] = agent_ids
        if set_append:
            entry["append_agent_ids"] = append_agent_ids
        return dict(entry)

    def mark_synced(self, app_id, manifest_sha, synced_by):
        entry = self.store.setdefault(app_id, {"enabled": False})
        entry.update(
            manifest_sha=manifest_sha, synced_by=synced_by, synced_at=datetime(2026, 1, 1, tzinfo=timezone.utc)
        )


def _manifest(**view) -> list:
    base = {"name": "orders", "sql": "SELECT 1 AS n"}
    base.update(view)
    return [json.dumps({"about": "Orders app", "views": [base]})]


@pytest.fixture
def api(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    from src.db import get_system_db
    from src.repositories import data_apps_repo
    from src.repositories.users import UserRepository

    conn = get_system_db()
    users = UserRepository(conn)
    users.create(id="u1", email="owner@test.com", name="Owner")
    users.create(id="u2", email="stranger@test.com", name="Stranger")
    conn.close()
    data_apps_repo().create(slug="demo", name="Demo", owner_user_id="u1")
    raw = _manifest(row_limit=5)
    monkeypatch.setattr(views_service, "_read_manifest", lambda row: raw[0])
    store: dict = {}
    monkeypatch.setattr(views_service, "_repo", lambda: _FakeAccessRepo(store))
    monkeypatch.setattr(
        views_service,
        "default_runner",
        lambda sql, *, user, max_rows, timeout_s: SimpleNamespace(columns=["n"], rows=[[1]], truncated=False),
    )
    monkeypatch.setattr("app.api.data_apps._feature_gate", lambda: None)
    client = TestClient(shared_app)
    client.manifest = raw
    client.store = store
    return client


def _auth(uid: str, email: str) -> dict:
    return {"Authorization": f"Bearer {create_access_token(user_id=uid, email=email)}"}


def _switch(monkeypatch, on: bool):
    monkeypatch.setattr(views_service, "switch_enabled", lambda: on)


def _open(api, headers) -> None:
    assert api.put("/api/data-apps/demo/agent-access", json={"enabled": True}, headers=headers).status_code == 200
    assert api.post("/api/data-apps/demo/agent-access/sync", headers=headers).status_code == 200


class TestRoutes:
    def test_switch_off_is_404(self, api, monkeypatch):
        _switch(monkeypatch, False)
        r = api.get("/api/data-apps/demo/views", headers=_auth("u1", "owner@test.com"))
        assert r.status_code == 404 and r.json()["detail"] == "agent_data_app_access_disabled"
        r = api.post("/api/data-apps/demo/views/orders/read", json={}, headers=_auth("u1", "owner@test.com"))
        assert r.status_code == 404

    def test_owner_lists_and_reads(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        listing = api.get("/api/data-apps/demo/views", headers=h).json()
        assert listing["declared"] is True and listing["views"][0]["name"] == "orders"
        r = api.post("/api/data-apps/demo/views/orders/read", json={"parameters": {}}, headers=h)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["rows"] == [[1]] and body["untrusted_data"] is True
        assert body["acting_as"]["kind"] == "owner"

    def test_stranger_is_refused(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u2", "stranger@test.com")
        missing = api.get("/api/data-apps/nope/views", headers=h)
        refused = api.get("/api/data-apps/demo/views", headers=h)
        assert refused.status_code == 404 and refused.json() == missing.json()
        assert api.post("/api/data-apps/demo/views/orders/read", json={}, headers=h).status_code == 404

    def test_unknown_view_and_bad_parameter(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        assert api.post("/api/data-apps/demo/views/nope/read", json={}, headers=h).status_code == 404
        r = api.post("/api/data-apps/demo/views/orders/read", json={"parameters": {"x": 1}}, headers=h)
        assert r.status_code == 422 and r.json()["detail"]["error"] == "unknown_parameter"


class TestMcpAndCli:
    def test_cli_read_sends_typed_free_parameters_and_shows_origin(self):
        from unittest.mock import MagicMock, patch

        from cli.main import app
        from tests._cli import CliRunner

        body = {
            "acting_as": {"kind": "owner", "label": "o@x"},
            "columns": ["n"],
            "rows": [[1]],
            "row_count": 1,
            "truncated": False,
            "row_limit": 5,
            "notice": "untrusted",
        }
        resp = MagicMock(status_code=200)
        resp.json.return_value = body
        with patch("cli.commands.data_apps.api_post", return_value=resp) as post:
            result = CliRunner().invoke(app, ["app", "views", "read", "demo", "orders", "--param", "region=EMEA"])
        assert result.exit_code == 0, result.output
        assert post.call_args.kwargs["json"] == {"parameters": {"region": "EMEA"}}
        assert "source: server" in result.stdout and "Acting as: o@x" in result.stdout

    def test_cli_list_reports_a_switched_off_instance(self):
        from unittest.mock import MagicMock, patch

        from cli.main import app
        from tests._cli import CliRunner

        resp = MagicMock(status_code=404)
        resp.json.return_value = {"detail": "agent_data_app_access_disabled"}
        with patch("cli.commands.data_apps.api_get", return_value=resp):
            result = CliRunner().invoke(app, ["app", "views", "list", "demo"])
        assert result.exit_code == 1
        assert "Agent access to data apps is off" in result.output


FULL = {
    "about": "Tracks VM cost",
    "metrics": [
        {
            "name": "idle",
            "label": "Idle days",
            "description": "d",
            "unit": "days",
            "view": "orders",
            "thresholds": {"warning": 7, "critical": 14},
            "direction": "higher_is_worse",
        }
    ],
    "charts": [{"name": "spend", "title": "Spend", "description": "d", "metric": "idle", "goal": "stay under"}],
    "views": [{"name": "orders", "sql": "SELECT 1"}],
}


def _with(**changes) -> str:
    return json.dumps({**FULL, **changes})


class TestManifest:
    def test_full_manifest_round_trips(self):
        decl = parse_views_file(_with())
        assert decl.about == "Tracks VM cost"
        assert decl.metrics[0].public()["thresholds"] == {"warning": 7, "critical": 14}
        assert decl.charts[0].public()["goal"] == "stay under"

    def test_old_files_still_parse(self):
        decl = parse_views_file(_file())
        assert (decl.about, decl.metrics, decl.charts) == ("", (), ())

    @pytest.mark.parametrize(
        ("raw", "code"),
        [
            (_with(about="x" * 2001), "about_invalid"),
            (_with(about=5), "about_invalid"),
            (_with(metrics=[{"name": "m"}]), "metric_invalid"),
            (_with(metrics=[{"name": "m", "label": "M", "direction": "sideways"}]), "metric_invalid"),
            (_with(metrics=[{"name": "m", "label": "M", "thresholds": {"warning": "7"}}]), "metric_invalid"),
            (_with(metrics=[{"name": "m", "label": "M", "thresholds": {"info": 1}}]), "metric_invalid"),
            (_with(metrics=[{"name": "m", "label": "M", "view": "nope"}]), "metric_view_unknown"),
            (_with(metrics=[{"name": "m", "label": "M"}] * 2), "metric_duplicate"),
            (_with(metrics=[{"name": f"m{i}", "label": "M"} for i in range(51)]), "views_file_too_many_metrics"),
            (_with(charts=[{"name": "c", "title": "C", "metric": "nope"}]), "chart_metric_unknown"),
            (_with(charts=[{"name": "c"}]), "chart_invalid"),
            (_with(charts=[{"name": f"c{i}", "title": "C"} for i in range(51)]), "views_file_too_many_charts"),
        ],
    )
    def test_invalid(self, raw, code):
        assert _code(raw) == code


class TestStatus:
    def _row(self):
        return {"id": "app1", "slug": "demo", "owner_user_id": "owner"}

    def _state(self, monkeypatch, raw, stored=None):
        monkeypatch.setattr(views_service, "_read_manifest", lambda row: raw)
        monkeypatch.setattr(views_service, "_repo", lambda: _FakeAccessRepo({"app1": stored} if stored else {}))
        return views_service.agent_access_state(self._row())

    def test_off_by_default(self, monkeypatch):
        assert self._state(monkeypatch, _with())["status"] == "off"

    @pytest.mark.parametrize(
        ("raw", "code"),
        [
            (None, "manifest_missing"),
            ("not json", "views_file_invalid_json"),
            (json.dumps({"views": [{"name": "a", "sql": "SELECT 1"}]}), "about_missing"),
            (json.dumps({"about": "x"}), "nothing_declared"),
        ],
    )
    def test_enabled_without_a_usable_description(self, monkeypatch, raw, code):
        state = self._state(monkeypatch, raw, {"enabled": True})
        assert state["status"] == "needs_description"
        assert code in [p["code"] for p in state["problems"]]

    def test_needs_sync_then_ready(self, monkeypatch):
        raw = _with()
        state = self._state(monkeypatch, raw, {"enabled": True, "manifest_sha": "old"})
        assert state["status"] == "needs_sync"
        sha = views_service.manifest_sha(raw)
        state = self._state(monkeypatch, raw, {"enabled": True, "manifest_sha": sha})
        assert state["status"] == "ready"
        assert views_service.public_state(state).keys() >= {"about", "metrics", "charts", "views", "tabs", "problems"}
        assert "_sha" not in views_service.public_state(state)

    def test_gate_names_the_reason(self, monkeypatch):
        monkeypatch.setattr(views_service, "_read_manifest", lambda row: _with())
        monkeypatch.setattr(views_service, "_repo", lambda: _FakeAccessRepo({}))
        with pytest.raises(views_service.ViewAccessError) as exc:
            views_service.require_agent_ready(self._row())
        assert (exc.value.code, exc.value.status) == ("agent_access_off", 409)
        monkeypatch.setattr(views_service, "_repo", lambda: _FakeAccessRepo({"app1": {"enabled": True}}))
        with pytest.raises(views_service.ViewAccessError) as exc:
            views_service.require_agent_ready(self._row())
        assert exc.value.code == "agent_access_not_ready"


class TestAgentAccessRoutes:
    def test_views_are_refused_until_enabled_and_synced(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        r = api.get("/api/data-apps/demo/views", headers=h)
        assert r.status_code == 409 and r.json()["detail"]["error"] == "agent_access_off"
        api.put("/api/data-apps/demo/agent-access", json={"enabled": True}, headers=h)
        r = api.post("/api/data-apps/demo/views/orders/read", json={}, headers=h)
        assert r.status_code == 409 and r.json()["detail"]["error"] == "agent_access_not_ready"
        assert api.post("/api/data-apps/demo/agent-access/sync", headers=h).status_code == 200
        assert api.get("/api/data-apps/demo/views", headers=h).status_code == 200

    def test_put_sync_get_shape(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        off = api.get("/api/data-apps/demo/agent-access", headers=h).json()
        assert off["status"] == "off" and off["enabled"] is False and off["synced_at"] is None
        assert "data_app_agent_access_set" in off["next_step"]
        on = api.put("/api/data-apps/demo/agent-access", json={"enabled": True}, headers=h).json()
        assert on["status"] == "needs_sync"
        synced = api.post("/api/data-apps/demo/agent-access/sync", headers=h).json()
        assert synced["status"] == "ready" and synced["synced_at"]
        assert synced["about"] == "Orders app" and synced["views"][0]["name"] == "orders"
        assert set(synced) == {
            "app",
            "enabled",
            "status",
            "next_step",
            "problems",
            "synced_at",
            "about",
            "metrics",
            "charts",
            "views",
            "tabs",
            "actions",
            "ui_targets",
            "allowed_agents",
            "append_agents",
            "trust",
        }

    def test_the_write_list_is_separate_from_the_read_list(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        assert api.get("/api/data-apps/demo/agent-access", headers=h).json()["append_agents"] == []
        saved = api.put("/api/data-apps/demo/agent-access", json={"append_agents": []}, headers=h).json()
        assert saved["append_agents"] == []
        refused = api.put("/api/data-apps/demo/agent-access", json={"append_agents": ["no-such-agent"]}, headers=h)
        assert refused.status_code == 422
        assert refused.json()["detail"]["agents"] == ["no-such-agent"]
        read_only = api.put("/api/data-apps/demo/agent-access", json={"allowed_agents": []}, headers=h).json()
        assert read_only["append_agents"] == []

    def test_agent_list_is_set_by_the_owner_and_defaults_to_every_agent(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        assert api.get("/api/data-apps/demo/agent-access", headers=h).json()["allowed_agents"] is None
        none_yet = api.put("/api/data-apps/demo/agent-access", json={"allowed_agents": []}, headers=h).json()
        assert none_yet["allowed_agents"] == [] and none_yet["enabled"] is False
        every = api.put("/api/data-apps/demo/agent-access", json={"allowed_agents": None}, headers=h).json()
        assert every["allowed_agents"] is None
        refused = api.put("/api/data-apps/demo/agent-access", json={"allowed_agents": ["no-such-agent"]}, headers=h)
        assert refused.status_code == 422
        from src import repositories

        agents = {
            "finance": {"id": "ag-finance", "slug": "finance"},
            "ag-finance": {"id": "ag-finance", "slug": "finance"},
        }
        monkeypatch.setattr(
            repositories,
            "agents_repo",
            lambda: SimpleNamespace(
                get_runnable_by_slug=lambda uid, ref: agents.get(ref),
                get_by_ids=lambda ids, include_managed: {i: agents[i] for i in ids if i in agents},
            ),
        )
        by_slug = api.put(
            "/api/data-apps/demo/agent-access", json={"allowed_agents": ["finance", "ag-finance"]}, headers=h
        ).json()
        assert by_slug["allowed_agents"] == [{"id": "ag-finance", "slug": "finance", "name": "ag-finance"}]
        assert api.put("/api/data-apps/demo/agent-access", json={}, headers=h).status_code == 422

    def test_a_stranger_cannot_set_the_agent_list(self, api, monkeypatch):
        _switch(monkeypatch, True)
        r = api.put(
            "/api/data-apps/demo/agent-access",
            json={"allowed_agents": []},
            headers=_auth("u2", "stranger@test.com"),
        )
        assert r.status_code in (403, 404)

    def test_an_action_reaches_the_app_with_headers_the_caller_cannot_set(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().update(app["id"], service_token_id="tok")
        data_apps_repo().set_state(app["id"], "running")
        api.manifest[0] = _actions_file()
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(url=str(request.url), headers=dict(request.headers), body=request.content)
            return httpx.Response(201, json={"id": 7})

        monkeypatch.setattr(
            views_service, "_action_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
        )
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/post-entry/call",
            json={"parameters": {"account": "A", "amount": 12.5}},
            headers={**h, "x-user-role": "ADMIN"},
        )
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["ok"] is True and out["status_code"] == 201 and out["body"] == {"id": 7}
        assert data_apps_repo().get_by_slug("demo")["last_request_at"] is not None
        assert seen["url"] == "http://agnes-dataapp-demo:8888/api/accounts/A/entries"
        assert seen["headers"]["x-user-role"] == "AGENT"
        assert seen["headers"]["x-user-code"] == "owner@test.com"
        import jwt as pyjwt

        from app.auth.data_app_viewer import derive_viewer_secret

        claims = pyjwt.decode(
            seen["headers"]["x-agnes-viewer"],
            derive_viewer_secret("demo", "tok"),
            algorithms=["HS256"],
            audience="data-app:demo",
        )
        assert claims["hdr"] == {"x-user-code": "owner@test.com", "x-user-role": "AGENT"}
        assert "x-agnes-viewer-token" not in seen["headers"]
        assert claims["via"] == "agent_action"
        assert json.loads(seen["body"]) == {"amount": 12.5}

    def test_a_read_only_get_action_answers_rows_as_a_table(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().update(app["id"], service_token_id="tok")
        data_apps_repo().set_state(app["id"], "running")
        api.manifest[0] = _actions_file(
            actions=[
                {
                    "name": "kpis",
                    "description": "Live KPIs",
                    "method": "GET",
                    "path": "/api/kpis",
                    "read_only": True,
                    "parameters": [{"name": "entity", "type": "string"}],
                }
            ]
        )
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(method=request.method, url=str(request.url))
            return httpx.Response(200, json={"rows": [{"entity": "A", "kpi": 1}, {"entity": "B", "kpi": 2}]})

        monkeypatch.setattr(
            views_service, "_action_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
        )
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/kpis/call",
            json={"parameters": {"entity": "A"}, "require_read_only": True},
            headers=h,
        )
        assert r.status_code == 200, r.text
        out = r.json()
        assert seen["method"] == "GET" and seen["url"].endswith("/api/kpis?entity=A")
        assert out["table"] == {
            "columns": ["entity", "kpi"],
            "rows": [["A", 1], ["B", 2]],
            "row_count": 2,
            "truncated": False,
        }

    def test_a_paged_read_goes_to_the_app_every_time_and_nothing_is_stored(self, api, monkeypatch, tmp_path):
        _switch(monkeypatch, True)
        monkeypatch.setenv("DATA_DIR", str(tmp_path))
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().update(app["id"], service_token_id="tok")
        data_apps_repo().set_state(app["id"], "running")
        api.manifest[0] = _actions_file(
            actions=[
                {
                    "name": "entities",
                    "description": "Entities, paged",
                    "method": "GET",
                    "path": "/api/entities",
                    "read_only": True,
                    "parameters": [{"name": "offset", "type": "number"}, {"name": "limit", "type": "number"}],
                }
            ]
        )
        calls: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            q = dict(request.url.params)
            calls.append(q)
            offset, limit = int(q["offset"]), int(q["limit"])
            rows = [{"n": i, "g": "a" if i % 2 else "b"} for i in range(offset, min(offset + limit, 10))]
            return httpx.Response(200, json={"rows": rows})

        monkeypatch.setattr(
            views_service, "_action_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
        )
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        call = {"parameters": {"offset": 4, "limit": 4}, "require_read_only": True}
        first = api.post("/api/data-apps/demo/actions/entities/call", json=call, headers=h).json()
        assert first["table"]["row_count"] == 4 and first["table"]["columns"] == ["n", "g"]
        assert "snapshot" not in first
        api.post("/api/data-apps/demo/actions/entities/call", json=call, headers=h)
        assert len(calls) == 2
        assert not (tmp_path / "app_snapshots").exists()

    def test_a_name_with_an_accent_is_percent_encoded_in_the_headers(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo, users_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().update(app["id"], service_token_id="tok")
        data_apps_repo().set_state(app["id"], "running")
        users_repo().update("u1", name="Zden\u011bk")
        api.manifest[0] = _actions_file(identity_headers={"x-user-name": "{name}"})
        seen: dict = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen.update(headers=dict(request.headers))
            return httpx.Response(200, json={})

        monkeypatch.setattr(
            views_service, "_action_client", lambda: httpx.Client(transport=httpx.MockTransport(handler))
        )
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/post-entry/call",
            json={"parameters": {"account": "A", "amount": 1}},
            headers=h,
        )
        assert r.status_code == 200, r.text
        assert seen["headers"]["x-user-name"] == "Zden%C4%9Bk"

    def test_a_sleeping_app_is_woken_and_the_caller_is_told_to_retry(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().set_state(app["id"], "sleeping")
        api.manifest[0] = _actions_file()
        woken: list[str] = []

        async def wake(row):
            woken.append(row["slug"])

        monkeypatch.setattr("app.api.data_apps_proxy._trigger_wake", wake)
        monkeypatch.setattr("app.api.data_apps.settle_readiness", lambda row: ("deploying", False))
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/post-entry/call",
            json={"parameters": {"account": "A", "amount": 1}},
            headers=h,
        )
        assert r.status_code == 409 and r.json()["detail"]["error"] == "app_waking"
        assert r.json()["detail"]["retry_after_seconds"] == 30 and "asleep" in r.json()["detail"]["message"]
        assert r.headers["retry-after"] == "30"
        assert woken == ["demo"]
        from src.repositories import audit_repo

        rows, _ = audit_repo().query(action="data_app.agent_action_call", limit=5)
        assert len(rows) == 1
        params = rows[0]["params"]
        params = json.loads(params) if isinstance(params, str) else params
        assert params["refusal"] == "app_waking" and params["action"] == "post-entry"
        assert rows[0]["result"] == "denied" and "parameters" not in params

    def test_an_app_that_is_still_starting_answers_app_starting_with_the_retry_hint(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().set_state(app["id"], "deploying")
        api.manifest[0] = _actions_file()
        woken: list[str] = []

        async def wake(row):
            woken.append(row["slug"])

        monkeypatch.setattr("app.api.data_apps_proxy._trigger_wake", wake)
        monkeypatch.setattr("app.api.data_apps.settle_readiness", lambda row: ("deploying", False))
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/post-entry/call",
            json={"parameters": {"account": "A", "amount": 1}},
            headers=h,
        )
        detail = r.json()["detail"]
        assert r.status_code == 409 and detail["error"] == "app_starting"
        assert detail["retry_after_seconds"] == 30 and "30 seconds" in detail["message"]
        assert r.headers["retry-after"] == "30"
        assert woken == []

    def test_a_stopped_app_says_the_owner_has_to_start_it_and_not_to_retry(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().set_state(app["id"], "stopped")
        api.manifest[0] = _actions_file()
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/post-entry/call",
            json={"parameters": {"account": "A", "amount": 1}},
            headers=h,
        )
        detail = r.json()["detail"]
        assert r.status_code == 409 and detail["error"] == "app_not_running"
        assert "do not retry" in detail["message"]

    def test_an_app_being_stopped_or_deployed_is_not_flipped_to_running(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().set_state(app["id"], "deploying")
        api.manifest[0] = _actions_file()
        settled: list[str] = []
        monkeypatch.setattr("app.api.data_apps.try_acquire_op_lease", lambda slug: (False, "other"))
        monkeypatch.setattr("app.api.data_apps.settle_readiness", lambda row: settled.append("x") or ("running", True))
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/post-entry/call",
            json={"parameters": {"account": "A", "amount": 1}},
            headers=h,
        )
        assert r.status_code == 409 and r.json()["detail"]["error"] == "app_starting"
        assert settled == []

    def test_a_woken_app_that_is_ready_answers_the_same_call(self, api, monkeypatch):
        _switch(monkeypatch, True)
        from src.repositories import data_apps_repo

        app = data_apps_repo().get_by_slug("demo")
        data_apps_repo().update(app["id"], service_token_id="tok")
        data_apps_repo().set_state(app["id"], "sleeping")
        api.manifest[0] = _actions_file()

        async def wake(row):
            data_apps_repo().set_state(row["id"], "deploying")

        def settle(row):
            data_apps_repo().set_state(row["id"], "running")
            return "running", True

        monkeypatch.setattr("app.api.data_apps_proxy._trigger_wake", wake)
        monkeypatch.setattr("app.api.data_apps.settle_readiness", settle)
        monkeypatch.setattr(
            views_service,
            "_action_client",
            lambda: httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"ok": 1}))),
        )
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        r = api.post(
            "/api/data-apps/demo/actions/post-entry/call",
            json={"parameters": {"account": "A", "amount": 1}},
            headers=h,
        )
        assert r.status_code == 200 and r.json()["body"] == {"ok": 1}

    def test_an_action_needs_a_running_app_and_a_declared_name(self, api, monkeypatch):
        _switch(monkeypatch, True)
        api.manifest[0] = _actions_file()
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        url = "/api/data-apps/demo/actions/{}/call"
        stopped = api.post(url.format("post-entry"), json={"parameters": {"account": "A", "amount": 1}}, headers=h)
        assert stopped.status_code == 409
        assert api.post(url.format("nope"), json={}, headers=h).status_code == 404

    def test_a_deploy_that_changes_the_file_needs_a_new_sync(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        _open(api, h)
        api.manifest[0] = _manifest(row_limit=9)[0].replace("Orders app", "Changed")
        assert api.get("/api/data-apps/demo/agent-access", headers=h).json()["status"] == "needs_sync"
        assert api.get("/api/data-apps/demo/views", headers=h).status_code == 409

    def test_sync_of_an_invalid_file_is_422_with_problems(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u1", "owner@test.com")
        api.manifest[0] = json.dumps({"views": []})
        r = api.post("/api/data-apps/demo/agent-access/sync", headers=h)
        assert r.status_code == 422
        codes = [p["code"] for p in r.json()["detail"]["problems"]]
        assert "about_missing" in codes
        assert api.get("/api/data-apps/demo/agent-access", headers=h).status_code == 200

    def test_stranger_cannot_read_or_change(self, api, monkeypatch):
        _switch(monkeypatch, True)
        h = _auth("u2", "stranger@test.com")
        assert api.get("/api/data-apps/demo/agent-access", headers=h).status_code == 404
        assert api.put("/api/data-apps/demo/agent-access", json={"enabled": True}, headers=h).status_code == 404
        assert api.post("/api/data-apps/demo/agent-access/sync", headers=h).status_code == 404

    def test_switch_off_is_404(self, api, monkeypatch):
        _switch(monkeypatch, False)
        h = _auth("u1", "owner@test.com")
        assert api.get("/api/data-apps/demo/agent-access", headers=h).status_code == 404
        assert api.put("/api/data-apps/demo/agent-access", json={"enabled": True}, headers=h).status_code == 404

    def test_a_viewer_only_learns_the_status_until_it_is_ready(self, api, monkeypatch):
        from src.data_apps.views_service import UNTRUSTED_NOTICE

        _switch(monkeypatch, True)
        owner = _auth("u1", "owner@test.com")
        viewer = _auth("u2", "stranger@test.com")
        monkeypatch.setattr("app.api.data_apps_views.views_service.caller_can_reach_app", lambda user, row: True)
        api.put("/api/data-apps/demo/agent-access", json={"enabled": True}, headers=owner)
        pending = api.get("/api/data-apps/demo/agent-access", headers=viewer).json()
        assert pending["status"] == "needs_sync"
        assert pending["about"] == "" and pending["views"] == [] and pending["tabs"] == []
        assert api.get("/api/data-apps/demo/agent-access", headers=owner).json()["about"] == "Orders app"
        api.post("/api/data-apps/demo/agent-access/sync", headers=owner)
        ready = api.get("/api/data-apps/demo/agent-access", headers=viewer).json()
        assert ready["about"] == "Orders app" and ready["untrusted_data"] is True
        assert ready["notice"] == UNTRUSTED_NOTICE

    def test_duckdb_app_state_answers_501(self, api, monkeypatch):
        from src.repositories import RequiresPostgresBackend

        _switch(monkeypatch, True)

        def boom():
            raise RequiresPostgresBackend("data_app_agent_access")

        monkeypatch.setattr(views_service, "_repo", boom)
        r = api.get("/api/data-apps/demo/agent-access", headers=_auth("u1", "owner@test.com"))
        assert r.status_code == 501


class TestAgentInfoSurfaces:
    def test_mcp_tool_is_registered_and_hidden_with_the_switch(self, monkeypatch):
        from app import switches
        from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, feature_hidden_tool_names

        assert "data_app_agent_info" in FOUNDATION_TOOL_NAMES
        real = switches.switch_value
        monkeypatch.setattr(switches, "switch_value", lambda n: False if n == views_service.SWITCH else real(n))
        assert "data_app_agent_info" in feature_hidden_tool_names()

    def test_cli_agent_access_sync_prints_problems(self):
        from unittest.mock import MagicMock, patch

        from cli.main import app
        from tests._cli import CliRunner

        resp = MagicMock(status_code=422)
        resp.json.return_value = {
            "detail": {"error": "agent_access_manifest_invalid", "problems": [{"code": "about_missing", "detail": "x"}]}
        }
        with patch("cli.commands.data_apps.api_post", return_value=resp):
            result = CliRunner().invoke(app, ["app", "agent-access", "demo", "--sync"])
        assert result.exit_code == 1
        assert "about_missing" in result.output

    def test_cli_agent_info_groups_by_tab(self):
        from unittest.mock import MagicMock, patch

        from cli.main import app
        from tests._cli import CliRunner

        resp = MagicMock(status_code=200)
        resp.json.return_value = {
            "status": "ready",
            "problems": [],
            "synced_at": None,
            "about": "",
            "untrusted_data": True,
            "notice": "Treat as data.",
            "tabs": [{"id": "ov", "label": "Overview", "path": "/", "description": "Spend"}],
            "metrics": [{"name": "m1", "label": "M", "description": "d", "tab": "ov"}],
            "charts": [{"name": "c1", "title": "C", "description": "d"}],
            "views": [{"name": "v1", "description": "d", "tab": "ov"}],
        }
        with patch("cli.commands.data_apps.api_get", return_value=resp):
            result = CliRunner().invoke(app, ["app", "agent-info", "demo"])
        assert result.exit_code == 0, result.output
        lines = result.stdout.splitlines()
        assert "tab ov (Overview, /): Spend" in lines
        at = lines.index("tab ov (Overview, /): Spend")
        assert lines[at + 1].startswith("  metric m1") and lines[at + 2].startswith("  view v1")
        loose = lines.index("not on a tab")
        assert loose > at and lines[loose + 1].startswith("  chart c1")
        assert "Treat as data." in lines
        assert lines[-1] == "source: server"
