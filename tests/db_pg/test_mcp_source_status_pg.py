from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src import mcp_source_health
from tests._mcp_status_stub import refused_url, stub_server

REPO_ROOT = Path(__file__).resolve().parents[2]
_PREV = "0222_agent_scope_plugin_ids"
_THIS = "0223_mcp_source_status"
T0 = datetime(2026, 10, 8, 9, 0, tzinfo=UTC)
FAILED = {"phase": "connect", "error_class": "ConnectError", "http_status": None, "message": "refused"}


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def vault(monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())


@pytest.fixture
def pg(seeded_app_both, vault):
    return seeded_app_both


def _source(source_id: str = "src_a", url: str = "https://mcp.example.com/mcp", **extra) -> dict:
    from src.repositories import mcp_sources_repo

    mcp_sources_repo().upsert(
        id=source_id,
        name=extra.pop("name", source_id),
        transport="http",
        url=url,
        auth_method=extra.pop("auth_method", "none"),
        **extra,
    )
    return mcp_sources_repo().get(source_id)


def _repo():
    from src.repositories import mcp_source_status_repo

    return mcp_source_status_repo()


def _row(source_id: str = "src_a") -> dict:
    return _repo().get_many([source_id]).get(source_id) or {}


def _fp(source_id: str = "src_a") -> str:
    from src.repositories import mcp_sources_repo

    return mcp_source_health.fingerprint(mcp_sources_repo().get(source_id))


def _cfg(db_url: str):
    from alembic.config import Config

    cfg = Config(str(REPO_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(REPO_ROOT / "migrations"))
    cfg.attributes["sqlalchemy.url"] = db_url
    return cfg


def test_the_migration_round_trips(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _THIS)
    columns = {c["name"] for c in sa.inspect(pg_engine).get_columns("mcp_source_status")}
    assert {"source_id", "created_by_kind", "funded_by_user_id", "config_fingerprint", "last_error_message"} <= columns
    command.downgrade(cfg, _PREV)
    assert "mcp_source_status" not in sa.inspect(pg_engine).get_table_names()
    command.upgrade(cfg, _THIS)


def test_the_backfill_takes_the_earliest_create_and_the_purchase(pg_engine):
    from alembic import command

    cfg = _cfg(str(pg_engine.url))
    command.upgrade(cfg, _PREV)
    with pg_engine.begin() as conn:
        for sid in ("src_audited", "src_bought", "src_unknown"):
            conn.execute(
                sa.text(
                    "INSERT INTO mcp_sources (id, name, transport, url) VALUES (:i, :i, 'http', 'https://x.example')"
                ),
                {"i": sid},
            )
        rows = [
            ("a1", T0 + timedelta(hours=2), "late_admin", "mcp_source.create", "mcp_source:src_audited"),
            ("a2", T0, "first_admin", "mcp_source.create", "mcp_source:src_audited"),
            ("a3", T0 - timedelta(hours=1), "editor", "mcp_source.update", "mcp_source:src_audited"),
            ("a4", T0 - timedelta(hours=1), "someone", "mcp_source.update", "mcp_source:src_unknown"),
        ]
        for rid, ts, uid, action, resource in rows:
            conn.execute(
                sa.text("INSERT INTO audit_log (id, timestamp, user_id, action, resource) VALUES (:i, :t, :u, :a, :r)"),
                {"i": rid, "t": ts, "u": uid, "a": action, "r": resource},
            )
        conn.execute(
            sa.text(
                "INSERT INTO purchased_access (id, adapter, buying_agent_id, funding_user_id, mcp_source_id) "
                "VALUES ('acc1', 'apify', 'agent-9', 'funder-7', 'src_bought')"
            )
        )
    command.upgrade(cfg, _THIS)
    with pg_engine.connect() as conn:
        got = {
            r[0]: tuple(r[1:])
            for r in conn.execute(
                sa.text("SELECT source_id, created_by_kind, created_by_id, funded_by_user_id FROM mcp_source_status")
            )
        }
    assert got["src_audited"] == ("user", "first_admin", None)
    assert got["src_bought"] == ("agent", "agent-9", "funder-7")
    assert "src_unknown" not in got


@pytest.mark.pg_only
def test_record_creator_writes_once(pg):
    _source()
    _repo().record_creator("src_a", "user", "admin1")
    _repo().record_creator("src_a", "user", "analyst1")
    assert (_row()["created_by_kind"], _row()["created_by_id"]) == ("user", "admin1")
    assert _row()["created_by_display"] == "admin@test.com"


@pytest.mark.pg_only
def test_an_observation_first_then_the_creator_fills_it(pg):
    _source()
    _repo().record_observation("src_a", _fp(), T0, "reachable")
    _repo().record_creator("src_a", "user", "admin1")
    assert _row()["created_by_id"] == "admin1"
    assert _row()["last_outcome"] == "reachable"


@pytest.mark.pg_only
def test_an_older_observation_written_late_does_not_win(pg):
    _source()
    _repo().record_observation("src_a", _fp(), T0 + timedelta(minutes=5), "reachable")
    _repo().record_observation("src_a", _fp(), T0, "unreachable", FAILED)
    row = _row()
    assert row["last_outcome"] == "reachable"
    assert row["last_checked_at"] == T0 + timedelta(minutes=5)
    assert row["last_error_at"] == T0


@pytest.mark.pg_only
def test_a_success_after_a_failure_keeps_the_error(pg):
    _source()
    _repo().record_observation("src_a", _fp(), T0, "unreachable", FAILED)
    _repo().record_observation("src_a", _fp(), T0 + timedelta(minutes=1), "reachable")
    row = _row()
    assert row["last_outcome"] == "reachable"
    assert row["last_ok_at"] == T0 + timedelta(minutes=1)
    assert (row["last_error_class"], row["last_error_message"]) == ("ConnectError", "refused")


@pytest.mark.pg_only
def test_a_failure_after_a_success_updates_the_error_and_keeps_the_ok_time(pg):
    _source()
    _repo().record_observation("src_a", _fp(), T0, "reachable")
    _repo().record_observation(
        "src_a", _fp(), T0 + timedelta(minutes=1), "timeout", {**FAILED, "error_class": "ReadTimeout"}
    )
    row = _row()
    assert row["last_ok_at"] == T0
    assert (row["last_outcome"], row["last_error_class"]) == ("timeout", "ReadTimeout")


@pytest.mark.pg_only
def test_reset_clears_observations_and_keeps_the_creator(pg):
    _source()
    _repo().record_creator("src_a", "user", "admin1")
    _repo().record_observation("src_a", _fp(), T0, "unreachable", FAILED)
    _repo().reset_observations("src_a", "new-fp", T0 + timedelta(minutes=1))
    row = _row()
    assert row["created_by_id"] == "admin1"
    assert row["last_checked_at"] is None and row["last_error_at"] is None
    assert row["config_fingerprint"] == "new-fp"


@pytest.mark.pg_only
def test_a_call_started_before_the_reset_is_dropped(pg):
    _source()
    reset_at = T0 + timedelta(minutes=1)
    _repo().record_observation("src_a", "fp", T0, "reachable", started_at=T0)
    _repo().reset_observations("src_a", "fp", reset_at)
    _repo().record_observation(
        "src_a", "fp", T0 + timedelta(minutes=2), "auth_rejected", FAILED, started_at=T0 + timedelta(seconds=30)
    )
    assert _row()["last_outcome"] is None
    _repo().record_observation("src_a", "fp", T0 + timedelta(minutes=3), "reachable", started_at=reset_at)
    assert _row()["last_outcome"] == "reachable"


@pytest.mark.pg_only
def test_a_fingerprint_format_change_never_freezes_existing_checks(pg):
    _source()
    _repo().record_observation("src_a", "fingerprint-from-the-previous-release", T0, "reachable", started_at=T0)
    later = T0 + timedelta(minutes=5)
    _repo().record_observation("src_a", _fp(), later, "unreachable", FAILED, started_at=later)
    row = _row()
    assert row["last_outcome"] == "unreachable"
    assert row["last_checked_at"] == later


@pytest.mark.pg_only
def test_reset_for_after_a_token_rotation_rejects_the_in_flight_old_token_call(pg):
    from datetime import datetime, timezone

    _source(auth_method="bearer")
    started = datetime.now(timezone.utc)
    mcp_source_health.reset_for("src_a")
    mcp_source_health.record_observation(
        "src_a",
        _fp(),
        "auth_rejected",
        mcp_source_health.Diag("auth_rejected", "handshake", "MCPError", 401),
        started_at=started,
    )
    mcp_source_health.wait_for_pending(5.0)
    assert _row()["last_outcome"] is None


@pytest.mark.pg_only
def test_deleting_the_source_cascades_and_a_late_observation_is_swallowed(pg, caplog):
    from src.repositories import mcp_sources_repo

    _source()
    _repo().record_creator("src_a", "user", "admin1")
    mcp_sources_repo().delete("src_a")
    assert _row() == {}
    mcp_source_health.record_observation("src_a", "fp", "reachable")
    mcp_source_health.wait_for_pending(5.0)
    assert _row() == {}
    assert any("could not record the last check" in r.getMessage() for r in caplog.records)


@pytest.mark.pg_only
def test_a_real_call_through_the_client_is_recorded(pg):
    from connectors.mcp.client import call_tool_async

    with stub_server() as base:
        source = _source(url=f"{base}/ok")
        asyncio.run(call_tool_async(source, "probe", {}))
    mcp_source_health.wait_for_pending(5.0)
    assert _row()["last_outcome"] == "reachable"


@pytest.mark.pg_only
def test_creating_a_source_records_the_admin(pg):
    r = pg["client"].post(
        "/api/admin/mcp-sources",
        headers=_h(pg["admin_token"]),
        json={"name": "created_src", "transport": "http", "url": "https://mcp.example.com/mcp"},
    )
    assert r.status_code == 201, r.text
    detail = pg["client"].get(f"/api/admin/mcp-sources/{r.json()['id']}", headers=_h(pg["admin_token"])).json()
    assert detail["created_by"]["kind"] == "user"
    assert detail["created_by"]["id"] == "admin1"
    assert detail["created_by"]["display"] == "admin@test.com"


@pytest.fixture
def keboola_connection(pg, monkeypatch):
    from unittest.mock import patch

    from connectors.mcp.client import ToolInfo

    async def _fake_list_tools(source, *, caller_user_id=None):
        return [ToolInfo(name="list_buckets", description="d", input_schema={"type": "object"}, read_only=True)]

    monkeypatch.setattr("connectors.mcp.client.list_tools_async", _fake_list_tools)
    client, token = pg["client"], pg["admin_token"]
    with (
        patch("app.api.admin_source_connections.KeboolaStorageClient.verify_token") as verify,
        patch("app.api.admin._validate_url_not_private", return_value=None),
    ):
        verify.return_value = {"isMasterToken": False, "owner": {"id": 4242, "name": "Test Project"}}
        created = client.post(
            "/api/admin/source-connections",
            json={
                "name": "kbc_status",
                "source_type": "keboola",
                "config": {"stack_url": "https://connection.example.com"},
            },
            headers=_h(token),
        )
        assert created.status_code == 201, created.text
        conn_id = created.json()["id"]
        stored = client.put(
            f"/api/admin/source-connections/{conn_id}/secret", json={"value": "kbc-token"}, headers=_h(token)
        )
        assert stored.status_code == 204, stored.text
    return conn_id


@pytest.mark.pg_only
def test_enabling_chat_tools_records_the_enabling_admin_once(pg, keboola_connection):
    from src.keboola_chat_tools import derived_source_id

    client, token = pg["client"], pg["admin_token"]
    url = f"/api/admin/source-connections/{keboola_connection}/chat-tools"
    assert client.post(url, headers=_h(token)).status_code == 201
    source_id = derived_source_id(keboola_connection)
    assert (_row(source_id)["created_by_kind"], _row(source_id)["created_by_id"]) == ("user", "admin1")
    _repo().record_observation(source_id, _fp(source_id), T0, "unreachable", FAILED)
    assert client.post(url, headers=_h(token)).status_code == 201
    row = _row(source_id)
    assert (row["created_by_kind"], row["created_by_id"]) == ("user", "admin1")
    assert row["last_outcome"] is None


@pytest.mark.pg_only
def test_storing_a_new_connection_token_resets_the_chat_tools_source(pg, keboola_connection):
    from unittest.mock import patch

    from src.keboola_chat_tools import derived_source_id

    client, token = pg["client"], pg["admin_token"]
    assert (
        client.post(f"/api/admin/source-connections/{keboola_connection}/chat-tools", headers=_h(token)).status_code
        == 201
    )
    source_id = derived_source_id(keboola_connection)
    _repo().record_observation(source_id, _fp(source_id), T0, "auth_rejected", {**FAILED, "http_status": 401})
    with (
        patch("app.api.admin_source_connections.KeboolaStorageClient.verify_token") as verify,
        patch("app.api.admin._validate_url_not_private", return_value=None),
    ):
        verify.return_value = {"isMasterToken": False, "owner": {"id": 4242, "name": "Test Project"}}
        stored = client.put(
            f"/api/admin/source-connections/{keboola_connection}/secret", json={"value": "rotated"}, headers=_h(token)
        )
    assert stored.status_code == 204, stored.text
    assert _row(source_id)["last_outcome"] is None
    assert _row(source_id)["created_by_id"] == "admin1"


@pytest.mark.pg_only
def test_resyncing_the_chat_tools_source_after_a_stack_change_resets_it(pg, keboola_connection):
    from app.api.admin_source_connections import _resync_derived_chat_tools
    from src.keboola_chat_tools import derived_source_id
    from src.repositories import source_connections_repo

    client, token = pg["client"], pg["admin_token"]
    assert (
        client.post(f"/api/admin/source-connections/{keboola_connection}/chat-tools", headers=_h(token)).status_code
        == 201
    )
    source_id = derived_source_id(keboola_connection)
    _repo().record_observation(source_id, _fp(source_id), T0, "unreachable", FAILED)
    row = source_connections_repo().get(keboola_connection)
    source_connections_repo().update(
        keboola_connection,
        config={**(row.get("config") or {}), "stack_url": "https://connection.eu-central-1.example.com"},
    )
    _resync_derived_chat_tools(keboola_connection)
    assert _row(source_id)["last_outcome"] is None
    assert _row(source_id)["created_by_id"] == "admin1"


@pytest.mark.pg_only
def test_purchase_provisioning_records_the_buying_agent_and_funder(pg, monkeypatch):
    from src.wallet import access_provision

    access = {
        "id": "acc1",
        "adapter": "apify",
        "mcp_source_id": "src_bought",
        "buying_agent_id": "agent-9",
        "manager_user_id": "manager1",
    }

    class _AccessRepo:
        def get_access(self, access_id):
            return access

        def active_credential(self, access_id):
            return {"payer_user_id": "analyst1"}

        def access_lock(self, access_id):
            from contextlib import nullcontext

            return nullcontext(None)

        def active_projection_target(self, access_id, conn=None):
            return None

        def projection_state(self, access_id, conn=None):
            return True

        def set_projection_enabled(self, access_id, enabled, conn=None):
            return None

    monkeypatch.setattr(access_provision, "wallet_access_repo", lambda: _AccessRepo())
    access_provision.sync_projection("acc1")
    row = _row("src_bought")
    assert (row["created_by_kind"], row["created_by_id"], row["funded_by_user_id"]) == ("agent", "agent-9", "analyst1")
    payload = mcp_source_health.created_by_payload(row)
    assert payload["funded_by"] == {"id": "analyst1", "display": "analyst@test.com"}


@pytest.mark.pg_only
def test_sync_projection_resets_observations(pg, monkeypatch):
    _source("src_bought")
    _repo().record_observation("src_bought", None, T0, "unreachable", FAILED)
    test_purchase_provisioning_records_the_buying_agent_and_funder(pg, monkeypatch)
    assert _row("src_bought")["last_outcome"] is None


def _observed(source_id: str = "src_a") -> None:
    _repo().record_observation(source_id, _fp(source_id), T0, "unreachable", FAILED)


@pytest.mark.pg_only
def test_changing_the_url_resets_observations(pg):
    _source()
    _observed()
    r = pg["client"].put(
        "/api/admin/mcp-sources/src_a", headers=_h(pg["admin_token"]), json={"url": "https://other.example.com/mcp"}
    )
    assert r.status_code == 200, r.text
    assert _row()["last_outcome"] is None
    assert _row()["config_fingerprint"] == _fp()


@pytest.mark.pg_only
def test_changing_only_the_name_or_hint_keeps_observations(pg):
    _source()
    _observed()
    r = pg["client"].put(
        "/api/admin/mcp-sources/src_a",
        headers=_h(pg["admin_token"]),
        json={"name": "renamed_src", "connect_hint": "ask the data team"},
    )
    assert r.status_code == 200, r.text
    assert _row()["last_outcome"] == "unreachable"


@pytest.mark.pg_only
def test_setting_or_clearing_the_secret_resets_observations(pg):
    _source(auth_method="bearer")
    _observed()
    r = pg["client"].put("/api/admin/mcp-sources/src_a/secret", headers=_h(pg["admin_token"]), json={"value": "v"})
    assert r.status_code == 204, r.text
    assert _row()["last_outcome"] is None
    _observed()
    r = pg["client"].delete("/api/admin/mcp-sources/src_a/secret", headers=_h(pg["admin_token"]))
    assert r.status_code == 204, r.text
    assert _row()["last_outcome"] is None


@pytest.mark.pg_only
def test_registering_an_oauth_client_resets_observations(pg, monkeypatch):
    from app.api import admin_mcp

    _source(auth_method="oauth", scope="per_user")
    _observed()
    monkeypatch.setattr(admin_mcp, "_oauth_redirect_uri", lambda: "https://agnes.example.com/cb")
    monkeypatch.setattr("src.net.ssrf_safe_client.resolve_safe", lambda url, https_only=True: (True, "", "203.0.113.5"))
    r = pg["client"].put(
        "/api/admin/mcp-sources/src_a/oauth/client",
        headers=_h(pg["admin_token"]),
        json={
            "client_id": "cid",
            "authorization_endpoint": "https://idp.example.com/authorize",
            "token_endpoint": "https://idp.example.com/token",
            "issuer": "https://idp.example.com",
        },
    )
    assert r.status_code == 200, r.text
    assert _row()["last_outcome"] is None


@pytest.mark.pg_only
def test_list_and_detail_carry_last_check_and_creator(pg):
    from app.api.admin_mcp import MCPSourceSummary

    _source()
    _repo().record_creator("src_a", "user", "admin1")
    _repo().record_observation("src_a", _fp(), T0, "unreachable", FAILED)
    listed = pg["client"].get("/api/admin/mcp-sources", headers=_h(pg["admin_token"])).json()
    [item] = [s for s in listed if s["id"] == "src_a"]
    assert item["last_check"]["available"] is True
    assert item["last_check"]["outcome"] == "unreachable"
    assert item["last_check"]["error"]["class"] == "ConnectError"
    assert item["created_by"]["display"] == "admin@test.com"
    MCPSourceSummary.model_validate(item)
    detail = pg["client"].get("/api/admin/mcp-sources/src_a", headers=_h(pg["admin_token"])).json()
    assert detail["last_check"]["error"]["message"] == "refused"


def test_on_duckdb_the_fields_say_unavailable_and_nothing_501s(seeded_app_both):
    if seeded_app_both["backend"] != "duckdb":
        pytest.skip("checks the frozen DuckDB backend")
    client, token = seeded_app_both["client"], seeded_app_both["admin_token"]
    _source(url=refused_url())
    listed = client.get("/api/admin/mcp-sources", headers=_h(token))
    assert listed.status_code == 200
    [item] = [s for s in listed.json() if s["id"] == "src_a"]
    assert item["last_check"]["available"] is False
    assert item["created_by"] is None
    detail = client.get("/api/admin/mcp-sources/src_a", headers=_h(token))
    assert detail.status_code == 200 and detail.json()["last_check"]["available"] is False
    tested = client.post("/api/admin/mcp-sources/src_a/test", headers=_h(token))
    assert tested.status_code == 200
    assert tested.json()["checked"] is True
    assert tested.json()["last_check"]["available"] is False


@pytest.mark.pg_only
def test_a_test_blocked_by_url_policy_records_nothing(pg, monkeypatch):
    monkeypatch.setenv("AGNES_MCP_SOURCE_URL_STRICT", "true")
    _source(url="http://169.254.169.254/mcp")
    r = pg["client"].post("/api/admin/mcp-sources/src_a/test", headers=_h(pg["admin_token"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["checked"], body["blocked_reason"]) == (False, "url_policy")
    assert _row().get("last_checked_at") is None


@pytest.mark.pg_only
def test_a_test_of_a_disabled_source_is_blocked(pg):
    _source(enabled=False)
    body = pg["client"].post("/api/admin/mcp-sources/src_a/test", headers=_h(pg["admin_token"])).json()
    assert (body["checked"], body["blocked_reason"]) == (False, "disabled")


@pytest.mark.pg_only
def test_a_test_reaching_an_unreachable_host_returns_the_fresh_last_check(pg, monkeypatch):
    monkeypatch.setattr("app.api.admin_mcp._source_url_verdict", _no_verdict)
    _source(url=refused_url())
    body = pg["client"].post("/api/admin/mcp-sources/src_a/test", headers=_h(pg["admin_token"])).json()
    assert body["checked"] is True and body["ok"] is False
    assert body["last_check"]["outcome"] == "unreachable"
    assert body["last_check"]["error"]["phase"] == "connect"


async def _no_verdict(row):
    return None


def _passthrough_tool(source_id: str = "src_a") -> None:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    tool_registry_repo().upsert(
        tool_id=f"{source_id}.probe",
        source_id=source_id,
        original_name="probe",
        exposed_name=f"{source_id}_probe",
        mode=PASSTHROUGH,
        description="status test",
    )


@pytest.mark.pg_only
def test_the_rest_passthrough_names_the_broken_connection(pg):
    _source(name="crm_tools", url=refused_url())
    _repo().record_observation("src_a", _fp(), T0, "reachable")
    _passthrough_tool()
    r = pg["client"].post(
        "/api/mcp/passthrough/tools/src_a.probe/call", headers=_h(pg["admin_token"]), json={"arguments": {}}
    )
    assert r.status_code == 502, r.text
    detail = r.json()["detail"]
    assert detail.startswith('Connection to MCP source "crm_tools" failed: could not connect')
    assert "not with the service its tools work with" in detail
    assert f"Last successful call: {T0.isoformat()}." in detail


@pytest.mark.pg_only
def test_the_mcp_tool_gives_the_same_wording(pg):
    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_passthrough
    from mcp.server.mcpserver.exceptions import ToolError

    _source(name="crm_tools", url=refused_url())
    _passthrough_tool()
    mcp = MCPServer("Test", instructions="t")
    install_passthrough(mcp, caller_id_fn=lambda: "admin1")
    with pytest.raises(ToolError) as excinfo:
        asyncio.run(mcp.call_tool("src_a_probe", {}))
    text = str(excinfo.value)
    assert text.startswith('Connection to MCP source "crm_tools" failed: could not connect')
    assert "Last successful call: never." in text
