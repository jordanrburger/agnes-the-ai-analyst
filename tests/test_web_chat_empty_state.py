"""``GET /api/chat/landing`` — what the chat's empty state is built from."""

from __future__ import annotations

from types import SimpleNamespace


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _enable_rail_chat(seeded_app, monkeypatch) -> None:
    monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
    monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "1")
    seeded_app["client"].app.state.chat_config = SimpleNamespace(enabled=True)

    import app.services.admin_dashboard as admin_dashboard
    import app.web.chrome_state as chrome_state

    class _HasCompanyTables:
        def count_non_internal(self):
            return 3

        def list_all(self):
            return [{"id": "orders", "source_type": "keboola", "query_mode": "local"}]

    monkeypatch.setattr(chrome_state, "table_registry_repo", lambda: _HasCompanyTables())
    monkeypatch.setattr(
        admin_dashboard,
        "resolve_journey",
        lambda: {
            "setup": {
                "steps": [{"key": "tables", "done": True, "failed": False, "cta": "x", "href": "/x"}],
                "complete": False,
                "done_count": 1,
                "total": 6,
                "summary": "",
            }
        },
    )


def _landing(seeded_app):
    resp = seeded_app["client"].get("/api/chat/landing", headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestWhatCountsAsAnEmptyInstance:
    def test_an_instance_holding_only_agnes_own_tables_is_empty(self, seeded_app, monkeypatch):
        _enable_rail_chat(seeded_app, monkeypatch)
        import app.web.chrome_state as chrome_state

        class _OnlyInternal:
            def count_non_internal(self):
                return 0

            def list_all(self):
                return [
                    {"id": "agnes_audit", "source_type": "internal", "query_mode": "internal"},
                    {"id": "agnes_sessions", "source_type": "internal", "query_mode": "internal"},
                ]

        monkeypatch.setattr(chrome_state, "table_registry_repo", lambda: _OnlyInternal())
        body = _landing(seeded_app)
        assert body["landing_state"] == "setup"
        assert body["admin_notice"] is not None

    def test_one_company_table_is_not_an_empty_instance(self, seeded_app, monkeypatch):
        _enable_rail_chat(seeded_app, monkeypatch)
        import app.web.chrome_state as chrome_state

        class _HasOne:
            def count_non_internal(self):
                return 1

            def list_all(self):
                return [{"id": "orders", "source_type": "keboola", "query_mode": "local"}]

        monkeypatch.setattr(chrome_state, "table_registry_repo", lambda: _HasOne())
        assert _landing(seeded_app)["landing_state"] != "setup"


class TestTheDefaultAgentsStarters:
    def test_the_plain_chats_starters_come_from_reachable_packages(self, seeded_app, monkeypatch):
        _enable_rail_chat(seeded_app, monkeypatch)
        reach = _landing(seeded_app)["chat_agent_reach"]
        assert "__default__" in reach
        entry = reach["__default__"]
        assert set(entry) == {
            "reach",
            "skills",
            "starters",
            "scoped",
            "state",
            "blocked",
            "reach_more",
            "skills_more",
            "connection_issues",
        }, entry
        for starter in entry["starters"]:
            assert starter["text"].strip(), starter
            assert starter["source"]["name"], starter

    def test_a_reachable_package_the_caller_LOSES_stops_being_suggested(self, seeded_app, monkeypatch):
        _enable_rail_chat(seeded_app, monkeypatch)
        import src.rbac as rbac

        monkeypatch.setattr(rbac, "get_accessible_ids", lambda *a, **k: frozenset())
        narrowed = _landing(seeded_app)["chat_agent_reach"]["__default__"]
        assert all(s["source"]["kind"] != "data_package" for s in narrowed["starters"])
        assert narrowed["reach"] == []
        assert narrowed["blocked"] == 0

    def test_the_route_hands_the_grant_gate_a_user_and_a_connection(self, seeded_app, monkeypatch):
        _enable_rail_chat(seeded_app, monkeypatch)
        import src.rbac as rbac
        from app.resource_types import ResourceType

        seen: list = []

        def _strict(user, resource_type, conn=None):
            if isinstance(user, dict) and user.get("id") and isinstance(resource_type, str):
                seen.append(resource_type)
            return frozenset()

        monkeypatch.setattr(rbac, "get_accessible_ids", _strict)
        _landing(seeded_app)
        assert ResourceType.DATA_PACKAGE.value in seen

    def test_requires_login(self, seeded_app):
        resp = seeded_app["client"].get("/api/chat/landing", follow_redirects=False)
        assert resp.status_code in (401, 403)
