from __future__ import annotations

import pytest

SOURCE_ID = "src_tracker"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _url(source_id: str = SOURCE_ID) -> str:
    return f"/api/admin/mcp-sources/{source_id}/member-access"


def _seed_source(*, source_id: str = SOURCE_ID, scope: str = "per_user", auth_method: str = "bearer") -> None:
    from src.mcp_source_grants import ensure_default_mcp_source_grant
    from src.repositories import mcp_sources_repo

    mcp_sources_repo().upsert(
        id=source_id,
        name=source_id.replace("src_", ""),
        transport="http",
        url="https://mcp.example.com/mcp",
        auth_method=auth_method,
        scope=scope,
    )
    ensure_default_mcp_source_grant(source_id)


def _group(name: str, *members: str) -> str:
    from src.repositories import user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=name, created_by="admin1")
    for user_id in members:
        user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="admin1")
    return group["id"]


def _tool(name: str, *, read_only: bool) -> dict:
    return {"name": name, "description": f"{name} tool", "input_schema": {"type": "object"}, "read_only": read_only}


@pytest.fixture
def upstream(monkeypatch):
    calls: list[str | None] = []
    state = {"tools": [_tool("search_issues", read_only=True), _tool("create_issue", read_only=False)]}

    async def _introspect(src, *, caller_user_id=None):
        calls.append(caller_user_id)
        if isinstance(state["tools"], Exception):
            raise state["tools"]
        return list(state["tools"])

    async def _allowed(src):
        return True

    monkeypatch.setattr("connectors.mcp.extractor.introspect_source_async", _introspect)
    monkeypatch.setattr("app.services.mcp_member_access._dial_allowed", _allowed)
    return {"calls": calls, "state": state}


@pytest.fixture
def vault(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


@pytest.fixture
def pg(seeded_app_both, vault):
    return seeded_app_both


def _grants(source_id: str = SOURCE_ID) -> dict[str, dict[str, bool]]:
    from src.repositories import tool_registry_repo

    repo = tool_registry_repo()
    return {
        t["original_name"]: {g["group_id"]: g["allow_mutating"] for g in repo.grant_rows_for_tool(t["tool_id"])}
        for t in repo.list_for_source(source_id)
    }


def _source_grant_groups(source_id: str = SOURCE_ID) -> set[str]:
    from src.repositories import resource_grants_repo

    return {
        r["group_id"]
        for r in resource_grants_repo().list_all(resource_type="mcp_source")
        if r["resource_id"] == source_id
    }


class TestDuckDbFailsClean:
    def test_routes_answer_the_typed_501(self, seeded_app_both):
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("DuckDB half")
        _seed_source()
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        for resp in (
            c.get(_url(), headers=_h(token)),
            c.put(_url(), json={"group_ids": ["x"]}, headers=_h(token)),
            c.delete(_url(), headers=_h(token)),
        ):
            assert resp.status_code == 501, resp.text
            assert resp.json()["error"] == "requires_postgres_backend"

    def test_storing_a_token_still_works_without_the_feature(self, seeded_app_both, vault, upstream):
        if seeded_app_both["backend"] != "duckdb":
            pytest.skip("DuckDB half")
        _seed_source()
        c, token = seeded_app_both["client"], seeded_app_both["admin_token"]
        r = c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=_h(token))
        assert r.status_code == 204, r.text
        assert upstream["calls"] == []


class TestAccessRules:
    @pytest.mark.pg_only
    def test_only_admins_reach_the_routes(self, pg):
        _seed_source()
        c, token = pg["client"], pg["analyst_token"]
        assert c.get(_url(), headers=_h(token)).status_code == 403
        assert c.put(_url(), json={"group_ids": ["x"]}, headers=_h(token)).status_code == 403
        assert c.delete(_url(), headers=_h(token)).status_code == 403

    @pytest.mark.pg_only
    def test_unknown_source_and_group_are_refused(self, pg):
        _seed_source()
        c, token = pg["client"], pg["admin_token"]
        assert c.get(_url("nope"), headers=_h(token)).status_code == 404
        r = c.put(_url(), json={"group_ids": ["no-such-group"]}, headers=_h(token))
        assert r.status_code == 404
        assert r.json()["detail"]["error"] == "user_group_not_found"
        assert c.put(_url(), json={"group_ids": []}, headers=_h(token)).status_code == 422


class TestSetAndRead:
    @pytest.mark.pg_only
    def test_a_source_starts_without_member_access(self, pg):
        _seed_source()
        r = pg["client"].get(_url(), headers=_h(pg["admin_token"]))
        assert r.status_code == 200, r.text
        assert r.json()["enabled"] is False
        assert r.json()["group_ids"] == []

    @pytest.mark.pg_only
    def test_put_replaces_the_default_everyone_grant_and_is_audited(self, pg):
        from src.repositories import audit_repo

        _seed_source()
        sales = _group("Sales", "analyst1")
        c, token = pg["client"], pg["admin_token"]
        r = c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["access"] == {
            "source_id": SOURCE_ID,
            "enabled": True,
            "group_ids": [sales],
            "allow_writes": False,
            "updated_by": "admin1",
            "updated_at": body["access"]["updated_at"],
        }
        assert body["discovery"]["attempted"] is False
        assert _source_grant_groups() == {sales}
        assert c.get(_url(), headers=_h(token)).json()["group_ids"] == [sales]
        rows, _ = audit_repo().query(action="mcp_source.member_access.set", limit=50)
        assert rows and rows[0]["resource"] == f"mcp_source:{SOURCE_ID}"

    @pytest.mark.pg_only
    def test_clear_keeps_grants_already_written(self, pg, upstream):
        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        assert c.delete(_url(), headers=_h(token)).status_code == 204
        assert c.get(_url(), headers=_h(token)).json()["enabled"] is False
        assert _grants()["search_issues"] == {sales: False}


class TestDiscovery:
    @pytest.mark.pg_only
    def test_a_shared_source_is_listed_as_soon_as_it_is_enabled(self, pg, upstream):
        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        r = pg["client"].put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        assert r.json()["discovery"] == {"attempted": True, "listed": 2, "registered": 2, "error": None}
        assert upstream["calls"] == [None]
        assert _grants() == {"search_issues": {sales: False}, "create_issue": {sales: False}}

    @pytest.mark.pg_only
    def test_a_members_first_connect_finds_and_grants_the_tools(self, pg, upstream):
        _seed_source()
        sales = _group("Sales", "analyst1")
        c = pg["client"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        assert _grants() == {}

        r = c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=_h(pg["analyst_token"]))
        assert r.status_code == 204, r.text
        assert upstream["calls"] == ["analyst1"]
        assert _grants() == {"search_issues": {sales: False}, "create_issue": {sales: False}}

        from src.repositories import tool_registry_repo

        create = tool_registry_repo().get(f"{SOURCE_ID}__create_issue")
        search = tool_registry_repo().get(f"{SOURCE_ID}__search_issues")
        assert create["mutating"] is True
        assert search["mutating"] is False
        assert search["exposed_name"] == "search_issues"

    @pytest.mark.pg_only
    def test_discovery_adds_only_and_never_reenables(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        repo = tool_registry_repo()
        row = repo.get(f"{SOURCE_ID}__create_issue")
        repo.upsert(**{k: row[k] for k in _UPSERT_KEYS}, enabled=False)
        upstream["state"]["tools"] = [_tool("search_issues", read_only=False), _tool("close_issue", read_only=False)]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))

        assert repo.get(f"{SOURCE_ID}__create_issue")["enabled"] is False
        assert repo.get(f"{SOURCE_ID}__search_issues")["mutating"] is False
        assert repo.get(f"{SOURCE_ID}__close_issue") is not None

    @pytest.mark.pg_only
    def test_a_tool_named_like_an_agnes_tool_is_registered_under_the_source_prefix(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        upstream["state"]["tools"] = [_tool("get_issue", read_only=True)]
        pg["client"].put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        row = tool_registry_repo().get(f"{SOURCE_ID}__get_issue")
        assert row["original_name"] == "get_issue"
        assert row["exposed_name"] == "tracker_get_issue"
        assert _grants() == {"get_issue": {sales: False}}

    @pytest.mark.pg_only
    def test_a_prefixed_name_never_takes_a_name_the_server_also_offers(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        upstream["state"]["tools"] = [_tool("get_issue", read_only=True), _tool("tracker_get_issue", read_only=True)]
        pg["client"].put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        repo = tool_registry_repo()
        assert repo.get(f"{SOURCE_ID}__tracker_get_issue")["exposed_name"] == "tracker_get_issue"
        assert repo.get(f"{SOURCE_ID}__get_issue") is None

    @pytest.mark.pg_only
    def test_a_name_another_source_already_exposes_gets_the_prefix(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source(source_id="src_other", scope="shared")
        tool_registry_repo().upsert(
            tool_id="src_other__search_issues",
            source_id="src_other",
            original_name="search_issues",
            exposed_name="search_issues",
            mode="passthrough",
        )
        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        pg["client"].put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        assert tool_registry_repo().get(f"{SOURCE_ID}__search_issues")["exposed_name"] == "tracker_search_issues"
        assert tool_registry_repo().get(f"{SOURCE_ID}__create_issue")["exposed_name"] == "create_issue"

    @pytest.mark.pg_only
    def test_a_failing_upstream_never_fails_the_connect(self, pg, upstream):
        _seed_source()
        sales = _group("Sales", "analyst1")
        c = pg["client"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        upstream["state"]["tools"] = RuntimeError("upstream down")
        r = c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=_h(pg["analyst_token"]))
        assert r.status_code == 204, r.text
        assert _grants() == {}

    @pytest.mark.pg_only
    def test_a_source_without_member_access_is_never_listed_on_connect(self, pg, upstream):
        _seed_source()
        c = pg["client"]
        r = c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=_h(pg["admin_token"]))
        assert r.status_code == 204, r.text
        assert upstream["calls"] == []


class TestGrants:
    @pytest.mark.pg_only
    def test_allow_writes_opens_and_closes_the_write_tools(self, pg, upstream):
        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        c, token = pg["client"], pg["admin_token"]
        r = c.put(_url(), json={"group_ids": [sales], "allow_writes": True}, headers=_h(token))
        assert r.status_code == 200, r.text
        assert _grants() == {"search_issues": {sales: False}, "create_issue": {sales: True}}

        r = c.put(_url(), json={"group_ids": [sales], "allow_writes": False}, headers=_h(token))
        assert r.json()["grants"] == {"added": 0, "updated": 1, "removed": 0}
        assert _grants()["create_issue"] == {sales: False}

    @pytest.mark.pg_only
    def test_changing_the_groups_keeps_a_per_tool_write_opt_in(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        ops = _group("Ops")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        tool_registry_repo().add_grant(f"{SOURCE_ID}__create_issue", sales, allow_mutating=True)
        r = c.put(_url(), json={"group_ids": [sales, ops]}, headers=_h(token))
        assert r.json()["grants"]["updated"] == 0
        assert _grants()["create_issue"] == {sales: True, ops: False}

    @pytest.mark.pg_only
    def test_a_write_grant_on_a_tool_that_turned_read_only_is_closed(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        ops = _group("Ops")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales], "allow_writes": True}, headers=_h(token))
        repo = tool_registry_repo()
        tool = repo.get(f"{SOURCE_ID}__create_issue")
        kept = (
            "tool_id",
            "source_id",
            "original_name",
            "exposed_name",
            "mode",
            "input_schema",
            "description",
            "enabled",
        )
        repo.upsert(**{k: tool[k] for k in kept}, mutating=False)
        c.put(_url(), json={"group_ids": [sales, ops], "allow_writes": True}, headers=_h(token))
        assert _grants()["create_issue"] == {sales: False, ops: False}

    @pytest.mark.pg_only
    def test_narrowing_the_groups_takes_their_tool_grants_away(self, pg, upstream):
        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        ops = _group("Ops")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales, ops]}, headers=_h(token))
        assert _grants()["search_issues"] == {sales: False, ops: False}

        r = c.put(_url(), json={"group_ids": [ops]}, headers=_h(token))
        assert r.json()["grants"]["removed"] == 2
        assert _grants()["search_issues"] == {ops: False}
        assert _source_grant_groups() == {ops}

    @pytest.mark.pg_only
    def test_revoking_the_source_grant_on_the_access_page_takes_the_tools_away(self, pg, upstream):
        from src.repositories import resource_grants_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        ops = _group("Ops")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales, ops]}, headers=_h(token))
        row = next(
            r
            for r in resource_grants_repo().list_all(resource_type="mcp_source")
            if r["resource_id"] == SOURCE_ID and r["group_id"] == sales
        )
        assert c.delete(f"/api/admin/grants/{row['id']}", headers=_h(token)).status_code == 204
        assert _grants() == {"search_issues": {ops: False}, "create_issue": {ops: False}}
        assert _source_grant_groups() == {ops}

    @pytest.mark.pg_only
    def test_a_group_that_never_held_the_source_keeps_its_hand_made_grant(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        other = _group("Other")
        tool_registry_repo().add_grant(f"{SOURCE_ID}__create_issue", other, allow_mutating=True)
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        assert _grants()["create_issue"] == {sales: False, other: True}


class TestLaterChanges:
    @pytest.mark.pg_only
    def test_a_tool_the_admin_registers_later_is_granted(self, pg, upstream):
        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        r = c.post(
            "/api/admin/mcp-tools",
            json={
                "tool_id": f"{SOURCE_ID}__list_projects",
                "source_id": SOURCE_ID,
                "original_name": "list_projects",
                "exposed_name": "list_projects",
                "mode": "passthrough",
            },
            headers=_h(token),
        )
        assert r.status_code == 201, r.text
        assert _grants()["list_projects"] == {sales: False}

    @pytest.mark.pg_only
    def test_a_group_granted_on_the_access_page_gets_the_tools(self, pg, upstream):
        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        ops = _group("Ops")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales], "allow_writes": True}, headers=_h(token))
        r = c.post(
            "/api/admin/grants",
            json={"group_id": ops, "resource_type": "mcp_source", "resource_id": SOURCE_ID},
            headers=_h(token),
        )
        assert r.status_code == 201, r.text
        assert _grants() == {"search_issues": {sales: False, ops: False}, "create_issue": {sales: True, ops: True}}

    @pytest.mark.pg_only
    def test_the_last_group_cannot_be_revoked_on_the_access_page(self, pg, upstream):
        from src.repositories import resource_grants_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        row = next(
            r for r in resource_grants_repo().list_all(resource_type="mcp_source") if r["resource_id"] == SOURCE_ID
        )
        r = c.delete(f"/api/admin/grants/{row['id']}", headers=_h(token))
        assert r.status_code == 409, r.text
        assert r.json()["detail"]["error"] == "member_access_last_group"
        assert _source_grant_groups() == {sales}
        assert _grants()["search_issues"] == {sales: False}

    @pytest.mark.pg_only
    def test_a_batch_may_replace_the_last_group_but_not_remove_it(self, pg, upstream):
        from src.repositories import resource_grants_repo

        _seed_source(scope="shared")
        sales = _group("Sales", "analyst1")
        ops = _group("Ops")
        c, token = pg["client"], pg["admin_token"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(token))
        row = next(
            r for r in resource_grants_repo().list_all(resource_type="mcp_source") if r["resource_id"] == SOURCE_ID
        )
        revoke = {"op": "delete", "grant_id": row["id"]}

        r = c.post("/api/admin/grants:batch", json={"items": [revoke]}, headers=_h(token))
        assert r.status_code == 422, r.text
        assert r.json()["detail"]["items"][0]["error"] == "member_access_last_group"
        assert _source_grant_groups() == {sales}

        add = {"op": "create", "group_id": ops, "resource_type": "mcp_source", "resource_id": SOURCE_ID}
        r = c.post("/api/admin/grants:batch", json={"items": [add, revoke]}, headers=_h(token))
        assert r.status_code == 200, r.text
        assert _source_grant_groups() == {ops}

    @pytest.mark.pg_only
    def test_a_per_tool_revoke_survives_the_next_connect(self, pg, upstream):
        _seed_source()
        sales = _group("Sales", "analyst1")
        c = pg["client"]
        admin, member = _h(pg["admin_token"]), _h(pg["analyst_token"])
        c.put(_url(), json={"group_ids": [sales]}, headers=admin)
        c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=member)
        r = c.delete(f"/api/admin/mcp-tools/{SOURCE_ID}__create_issue/grants/{sales}", headers=admin)
        assert r.status_code == 204, r.text
        upstream["state"]["tools"] = upstream["state"]["tools"] + [_tool("close_issue", read_only=False)]
        c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok2"}, headers=member)
        assert _grants() == {"search_issues": {sales: False}, "create_issue": {}, "close_issue": {sales: False}}

    @pytest.mark.pg_only
    def test_a_per_tool_write_opt_in_survives_the_next_connect(self, pg, upstream):
        from src.repositories import tool_registry_repo

        _seed_source()
        sales = _group("Sales", "analyst1")
        c = pg["client"]
        member = _h(pg["analyst_token"])
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=member)
        tool_registry_repo().add_grant(f"{SOURCE_ID}__create_issue", sales, allow_mutating=True)
        c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok2"}, headers=member)
        assert _grants()["create_issue"] == {sales: True}

    @pytest.mark.pg_only
    def test_clearing_during_a_slow_listing_registers_nothing(self, pg, monkeypatch):
        from src.repositories import mcp_source_member_access_repo

        _seed_source()
        sales = _group("Sales", "analyst1")
        c = pg["client"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))

        async def _introspect(src, *, caller_user_id=None):
            mcp_source_member_access_repo().delete(SOURCE_ID)
            return [_tool("list_docs", read_only=True)]

        async def _allowed(src):
            return True

        monkeypatch.setattr("connectors.mcp.extractor.introspect_source_async", _introspect)
        monkeypatch.setattr("app.services.mcp_member_access._dial_allowed", _allowed)
        r = c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=_h(pg["analyst_token"]))
        assert r.status_code == 204, r.text
        assert _grants() == {}


class TestMemberVisibility:
    @pytest.mark.pg_only
    def test_a_member_sees_and_may_connect_before_any_tool_exists(self, pg):
        from app.services.per_user_connections import connection_statuses

        _seed_source(auth_method="bearer")
        sales = _group("Sales", "analyst1")
        c = pg["client"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))

        cards = {s["id"]: s for s in connection_statuses({"id": "analyst1"})}
        assert cards[SOURCE_ID]["can_act"] is True
        r = c.get(f"/api/mcp/sources/{SOURCE_ID}/my-secret", headers=_h(pg["analyst_token"]))
        assert r.status_code == 200, r.text

    @pytest.mark.pg_only
    def test_someone_outside_the_groups_sees_nothing(self, pg):
        from app.services.per_user_connections import connection_statuses

        _seed_source(auth_method="bearer")
        ops = _group("Ops")
        c = pg["client"]
        c.put(_url(), json={"group_ids": [ops]}, headers=_h(pg["admin_token"]))

        assert SOURCE_ID not in {s["id"] for s in connection_statuses({"id": "analyst1"})}
        r = c.get(f"/api/mcp/sources/{SOURCE_ID}/my-secret", headers=_h(pg["analyst_token"]))
        assert r.status_code == 403

    @pytest.mark.pg_only
    def test_a_source_without_member_access_stays_hidden_until_a_tool_is_granted(self, pg):
        from app.services.per_user_connections import connection_statuses

        _seed_source(auth_method="bearer")
        assert SOURCE_ID not in {s["id"] for s in connection_statuses({"id": "analyst1"})}

    @pytest.mark.pg_only
    def test_discovered_read_tools_reach_the_member(self, pg, upstream):
        _seed_source()
        sales = _group("Sales", "analyst1")
        c = pg["client"]
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))
        c.put(f"/api/mcp/sources/{SOURCE_ID}/my-secret", json={"value": "tok"}, headers=_h(pg["analyst_token"]))
        r = c.get("/api/mcp/passthrough/tools", headers=_h(pg["analyst_token"]))
        assert r.status_code == 200, r.text
        names = {t["exposed_name"] for t in r.json()}
        assert {"search_issues", "create_issue"} <= names


class TestOAuthSharedByDefault:
    def _post(self, c, **extra):
        return c.post(
            "/api/admin/mcp-sources",
            json={
                "name": "tracker_oauth",
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
                "auth_method": "oauth",
                "scope": "per_user",
                **extra,
            },
            headers=_h(self.admin),
        )

    def _create(self, c, **extra) -> str:
        r = self._post(c, **extra)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def _join_everyone(self) -> str:
        from src.repositories import user_group_members_repo, user_groups_repo

        everyone = user_groups_repo().get_by_name("Everyone")["id"]
        user_group_members_repo().add_member("analyst1", everyone, source="system", added_by="system")
        return everyone

    @pytest.mark.pg_only
    def test_a_member_sees_the_new_source_and_gets_its_read_tools(self, pg):
        pytest.importorskip("mcp", reason="mcp SDK not installed")
        c, self.admin, member = pg["client"], pg["admin_token"], _h(pg["analyst_token"])
        everyone = self._join_everyone()
        source_id = self._create(c)

        r = c.get("/api/me/connections", headers=member)
        assert r.status_code == 200, r.text
        assert source_id in {s["id"] for s in r.json()["sources"]}

        for name, mutating in (("search_issues", False), ("create_issue", True)):
            r = c.post(
                "/api/admin/mcp-tools",
                json={
                    "tool_id": f"{source_id}__{name}",
                    "source_id": source_id,
                    "original_name": name,
                    "exposed_name": name,
                    "mode": "passthrough",
                    "mutating": mutating,
                },
                headers=_h(self.admin),
            )
            assert r.status_code == 201, r.text
        assert _grants(source_id) == {"search_issues": {everyone: False}, "create_issue": {everyone: False}}
        r = c.get("/api/mcp/passthrough/tools", headers=member)
        assert r.status_code == 200, r.text
        assert "search_issues" in {t["exposed_name"] for t in r.json()}

    @pytest.mark.pg_only
    def test_groups_chosen_at_registration_replace_everyone(self, pg):
        pytest.importorskip("mcp", reason="mcp SDK not installed")
        from src.repositories import mcp_sources_repo

        c, self.admin = pg["client"], pg["admin_token"]
        self._join_everyone()
        r = self._post(c, member_access_group_ids=["no-such-group"])
        assert r.status_code == 404, r.text
        assert mcp_sources_repo().get_by_name("tracker_oauth") is None

        ops = _group("Ops")
        source_id = self._create(c, member_access_group_ids=[ops])
        assert _source_grant_groups(source_id) == {ops}
        r = c.get("/api/me/connections", headers=_h(pg["analyst_token"]))
        assert source_id not in {s["id"] for s in r.json()["sources"]}


class TestEveryoneReachesEveryPerson:
    @pytest.mark.pg_only
    def test_a_source_shared_with_everyone_reaches_a_person_outside_the_group(self, pg):
        pytest.importorskip("mcp", reason="mcp SDK not installed")
        from app.api.mcp_passthrough import visible_passthrough_sources
        from app.services.per_user_connections import connection_statuses
        from src.repositories import user_group_members_repo, user_groups_repo, users_repo

        c, admin = pg["client"], _h(pg["admin_token"])
        everyone = user_groups_repo().get_by_name("Everyone")["id"]
        assert everyone not in user_group_members_repo().list_groups_for_user("analyst1")
        users_repo().create_service_account("svc1", "svc@test.com", "Svc")
        r = c.post(
            "/api/admin/mcp-sources",
            json={
                "name": "tracker_oauth",
                "transport": "http",
                "url": "https://mcp.example.com/mcp",
                "auth_method": "oauth",
                "scope": "per_user",
            },
            headers=admin,
        )
        assert r.status_code == 201, r.text
        source_id = r.json()["id"]
        for name, mutating in (("search_issues", False), ("create_issue", True)):
            r = c.post(
                "/api/admin/mcp-tools",
                json={
                    "tool_id": f"{source_id}__{name}",
                    "source_id": source_id,
                    "original_name": name,
                    "exposed_name": name,
                    "mode": "passthrough",
                    "mutating": mutating,
                },
                headers=admin,
            )
            assert r.status_code == 201, r.text

        cards = {s["id"]: s for s in connection_statuses({"id": "analyst1"})}
        assert cards[source_id]["can_act"] is True
        r = c.get("/api/mcp/passthrough/tools", headers=_h(pg["analyst_token"]))
        assert r.status_code == 200, r.text
        assert "search_issues" in {t["exposed_name"] for t in r.json()}
        assert source_id not in {s["id"] for s in connection_statuses({"id": "svc1"})}

        r = c.put(_url(source_id), json={"group_ids": ["everyone"], "allow_writes": True}, headers=admin)
        assert r.status_code == 200, r.text
        assert r.json()["access"]["group_ids"] == [everyone]
        allowed = {
            t["name"]: t["allowed"]
            for s in visible_passthrough_sources({"id": "analyst1"})
            if s["id"] == source_id
            for t in s["tools"]
        }
        assert allowed == {"search_issues": True, "create_issue": True}
        assert visible_passthrough_sources({"id": "svc1"}) == []


class TestOAuthConnect:
    @pytest.mark.pg_only
    def test_a_member_signs_in_before_any_tool_exists_and_the_callback_finds_them(self, pg, upstream, monkeypatch):
        from urllib.parse import parse_qs, urlparse

        from connectors.mcp import oauth_client
        from src.repositories import mcp_source_oauth_clients_repo, mcp_user_oauth_tokens_repo

        monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com")
        _seed_source(auth_method="oauth")
        mcp_source_oauth_clients_repo().upsert(
            SOURCE_ID,
            issuer="https://as.example.com",
            client_id="agnes-client",
            client_secret="agnes-secret",
            registration_access_token=None,
            authorization_endpoint="https://as.example.com/authorize",
            token_endpoint="https://as.example.com/token",
            scopes=None,
        )
        sales = _group("Sales", "analyst1")
        c, hdr = pg["client"], _h(pg["analyst_token"])
        c.put(_url(), json={"group_ids": [sales]}, headers=_h(pg["admin_token"]))

        r = c.get(f"/api/mcp/sources/{SOURCE_ID}/oauth/authorize", headers=hdr, follow_redirects=False)
        assert r.status_code == 302, r.text
        assert r.headers["location"].startswith("https://as.example.com/authorize")
        state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]

        class _Tokens:
            access_token = "atok"
            refresh_token = "rtok"
            expires_in = 3600
            scopes = None

        async def _exchange(**_kwargs):
            return _Tokens()

        monkeypatch.setattr(oauth_client, "exchange_code_for_token", _exchange)
        r = c.get(
            "/api/mcp/oauth-client/callback",
            params={"code": "code-1", "state": state},
            headers=hdr,
            follow_redirects=False,
        )
        assert r.status_code == 303, r.text
        assert r.headers["location"] == f"/settings/connections?connected={SOURCE_ID}"
        assert mcp_user_oauth_tokens_repo().get(SOURCE_ID, "analyst1") is not None
        assert upstream["calls"] == ["analyst1"]
        assert _grants() == {"search_issues": {sales: False}, "create_issue": {sales: False}}


_UPSERT_KEYS = (
    "tool_id",
    "source_id",
    "original_name",
    "exposed_name",
    "mode",
    "input_schema",
    "description",
    "mutating",
)
