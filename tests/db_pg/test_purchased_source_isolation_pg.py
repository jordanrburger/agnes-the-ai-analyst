from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

PURCHASED_CODE = "purchased_access_managed"


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from cryptography.fernet import Fernet

    from tests.db_pg._parity_sweep_util import build_seeded_client

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from src.repositories import (
        agents_repo,
        mcp_sources_repo,
        tool_registry_repo,
        user_group_members_repo,
        user_groups_repo,
        users_repo,
    )

    for uid in ("ua", "ub", "ud"):
        users_repo().create(id=uid, email=f"{uid}@test.com", name=uid)
    g1 = user_groups_repo().create(name="g1")["id"]
    g2 = user_groups_repo().create(name="g2")["id"]
    for uid in ("ua", "ub"):
        user_group_members_repo().add_member(uid, g1, source="admin")
    user_group_members_repo().add_member("ud", g2, source="admin")
    agents_repo().create(id="ag_x", owner_user_id="ua", name="X", slug="x")
    agents_repo().create(id="ag_b", owner_user_id="ub", name="B", slug="b")
    agents_repo().create(id="ag_d", owner_user_id="ud", name="D", slug="d")

    access = _access(groups=[g1])
    sid = access["mcp_source_id"]
    mcp_sources_repo().upsert(id=sid, name="purchased-apify", transport="http", url="https://mcp.apify.com/")
    mcp_sources_repo().upsert(id="ordinary", name="ordinary", transport="http", url="https://mcp.example.com/mcp")
    for source_id, name in ((sid, "search"), ("ordinary", "lookup")):
        tool_registry_repo().upsert(
            tool_id=f"t-{source_id}",
            source_id=source_id,
            original_name=name,
            exposed_name=name,
            mode="passthrough",
        )
    return {
        "client": client,
        "admin": {"Authorization": f"Bearer {admin_token}"},
        "g1": g1,
        "g2": g2,
        "access": access,
        "sid": sid,
    }


def _access(agent="ag_x", funder="ua", *, everyone=False, groups=()):
    from src.repositories import wallet_access_repo

    repo = wallet_access_repo()
    cred, _ = repo.open_operation(
        adapter="apify",
        buying_agent_id=agent,
        funding_user_id=funder,
        idempotency_key=uuid.uuid4().hex,
        fingerprint="f",
        amount_atomic=1_000_000,
        share_everyone=everyone,
        group_ids=list(groups),
        renew_access_id=None,
        lease_s=120,
        lifetime=timedelta(days=14),
    )
    assert repo.store_credential(cred["id"], cred["operation_token"], "tok")
    assert repo.activate_credential(cred["id"], cred["operation_token"], datetime.now(UTC) + timedelta(days=10), None)
    return repo.get_access(cred["access_id"])


def _visible(user_id, env):
    from app.api.mcp_policy import visible_mcp_source_ids

    return visible_mcp_source_ids(user_id, [env["sid"], "ordinary"])


def test_purchased_source_never_visible_through_generic_grants(env):
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_groups_repo, wallet_access_repo

    for uid in ("ua", "ub", "ud"):
        assert _visible(uid, env) == frozenset({"ordinary"})

    everyone = user_groups_repo().get_by_name("Everyone")["id"]
    resource_grants_repo().ensure_grant(
        group_id=everyone, resource_type=ResourceType.MCP_SOURCE.value, resource_id=env["sid"], source="test"
    )
    resource_grants_repo().ensure_grant(
        group_id=env["g1"], resource_type=ResourceType.MCP_SOURCE.value, resource_id="ordinary", source="test"
    )
    for uid in ("ua", "ub"):
        assert _visible(uid, env) == frozenset({"ordinary"})
    assert _visible("ud", env) == frozenset()

    wallet_access_repo().apply_sharing(
        env["access"]["id"],
        spec_everyone=False,
        spec_group_ids=[],
        by="ua",
        actor="manager",
        lock=False,
        reach_group_ids=frozenset({env["g1"]}),
    )
    for uid in ("ua", "ub", "ud"):
        assert env["sid"] not in _visible(uid, env)


def test_grandfather_seed_skips_purchased_source(env):
    from app.resource_types import ResourceType
    from src.mcp_source_grants import ensure_default_mcp_source_grant, seed_default_mcp_source_grants
    from src.repositories import resource_grants_repo

    seed_default_mcp_source_grants()
    ensure_default_mcp_source_grant(env["sid"])
    granted = {g["resource_id"] for g in resource_grants_repo().list_all(resource_type=ResourceType.MCP_SOURCE.value)}
    assert "ordinary" in granted
    assert env["sid"] not in granted


_ADMIN_ROUTES = [
    ("put", "/api/admin/mcp-sources/{sid}", {"connect_hint": "x"}),
    ("delete", "/api/admin/mcp-sources/{sid}", None),
    ("put", "/api/admin/mcp-sources/{sid}/secret", {"value": "s3cret"}),
    ("delete", "/api/admin/mcp-sources/{sid}/secret", None),
    ("post", "/api/admin/mcp-sources/{sid}/oauth/register", {}),
    (
        "put",
        "/api/admin/mcp-sources/{sid}/oauth/client",
        {
            "client_id": "c",
            "authorization_endpoint": "https://a.example.com/authorize",
            "token_endpoint": "https://a.example.com/token",
        },
    ),
    ("post", "/api/admin/mcp-sources/{sid}/introspect", None),
    ("post", "/api/admin/mcp-sources/{sid}/classify", None),
    ("post", "/api/admin/mcp-sources/{sid}/test", None),
    ("post", "/api/admin/mcp-sources/{sid}/materialize", {}),
    ("post", "/api/admin/mcp-sources/{sid}/grants", {"group_id": "{g1}"}),
    ("delete", "/api/admin/mcp-sources/{sid}/grants/{g1}", None),
    (
        "post",
        "/api/admin/mcp-tools",
        {"source_id": "{sid}", "original_name": "x", "exposed_name": "x", "mode": "passthrough"},
    ),
]


def _fill(value, env):
    if isinstance(value, str):
        return value.replace("{sid}", env["sid"]).replace("{g1}", env["g1"])
    if isinstance(value, dict):
        return {k: _fill(v, env) for k, v in value.items()}
    return value


def _error_code(response):
    detail = response.json().get("detail")
    return detail.get("error") if isinstance(detail, dict) else detail


@pytest.mark.parametrize(("method", "path", "body"), _ADMIN_ROUTES, ids=[f"{m} {p}" for m, p, _ in _ADMIN_ROUTES])
def test_admin_routes_refuse_purchased_source(env, method, path, body):
    from src.repositories import mcp_sources_repo, shared_secrets_repo

    kwargs = {"headers": env["admin"]}
    if body is not None:
        kwargs["json"] = _fill(body, env)
    response = env["client"].request(method.upper(), _fill(path, env), **kwargs)
    assert response.status_code == 409, response.text
    assert _error_code(response) == PURCHASED_CODE
    assert mcp_sources_repo().get(env["sid"])["connect_hint"] is None
    assert not shared_secrets_repo().has(env["sid"])


_TOOL_ROUTES = [
    ("put", "/api/admin/mcp-tools/t-{sid}", {"description": "x"}),
    ("put", "/api/admin/mcp-tools/t-{sid}/projection-map", {"projection_map": {"id": "a"}}),
    ("delete", "/api/admin/mcp-tools/t-{sid}", None),
    ("post", "/api/admin/mcp-tools/t-{sid}/grants", {"group_id": "{g1}"}),
    ("delete", "/api/admin/mcp-tools/t-{sid}/grants/{g1}", None),
    ("put", "/api/admin/mcp-tools/t-ordinary", {"source_id": "{sid}"}),
]


@pytest.mark.parametrize(("method", "path", "body"), _TOOL_ROUTES, ids=[f"{m} {p}" for m, p, _ in _TOOL_ROUTES])
def test_tool_routes_refuse_purchased_source(env, method, path, body):
    from src.repositories import tool_registry_repo

    kwargs = {"headers": env["admin"]}
    if body is not None:
        kwargs["json"] = _fill(body, env)
    response = env["client"].request(method.upper(), _fill(path, env), **kwargs)
    assert response.status_code == 409, response.text
    assert _error_code(response) == PURCHASED_CODE
    purchased_tool = tool_registry_repo().get(f"t-{env['sid']}")
    assert purchased_tool is not None
    assert purchased_tool.get("description") is None
    assert tool_registry_repo().grants_for_tool(f"t-{env['sid']}") == []
    assert tool_registry_repo().get("t-ordinary")["source_id"] == "ordinary"


def test_tool_routes_still_work_on_ordinary_source(env):
    response = env["client"].put("/api/admin/mcp-tools/t-ordinary", json={"description": "x"}, headers=env["admin"])
    assert response.status_code == 200, response.text


def test_admin_routes_refuse_non_admin_before_classification(env):
    from app.auth.jwt import create_access_token

    token = create_access_token("ub", "ub@test.com")
    response = env["client"].put(
        f"/api/admin/mcp-sources/{env['sid']}/secret",
        json={"value": "x"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403


def test_generic_grant_api_refuses_purchased_source(env):
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo

    response = env["client"].post(
        "/api/admin/grants",
        json={"group_id": env["g1"], "resource_type": "mcp_source", "resource_id": env["sid"]},
        headers=env["admin"],
    )
    assert response.status_code == 409, response.text
    assert _error_code(response) == PURCHASED_CODE
    granted = {g["resource_id"] for g in resource_grants_repo().list_all(resource_type=ResourceType.MCP_SOURCE.value)}
    assert env["sid"] not in granted
    ordinary = env["client"].post(
        "/api/admin/grants",
        json={"group_id": env["g1"], "resource_type": "mcp_source", "resource_id": "ordinary"},
        headers=env["admin"],
    )
    assert ordinary.status_code == 201, ordinary.text


def test_admin_listing_shows_purchased_source_read_only(env):
    rows = env["client"].get("/api/admin/mcp-sources", headers=env["admin"]).json()
    by_id = {r["id"]: r for r in rows}
    assert by_id[env["sid"]]["purchased_access_id"] == env["access"]["id"]
    assert by_id[env["sid"]]["editable"] is False
    assert by_id["ordinary"]["purchased_access_id"] is None
    assert by_id["ordinary"]["editable"] is True
    detail = env["client"].get(f"/api/admin/mcp-sources/{env['sid']}", headers=env["admin"]).json()
    assert detail["purchased_access_id"] == env["access"]["id"]
    assert detail["editable"] is False
    page = env["client"].get(f"/admin/mcp-sources/{env['sid']}/edit", headers=env["admin"])
    assert page.status_code == 409


def test_classification_failure_is_a_typed_response(env, monkeypatch):
    from src.repositories.wallet_access_pg import WalletAccessPgRepository

    def _boom(self):
        raise RuntimeError("db down")

    monkeypatch.setattr(WalletAccessPgRepository, "purchased_source_ids", _boom)
    monkeypatch.setattr(WalletAccessPgRepository, "purchased_access_by_source", _boom)
    monkeypatch.setattr(WalletAccessPgRepository, "is_source_purchased", lambda self, source_id: _boom(self))
    listing = env["client"].get("/api/admin/mcp-sources", headers=env["admin"])
    assert listing.status_code == 503
    assert listing.json()["error"] == "source_classification_unavailable"
    write = env["client"].put("/api/admin/mcp-sources/ordinary/secret", json={"value": "x"}, headers=env["admin"])
    assert write.status_code == 503
    assert write.json()["error"] == "source_classification_unavailable"


def _blocks_ids(env):
    from app.resource_types import _mcp_source_blocks

    return {item["resource_id"] for block in _mcp_source_blocks() for item in block["items"]}


def _passthrough_sources_ids(env):
    from app.api.mcp_passthrough import visible_passthrough_sources

    return {s["id"] for s in visible_passthrough_sources({"id": "admin1"})}


def _admin_tools_ids(env):
    from app.api.mcp_passthrough import _visible_passthrough_tools

    return {t["source_id"] for t in _visible_passthrough_tools({"id": "admin1"})}


def _source_detail_ids(env):
    from app.api.mcp_passthrough import source_detail_payload

    return {sid for sid in (env["sid"], "ordinary") if source_detail_payload(sid, {"id": "admin1"}) is not None}


def _per_user_connection_ids(env):
    from src.repositories import mcp_sources_repo

    for source_id, name, url in ((env["sid"], "purchased-apify", "https://mcp.apify.com/"),):
        mcp_sources_repo().upsert(id=source_id, name=name, transport="http", url=url, scope="per_user")
    mcp_sources_repo().upsert(
        id="ordinary", name="ordinary", transport="http", url="https://mcp.example.com/mcp", scope="per_user"
    )
    from app.services.per_user_connections import connection_statuses

    return {s["id"] for s in connection_statuses({"id": "admin1"}, is_admin=True)}


def _passthrough_index_ids(env):
    from app.chat.tool_approvals import _passthrough_index

    return {t["source_id"] for t in _passthrough_index()}


def _agent_approvals_available_ids(env):
    from app.api.agent_tool_approvals import _available
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id("ag_x")
    return {
        item["key"].split(":", 1)[1].removeprefix("t-")
        for item in _available(agent, False)
        if item["kind"] == "passthrough"
    }


def _agent_approvals_accepts_ids(env):
    from app.api.agent_tool_approvals import _validate_new_key
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id("ag_x")
    accepted = set()
    for source_id in (env["sid"], "ordinary"):
        if _validate_new_key(f"source:{source_id}", agent, None, False) is None and (
            _validate_new_key(f"tool:t-{source_id}", agent, None, False) is None
        ):
            accepted.add(source_id)
    return accepted


_CONSUMERS = {
    "resource_type_blocks": _blocks_ids,
    "visible_passthrough_sources": _passthrough_sources_ids,
    "visible_passthrough_tools_admin": _admin_tools_ids,
    "source_detail_payload": _source_detail_ids,
    "per_user_connections": _per_user_connection_ids,
    "chat_tool_approvals_index": _passthrough_index_ids,
    "agent_tool_approvals_available": _agent_approvals_available_ids,
    "agent_tool_approvals_validate": _agent_approvals_accepts_ids,
}


@pytest.mark.parametrize("consumer", sorted(_CONSUMERS))
def test_consumers_hide_purchased_source(env, consumer):
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, tool_registry_repo

    resource_grants_repo().ensure_grant(
        group_id=env["g1"], resource_type=ResourceType.MCP_SOURCE.value, resource_id="ordinary", source="test"
    )
    for source_id in (env["sid"], "ordinary"):
        tool_registry_repo().add_grant(f"t-{source_id}", env["g1"])
    seen = _CONSUMERS[consumer](env)
    assert "ordinary" in seen
    assert env["sid"] not in seen


def _offender(writer, sid):
    from src.agent_scope_intersection import first_inaccessible_data_item

    return first_inaccessible_data_item(writer, [("connection", sid)])


def test_selected_agent_scope_accepts_usable_purchased_source(env):
    assert _offender("ua", env["sid"]) is None
    assert _offender("ub", env["sid"]) is None
    response = env["client"].put(
        "/api/v1/agents/ag_b",
        json={"connections_mode": "selected", "connections": [env["sid"]]},
        headers={"Authorization": f"Bearer {_token('ub')}"},
    )
    assert response.status_code == 200, response.text
    from src.repositories import agents_repo

    scope = {(r["item_type"], r["item_id"]) for r in agents_repo().get_scope("ag_b")}
    assert ("connection", env["sid"]) in scope


def _token(user_id):
    from app.auth.jwt import create_access_token

    return create_access_token(user_id, f"{user_id}@test.com")


def test_scope_write_refuses_unusable_purchased_source(env):
    from src.wallet.access_policy import finance_revoke

    assert _offender("ud", env["sid"]) == ("connection", env["sid"])
    assert _offender("admin1", env["sid"]) == ("connection", env["sid"])
    assert finance_revoke(env["access"]["id"], "admin1", "test")
    assert _offender("ua", env["sid"]) == ("connection", env["sid"])
    assert _offender("ub", env["sid"]) == ("connection", env["sid"])


REFUSED_ACTION = "wallet.access.generic_mutation_refused"


def _stray_grant(env):
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo

    return resource_grants_repo().create(
        group_id=env["g1"], resource_type=ResourceType.MCP_SOURCE.value, resource_id=env["sid"], source="test"
    )


def test_generic_grant_update_and_delete_refuse_purchased_source(env):
    from src.repositories import resource_grants_repo

    grant_id = _stray_grant(env)
    update = env["client"].put(f"/api/admin/grants/{grant_id}", json={"requirement": "required"}, headers=env["admin"])
    assert update.status_code == 409, update.text
    assert _error_code(update) == PURCHASED_CODE
    delete = env["client"].delete(f"/api/admin/grants/{grant_id}", headers=env["admin"])
    assert delete.status_code == 409, delete.text
    assert _error_code(delete) == PURCHASED_CODE
    assert resource_grants_repo().get(grant_id)["requirement"] != "required"


def test_admin_transport_listing_hides_purchased_tools(env):
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import _allowed_passthrough_names, register_passthrough_tools

    assert _allowed_passthrough_names("admin1") == {"lookup"}
    assert register_passthrough_tools(MCPServer("t")) == ["lookup"]


def test_call_gate_refuses_purchased_tool_for_admin(env):
    from app.api.mcp_policy import SourceNotGranted, enforce_passthrough_access
    from src.repositories import tool_registry_repo

    with pytest.raises(SourceNotGranted):
        enforce_passthrough_access(tool_registry_repo().get(f"t-{env['sid']}"), {"id": "admin1"})
    enforce_passthrough_access(tool_registry_repo().get("t-ordinary"), {"id": "admin1"})


def test_agent_credential_refuses_purchased_source(env):
    response = env["client"].put(
        f"/api/v1/agents/ag_x/credentials/mcp_source/{env['sid']}",
        json={"value": "s3cret"},
        headers={"Authorization": f"Bearer {_token('ua')}"},
    )
    assert response.status_code == 409, response.text
    assert _error_code(response) == PURCHASED_CODE


def test_data_package_refuses_purchased_tool(env):
    from src.repositories import data_packages_repo

    pkg = data_packages_repo().create(name="p", slug="p", description=None, icon=None, color=None, created_by="admin1")
    response = env["client"].post(
        f"/api/admin/data-packages/{pkg}/tools", json={"tool_id": f"t-{env['sid']}"}, headers=env["admin"]
    )
    assert response.status_code == 409, response.text
    assert _error_code(response) == PURCHASED_CODE
    ordinary = env["client"].post(
        f"/api/admin/data-packages/{pkg}/tools", json={"tool_id": "t-ordinary"}, headers=env["admin"]
    )
    assert ordinary.status_code == 200, ordinary.text


def test_refusals_are_audited(env):
    from src.repositories import audit_repo

    response = env["client"].put(
        f"/api/admin/mcp-sources/{env['sid']}/secret", json={"value": "s3cret-value"}, headers=env["admin"]
    )
    assert response.status_code == 409
    rows, _cursor = audit_repo().query(action=REFUSED_ACTION)
    assert len(rows) == 1
    assert rows[0]["user_id"] == "admin1"
    assert rows[0]["resource"] == f"mcp_source:{env['sid']}"
    assert "s3cret-value" not in str(rows[0])


def test_startup_blip_keeps_ordinary_tools_registered(env, monkeypatch):
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import register_passthrough_tools
    from app.api.mcp_policy import SourceNotGranted, enforce_passthrough_access
    from src.repositories import tool_registry_repo
    from src.repositories.wallet_access_pg import WalletAccessPgRepository
    from src.wallet.access_classify import SourceClassificationUnavailable

    def _boom(self, *args):
        raise RuntimeError("db blip")

    original_ids = WalletAccessPgRepository.purchased_source_ids
    original_is = WalletAccessPgRepository.is_source_purchased
    monkeypatch.setattr(WalletAccessPgRepository, "purchased_source_ids", _boom)
    monkeypatch.setattr(WalletAccessPgRepository, "is_source_purchased", _boom)
    assert "lookup" in register_passthrough_tools(MCPServer("t"))
    purchased_tool = tool_registry_repo().get(f"t-{env['sid']}")
    with pytest.raises(SourceClassificationUnavailable):
        enforce_passthrough_access(purchased_tool, {"id": "admin1"})

    monkeypatch.setattr(WalletAccessPgRepository, "purchased_source_ids", original_ids)
    monkeypatch.setattr(WalletAccessPgRepository, "is_source_purchased", original_is)
    with pytest.raises(SourceNotGranted):
        enforce_passthrough_access(purchased_tool, {"id": "admin1"})
    enforce_passthrough_access(tool_registry_repo().get("t-ordinary"), {"id": "admin1"})
