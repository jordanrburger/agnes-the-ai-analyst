from __future__ import annotations

import asyncio
import json

import pytest
import yaml

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.metric_governance_helpers import enable_metric_governance

pytestmark = pytest.mark.pg_only

SCHEMA = {
    "type": "object",
    "properties": {
        "view": {"type": "string", "enum": ["series"]},
        "date_from": {"type": "string", "pattern": "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"},
    },
    "required": ["view"],
    "additionalProperties": False,
}
PARAMS = [{"name": "n", "type": "int"}, {"name": "date_from", "type": "date"}]
JOIN_SQL = "SELECT s.amount, c.new_accounts FROM subs s JOIN crm_mrr c ON c.month = s.month WHERE s.amount > $n"
INPUT_ONLY_SQL = "SELECT new_accounts FROM crm_mrr WHERE new_accounts > $n"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _input(**overrides) -> dict:
    spec = {
        "name": "crm_mrr",
        "source": "crm",
        "tool": "get_mrr",
        "arguments": {"view": "series", "date_from": "$date_from"},
        "rows_path": "series.total",
        "columns": [
            {"name": "month", "path": "month", "type": "VARCHAR"},
            {"name": "new_accounts", "path": "movements.net_new.accounts", "type": "BIGINT"},
        ],
    }
    spec.update(overrides)
    return spec


def _set_instance(monkeypatch, *path_and_value) -> None:
    from app import instance_config
    from app.secrets import _state_dir

    *path, value = path_and_value
    monkeypatch.setattr(instance_config, "_instance_config", None)
    monkeypatch.setattr(instance_config, "_overlay_cache_fingerprint", None)
    overlay_path = _state_dir() / "instance.yaml"
    overlay = (yaml.safe_load(overlay_path.read_text()) if overlay_path.exists() else None) or {}
    node = overlay
    for key in path[:-1]:
        node = node.setdefault(key, {})
    node[path[-1]] = value
    overlay_path.write_text(yaml.safe_dump(overlay))


def _seed_sources() -> None:
    from src.repositories import (
        mcp_sources_repo,
        per_user_secrets_repo,
        tool_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )
    from src.repositories.tool_registry import PASSTHROUGH

    mcp_sources_repo().upsert(
        id="src_crm",
        name="crm",
        transport="http",
        url="https://crm.example.com/mcp",
        auth_method="bearer",
        scope="per_user",
    )
    mcp_sources_repo().upsert(
        id="src_shared", name="shared_src", transport="http", url="https://shared.example.com/mcp"
    )
    tools = tool_registry_repo()
    for tool, source_id, mutating in (
        ("get_mrr", "src_crm", False),
        ("delete_all", "src_crm", True),
        ("secret_report", "src_crm", False),
        ("lookup", "src_shared", False),
    ):
        tools.upsert(
            tool_id=f"{source_id}.{tool}",
            source_id=source_id,
            original_name=tool,
            exposed_name=f"{source_id}_{tool}",
            mode=PASSTHROUGH,
            mutating=mutating,
            input_schema=SCHEMA,
        )
    group = user_groups_repo().create(name="crm-readers", created_by="admin1")
    tools.add_grant("src_crm.get_mrr", group["id"])
    tools.add_grant("src_shared.lookup", group["id"])
    for user_id in ("admin1", "analyst1"):
        user_group_members_repo().add_member(user_id, group["id"], source="admin", added_by="admin1")
    per_user_secrets_repo().upsert("src_crm", "admin1", "admin-token")


@pytest.fixture
def env(tmp_path, monkeypatch, pg_engine):
    from cryptography.fernet import Fernet

    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    enable_metric_governance(monkeypatch)
    _set_instance(monkeypatch, "features", "certified_query_mcp_inputs", True)
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    reset_rate_buckets_for_tests()
    from app.auth.jwt import create_access_token
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="subs_tbl", name="subs", source_type="local", query_mode="local")
    _seed_sources()
    yield client, admin_token, create_access_token("analyst1", "analyst@test.com")
    _reset_ephemeral_key_for_tests()


def _create(client, token, *, slug="cac", sql=JOIN_SQL, parameters=None, inputs=None):
    return client.post(
        "/api/certified-queries",
        json={
            "slug": slug,
            "title": "Customer acquisition cost",
            "question": "What does one new customer cost per month?",
            "sql": sql,
            "parameters": PARAMS if parameters is None else parameters,
            "inputs": [_input()] if inputs is None else inputs,
        },
        headers=_h(token),
    )


def _mcp_get(monkeypatch, client, token: str, ref: str) -> dict:
    import httpx

    import app.api.mcp_http as mcp_http

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.ASGITransport(app=client.app), base_url="http://t")
    )
    reset = mcp_http._current_token.set(token)
    try:
        return asyncio.run(mcp_http.certified_query_get(query_id=ref))
    finally:
        mcp_http._current_token.reset(reset)


def test_inputs_are_stored_hashed_and_read_alike_on_rest_cli_and_mcp(env, monkeypatch):
    client, admin_token, _ = env
    created = _create(client, admin_token)
    assert created.status_code == 201, created.text
    body = created.json()
    expected = _input()
    expected["max_pages"] = 1
    expected["columns"] = [{**c, "required": False} for c in expected["columns"]]
    assert body["inputs"] == [expected]
    from src.repositories import certified_queries_repo

    row = certified_queries_repo().get(body["id"])
    assert row["inputs"] == [expected]
    assert row["definition"]["inputs"] == [expected]
    without_inputs = {k: v for k, v in row["definition"].items() if k != "inputs"}
    from src.semantic import certified_query as binder

    assert body["definition_hash"] == binder.hash_snapshot(row["definition"])
    assert body["definition_hash"] != binder.hash_snapshot(without_inputs)

    changed = client.patch(
        f"/api/certified-queries/{body['id']}",
        json={"inputs": [_input(rows_path="series.by_month")]},
        headers=_h(admin_token),
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["inputs"][0]["rows_path"] == "series.by_month"
    assert changed.json()["definition_hash"] != body["definition_hash"]

    rest = client.get(f"/api/certified-queries/{body['slug']}", headers=_h(admin_token)).json()
    from cli.main import app as cli_app
    from tests._cli import CliRunner
    from tests.test_cli_api_parity import _patch_cli_to_testclient

    _patch_cli_to_testclient(monkeypatch, ["cli.commands.certified_query"], client, admin_token)
    shown = CliRunner().invoke(cli_app, ["certified-query", "show", body["slug"], "--json"])
    assert shown.exit_code == 0, shown.output
    mcp = _mcp_get(monkeypatch, client, admin_token, body["slug"])
    assert json.loads(shown.output)["inputs"] == rest["inputs"] == mcp["inputs"]
    assert rest["inputs"][0]["rows_path"] == "series.by_month"


def test_a_query_without_inputs_keeps_the_old_definition(env):
    client, admin_token, _ = env
    created = _create(
        client,
        admin_token,
        slug="plain",
        sql="SELECT amount FROM subs WHERE amount > $n",
        parameters=PARAMS[:1],
        inputs=[],
    )
    assert created.status_code == 201, created.text
    assert created.json()["inputs"] == []
    from src.repositories import certified_queries_repo

    definition = certified_queries_repo().get(created.json()["id"])["definition"]
    assert set(definition) == {"canon", "sql", "parameters", "metric_id"}


def test_a_parameter_used_only_in_input_arguments_is_accepted(env):
    client, admin_token, _ = env
    created = _create(client, admin_token, sql=INPUT_ONLY_SQL)
    assert created.status_code == 201, created.text
    unused = _create(
        client, admin_token, slug="unused", sql=INPUT_ONLY_SQL, inputs=[_input(arguments={"view": "series"})]
    )
    assert unused.status_code == 422
    assert unused.json()["detail"]["code"] == "unused_parameter"


def test_input_names_never_resolve_to_tables_and_unknown_qualified_relations_are_refused(env):
    client, admin_token, analyst_token = env
    assert _create(client, admin_token, sql=INPUT_ONLY_SQL).status_code == 201
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="crm_mrr_tbl", name="crm_mrr", source_type="local", query_mode="local")
    listed = client.get("/api/certified-queries", headers=_h(analyst_token)).json()["data"]
    assert [q["slug"] for q in listed] == ["cac"]
    assert client.get("/api/certified-queries/cac", headers=_h(analyst_token)).status_code == 200

    refused = _create(
        client,
        analyst_token,
        slug="foreign",
        sql="SELECT c.new_accounts FROM crm_mrr_two c JOIN other_db.main.thing t ON t.month = c.month WHERE t.x > $n",
        inputs=[_input(name="crm_mrr_two")],
    )
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "unresolved_table"


REFUSALS = [
    pytest.param("admin", [_input(rows_path="")], 422, "input_spec_invalid", id="input_spec_invalid"),
    pytest.param("admin", [_input(), _input()], 422, "input_spec_invalid", id="input_name_duplicate"),
    pytest.param("admin", [_input(name="subs")], 422, "input_name_collision", id="input_name_collision"),
    pytest.param(
        "admin",
        [_input(arguments={"view": "series", "date_from": "$nope"})],
        422,
        "input_parameter_unknown",
        id="input_parameter_unknown",
    ),
    pytest.param("admin", [_input(tool="missing")], 422, "input_unavailable", id="input_unavailable"),
    pytest.param(
        "admin", [_input(source="shared_src", tool="lookup")], 422, "input_source_not_per_user", id="not_per_user"
    ),
    pytest.param("admin", [_input(tool="delete_all")], 422, "input_tool_not_read_only", id="not_read_only"),
    pytest.param(
        "admin",
        [_input(arguments={"view": "series", "date_from": "$date_from", "bogus": 1})],
        422,
        "input_arguments_invalid",
        id="input_arguments_invalid",
    ),
    pytest.param("analyst", [_input(tool="secret_report")], 403, "input_forbidden", id="input_forbidden"),
    pytest.param("analyst", [_input()], 422, "input_needs_connection", id="input_needs_connection"),
]


@pytest.mark.parametrize(("who", "inputs", "status", "code"), REFUSALS)
def test_each_input_rule_refuses_with_its_code(env, who, inputs, status, code):
    client, admin_token, analyst_token = env
    sql = INPUT_ONLY_SQL.replace("crm_mrr", inputs[0]["name"] or "crm_mrr")
    response = _create(client, admin_token if who == "admin" else analyst_token, sql=sql, inputs=inputs)
    assert response.status_code == status, response.text
    assert response.json()["detail"]["code"] == code


def test_a_default_bound_into_an_argument_is_checked_against_the_schema(env):
    client, admin_token, _ = env
    parameters = [
        {"name": "n", "type": "int"},
        {"name": "view_name", "type": "string", "required": False, "default": "table"},
    ]
    response = _create(
        client,
        admin_token,
        sql=INPUT_ONLY_SQL,
        parameters=parameters,
        inputs=[_input(arguments={"view": "$view_name"})],
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "input_arguments_invalid"


def test_more_inputs_than_the_instance_allows_are_refused(env, monkeypatch):
    client, admin_token, _ = env
    _set_instance(monkeypatch, "artifacts", "limits", {"max_fetches_per_artifact": 1, "max_fetch_pages": 10})
    response = _create(client, admin_token, sql=INPUT_ONLY_SQL, inputs=[_input(), _input(name="crm_other")])
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "inputs_too_many"


def test_the_switch_gates_inputs_and_certification_of_queries_with_inputs(env, monkeypatch):
    client, admin_token, _ = env
    query = _create(client, admin_token).json()
    certify = {
        "reference_params": {"n": 0, "date_from": "2026-01-01"},
        "expected_result": {"columns": ["amount", "new_accounts"], "rows": []},
        "expected_definition_hash": query["definition_hash"],
    }
    on = client.put(f"/api/certified-queries/{query['id']}/certification", json=certify, headers=_h(admin_token))
    assert on.status_code == 422
    assert on.json()["detail"]["code"] == "inputs_not_executable"

    _set_instance(monkeypatch, "features", "certified_query_mcp_inputs", False)
    off = client.put(f"/api/certified-queries/{query['id']}/certification", json=certify, headers=_h(admin_token))
    assert off.status_code == 422
    assert off.json()["detail"]["code"] == "feature_disabled"
    created = _create(client, admin_token, slug="later")
    assert created.status_code == 422
    assert created.json()["detail"]["code"] == "feature_disabled"
    edited = client.patch(
        f"/api/certified-queries/{query['id']}", json={"inputs": [_input(rows_path="x")]}, headers=_h(admin_token)
    )
    assert edited.status_code == 422
    assert edited.json()["detail"]["code"] == "feature_disabled"
    plain = _create(
        client,
        admin_token,
        slug="plain",
        sql="SELECT amount FROM subs WHERE amount > $n",
        parameters=PARAMS[:1],
        inputs=[],
    )
    assert plain.status_code == 201, plain.text
    renamed = client.patch(f"/api/certified-queries/{query['id']}", json={"title": "CAC"}, headers=_h(admin_token))
    assert renamed.status_code == 200, renamed.text


def test_a_remote_databricks_table_named_like_an_input_does_not_hide_the_query(env):
    client, admin_token, analyst_token = env
    assert _create(client, admin_token, sql=INPUT_ONLY_SQL).status_code == 201
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="crm_mrr_dbx", name="crm_mrr", source_type="databricks", query_mode="remote")
    listed = client.get("/api/certified-queries", headers=_h(analyst_token)).json()["data"]
    assert [q["slug"] for q in listed] == ["cac"]
    assert client.get("/api/certified-queries/cac", headers=_h(analyst_token)).status_code == 200
