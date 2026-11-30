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


LIST_ANSWER = {"series": {"total": [{"month": "2026-01", "movements": {"net_new": {"accounts": 3}}}]}}
KEYED_SQL = (
    "SELECT s.month, s.amount, c.new_accounts FROM subs s JOIN crm_mrr c ON c.month = s.month "
    "WHERE s.amount > $n ORDER BY s.month"
)
KEYED_ANSWER = {
    "series": {
        "total": {
            "2026-01": {"movements": {"Net New": {"accounts": 3}}},
            "2026-02": {"movements": {"Net New": {"accounts": 5}}},
        }
    }
}
KEYED_ROWS = [["2026-01", 100, 3], ["2026-02", 200, 5]]
REFERENCE = {"n": 0, "date_from": "2026-01-01"}


def _keyed_input(**overrides) -> dict:
    return _input(
        key_column="month",
        columns=[{"name": "new_accounts", "path": "movements.Net New.accounts", "type": "BIGINT"}],
        **overrides,
    )


@pytest.fixture
def analytics_subs(env, tmp_path, monkeypatch):
    import src.analytics_backend as analytics_backend
    from src.duckdb_conn import _open_duckdb

    monkeypatch.delenv("AGNES_ANALYTICS_BACKEND", raising=False)
    analytics_backend.reset_analytics_backend_cache()
    conn = _open_duckdb(str(tmp_path / "analytics" / "server.duckdb"))
    try:
        conn.execute(
            "CREATE OR REPLACE TABLE subs AS SELECT * FROM (VALUES ('2026-01', 100), ('2026-02', 200), "
            "('2026-03', 300)) t(month, amount)"
        )
    finally:
        conn.close()
    yield
    analytics_backend.reset_analytics_backend_cache()


def _result(answer, *, is_error: bool = False):
    from connectors.mcp.client import ToolCallResult

    return ToolCallResult(text=json.dumps(answer), data=None if is_error else answer, is_error=is_error)


def _upstream(answer=None, *, call=None, is_error: bool = False):
    from unittest.mock import AsyncMock, patch

    upstream = call if call is not None else AsyncMock(return_value=_result(answer, is_error=is_error))
    return patch("app.services.passthrough_call.call_tool_async", new=upstream)


def _owned(client, token, *, owner="admin@test.com", **create) -> dict:
    query = _create(client, token, **create).json()
    assigned = client.put(f"/api/admin/certified-query-owners/{query['id']}", json={"owner": owner}, headers=_h(token))
    assert assigned.status_code == 200, assigned.text
    return query


def _certify(client, token, query, *, rows, columns=("month", "amount", "new_accounts")):
    body = {
        "reference_params": REFERENCE,
        "expected_result": {"columns": list(columns), "rows": rows},
        "expected_definition_hash": query["definition_hash"],
    }
    return client.put(f"/api/certified-queries/{query['id']}/certification", json=body, headers=_h(token))


def _audit_rows(action: str) -> list[tuple[str, dict]]:
    from src.repositories import audit_repo

    rows, _ = audit_repo().query(action=action, limit=20)
    return [(r["user_id"], r["params"] if isinstance(r["params"], dict) else json.loads(r["params"])) for r in rows]


def _audit_params(action: str) -> list[dict]:
    return [params for _, params in _audit_rows(action)]


def _mcp_call(monkeypatch, client, token: str, tool: str, **arguments) -> dict:
    import httpx

    import app.api.mcp_http as mcp_http

    real = httpx.AsyncClient
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **k: real(transport=httpx.ASGITransport(app=client.app), base_url="http://t")
    )
    reset = mcp_http._current_token.set(token)
    try:
        return asyncio.run(getattr(mcp_http, tool)(**arguments))
    finally:
        mcp_http._current_token.reset(reset)


def _mcp_get(monkeypatch, client, token: str, ref: str) -> dict:
    return _mcp_call(monkeypatch, client, token, "certified_query_get", query_id=ref)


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


def test_the_switch_gates_inputs_certification_and_the_check(env, analytics_subs, monkeypatch):
    client, admin_token, _ = env
    query = _owned(client, admin_token)
    with _upstream(LIST_ANSWER):
        on = _certify(client, admin_token, query, rows=[[100, 3]], columns=("amount", "new_accounts"))
    assert on.status_code == 200, on.text

    _set_instance(monkeypatch, "features", "certified_query_mcp_inputs", False)
    off = _certify(client, admin_token, query, rows=[[100, 3]], columns=("amount", "new_accounts"))
    assert off.status_code == 422
    assert off.json()["detail"]["code"] == "feature_disabled"
    from src.repositories import certified_queries_repo
    from src.semantic import certified_query_checks as checks

    repo = certified_queries_repo()
    cert_id = repo.newest_active_certifications([query["id"]])[query["id"]]["id"]
    assert checks.run_check(cert_id)["status"] == "error"
    assert repo.get_check(cert_id)["detail"]["reason"] == "feature_disabled"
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


def test_certify_and_the_check_fetch_a_keyed_input_as_the_owner_and_join_it(env, analytics_subs):
    client, admin_token, _ = env
    query = _owned(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input()])
    with _upstream(KEYED_ANSWER) as upstream:
        certified = _certify(client, admin_token, query, rows=KEYED_ROWS)
    assert certified.status_code == 200, certified.text
    assert certified.json()["certification"]["state"] == "certified"
    call = upstream.await_args.kwargs
    assert (call["caller_user_id"], call["reader_credential_only"]) == ("admin1", True)
    assert call["arguments"] == {"view": "series", "date_from": "2026-01-01"}

    via = f"certified_query:{query['id']}"
    assert {(p.get("via"), p.get("run_kind")) for p in _audit_params("mcp.passthrough_call")} == {(via, "certify")}
    from src.artifacts.mcp_fetch import BUDGET_SCOPE, _budget_day
    from src.repositories import artifacts_repo, certified_queries_repo
    from src.semantic import certified_query_checks as checks

    assert artifacts_repo().read_counter(BUDGET_SCOPE, via, _budget_day()) == 1
    cert_id = certified_queries_repo().newest_active_certifications([query["id"]])[query["id"]]["id"]
    assert cert_id in checks.checkable_certification_ids()
    detail = client.get(f"/api/certified-queries/{query['id']}", headers=_h(admin_token)).json()
    assert detail["check"]["next_sweep_at"] is not None

    mark = certified_queries_repo().get_certification(cert_id)["input_fingerprints"]["crm_mrr"]
    assert (mark["row_count"], len(mark["rows_sha256"]), mark["fetched_at"][-1]) == (2, 64, "Z")
    reordered = {"series": {"total": dict(reversed(KEYED_ANSWER["series"]["total"].items()))}}
    with _upstream(reordered):
        assert checks.run_check(cert_id)["status"] == "ok"
    entry = certified_queries_repo().get_check(cert_id)["detail"]["inputs"]["crm_mrr"]
    assert entry["fetched_at"].endswith("Z")
    assert {k: v for k, v in entry.items() if k != "fetched_at"} == {
        "rows": 2,
        "pages": 1,
        "rows_sha256": mark["rows_sha256"],
        "changed": False,
    }
    detail = client.get(f"/api/certified-queries/{query['id']}", headers=_h(admin_token)).json()
    assert detail["reference"]["input_fingerprints"] == {"crm_mrr": mark}
    assert detail["check"]["inputs_changed"] == []
    assert (via, "check") in {(p.get("via"), p.get("run_kind")) for p in _audit_params("mcp.passthrough_call")}
    assert artifacts_repo().read_counter(BUDGET_SCOPE, via, _budget_day()) == 2


def test_a_check_after_the_owners_sign_in_is_gone_records_input_needs_connection(env, analytics_subs, monkeypatch):
    client, admin_token, _ = env
    query = _owned(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input()])
    with _upstream(KEYED_ANSWER):
        assert _certify(client, admin_token, query, rows=KEYED_ROWS).status_code == 200
    sent = []
    monkeypatch.setattr(
        "app.notifications.publish_notification", lambda user, payload, **kw: sent.append((user, payload))
    )
    from src.repositories import certified_queries_repo, per_user_secrets_repo
    from src.semantic import certified_query_checks as checks

    per_user_secrets_repo().delete("src_crm", "admin1")
    cert_id = certified_queries_repo().newest_active_certifications([query["id"]])[query["id"]]["id"]
    with _upstream(KEYED_ANSWER) as upstream:
        assert checks.run_check(cert_id)["status"] == "error"
    upstream.assert_not_called()
    detail = certified_queries_repo().get_check(cert_id)["detail"]
    assert (detail["reason"], detail["input"], detail["fetch_kind"]) == (
        "input_needs_connection",
        "crm_mrr",
        "needs_connection",
    )
    assert [user for user, _ in sent] == ["admin1"]


async def _never_answers(*_args, **_kwargs):
    import asyncio

    await asyncio.Event().wait()


def _mutating(monkeypatch):
    _tool(mutating=True)


def _disabled(monkeypatch):
    _tool(enabled=False)


def _limits(**limits):
    def apply(monkeypatch):
        _set_instance(monkeypatch, "artifacts", "limits", limits)

    return apply


def _rate_limited(monkeypatch):
    _tool(rate_limit_pm=1)
    _set_instance(monkeypatch, "artifacts", "limits", {"query_timeout_s": 5})


def _tool(**fields) -> None:
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    tool_registry_repo().upsert(
        tool_id="src_crm.get_mrr",
        source_id="src_crm",
        original_name="get_mrr",
        exposed_name="src_crm_get_mrr",
        mode=PASSTHROUGH,
        input_schema=SCHEMA,
        **fields,
    )


FAILURES = [
    pytest.param({}, None, KEYED_ANSWER, False, "input_needs_connection", "needs_connection", id="needs_connection"),
    pytest.param({}, _mutating, KEYED_ANSWER, False, "input_forbidden", "forbidden", id="forbidden"),
    pytest.param({}, _disabled, KEYED_ANSWER, False, "input_unavailable", "unavailable", id="unavailable"),
    pytest.param({}, _rate_limited, KEYED_ANSWER, True, "input_throttled", "throttled", id="throttled"),
    pytest.param(
        {},
        _limits(max_fetch_calls_per_day=1),
        KEYED_ANSWER,
        True,
        "input_budget_exhausted",
        "budget_exhausted",
        id="budget_exhausted",
    ),
    pytest.param({}, _limits(query_timeout_s=1), None, False, "input_deadline", "deadline", id="deadline"),
    pytest.param({}, _limits(max_fetch_rows=1), KEYED_ANSWER, False, "input_too_large", "too_large", id="too_large"),
    pytest.param(
        {"incomplete_path": "series.partial"},
        None,
        {"series": {**KEYED_ANSWER["series"], "partial": True}},
        False,
        "input_truncated",
        "ok",
        id="truncated",
    ),
    pytest.param(
        {},
        None,
        {"series": {"total": {"2026-01": {"movements": {"Net New": {"accounts": "three"}}}}}},
        False,
        "input_type_mismatch",
        "invalid",
        id="type_mismatch",
    ),
    pytest.param({}, None, "error", False, "input_failed", "upstream_error", id="failed"),
]


@pytest.mark.parametrize(("spec", "setup", "answer", "certify_first", "code", "kind"), FAILURES)
def test_each_failed_or_partial_input_refuses_certification_with_its_code(
    env, analytics_subs, monkeypatch, spec, setup, answer, certify_first, code, kind
):
    client, admin_token, _ = env
    owner = "analyst@test.com" if code == "input_needs_connection" else "admin@test.com"
    query = _owned(client, admin_token, owner=owner, sql=KEYED_SQL, inputs=[_keyed_input(**spec)])
    if setup is not None:
        setup(monkeypatch)
    if certify_first:
        with _upstream(KEYED_ANSWER):
            assert _certify(client, admin_token, query, rows=KEYED_ROWS).status_code == 200
    upstream = _upstream(call=_never_answers) if answer is None else _upstream(answer, is_error=answer == "error")
    with upstream:
        refused = _certify(client, admin_token, query, rows=KEYED_ROWS)
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["input"], detail["fetch_kind"]) == (code, "crm_mrr", kind)
    if code == "input_needs_connection":
        assert detail["connect_url"].endswith("/settings/connections?source=src_crm")
    if not certify_first:
        from src.repositories import certified_queries_repo

        assert certified_queries_repo().newest_active_certifications([query["id"]]) == {}


def test_a_grant_revoked_between_two_pages_of_one_input_stops_the_fetch(env, analytics_subs):
    from unittest.mock import AsyncMock

    from src.repositories import per_user_secrets_repo, tool_registry_repo, user_groups_repo

    client, admin_token, _ = env
    per_user_secrets_repo().upsert("src_crm", "analyst1", "analyst-token")
    paged = _keyed_input(paging={"cursor_arg": "after", "next_cursor_path": "next"}, max_pages=3)
    query = _owned(client, admin_token, owner="analyst@test.com", sql=KEYED_SQL, inputs=[paged])
    readers = user_groups_repo().get_by_name("crm-readers")["id"]

    async def first_page_then_revoke(*_args, **_kwargs):
        tool_registry_repo().remove_grant("src_crm.get_mrr", readers)
        return _result({**KEYED_ANSWER, "next": "page-2"})

    upstream = AsyncMock(side_effect=first_page_then_revoke)
    with _upstream(call=upstream):
        refused = _certify(client, admin_token, query, rows=KEYED_ROWS)
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["input"], detail["fetch_kind"]) == ("input_forbidden", "crm_mrr", "forbidden")
    assert upstream.await_count == 1


def test_inside_one_viewer_refresh_a_login_removed_between_pages_stops_the_fetch_and_every_page_is_audited(
    env, analytics_subs
):
    from unittest.mock import AsyncMock

    from src.refresh_auth_cache import refresh_scope
    from src.repositories import certified_queries_repo, per_user_secrets_repo, users_repo
    from src.semantic import certified_query as binder
    from src.semantic import certified_query_inputs as query_inputs
    from src.semantic.certified_query import CertifiedQueryError

    client, admin_token, _ = env
    per_user_secrets_repo().upsert("src_crm", "analyst1", "analyst-token")
    paged = _keyed_input(paging={"cursor_arg": "after", "next_cursor_path": "next"}, max_pages=3)
    created = _owned(client, admin_token, owner="analyst@test.com", sql=KEYED_SQL, inputs=[paged])
    query = certified_queries_repo().get(created["id"])
    specs = binder.normalize_parameters(query["parameters"])
    values = binder.bind(query["sql"], specs, REFERENCE, query_inputs.bound_names(query["inputs"], specs)).values
    reader = users_repo().get_by_id("analyst1")
    calls: list[int] = []

    async def second_page_drops_the_login(*_args, **_kwargs):
        calls.append(1)
        if len(calls) == 2:
            per_user_secrets_repo().delete("src_crm", "analyst1")
        month = f"2026-0{len(calls)}"
        page = {"series": {"total": {month: {"movements": {"Net New": {"accounts": 1}}}}}}
        return _result({**page, "next": f"page-{len(calls) + 1}"})

    upstream = AsyncMock(side_effect=second_page_drops_the_login)
    with _upstream(call=upstream), refresh_scope(reader), pytest.raises(CertifiedQueryError) as refused:
        query_inputs.fetch(query, specs, values, reader, query_inputs.RUN_ARTIFACT)
    assert (refused.value.code, len(calls)) == (query_inputs.INPUT_NEEDS_CONNECTION, 2)
    via = f"certified_query:{query['id']}"
    assert len([p for p in _audit_params("mcp.passthrough_call") if p.get("via") == via]) == 2


def test_a_check_never_calls_a_tool_for_a_definition_changed_by_a_new_owner(env, analytics_subs, monkeypatch):
    client, admin_token, analyst_token = env
    query = _owned(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input()])
    with _upstream(KEYED_ANSWER):
        assert _certify(client, admin_token, query, rows=KEYED_ROWS).status_code == 200
    from src.repositories import certified_queries_repo, per_user_secrets_repo
    from src.semantic import certified_query_checks as checks

    cert_id = certified_queries_repo().newest_active_certifications([query["id"]])[query["id"]]["id"]
    reassigned = client.put(
        f"/api/admin/certified-query-owners/{query['id']}", json={"owner": "analyst@test.com"}, headers=_h(admin_token)
    )
    assert reassigned.status_code == 200, reassigned.text
    per_user_secrets_repo().upsert("src_crm", "analyst1", "analyst-token")
    from tests.conftest import grant_table_via_package

    grant_table_via_package(None, "subs_tbl", "analyst1")
    edited = client.patch(
        f"/api/certified-queries/{query['id']}",
        json={
            "inputs": [
                _keyed_input(),
                _keyed_input(name="crm_other", arguments={"view": "series", "date_from": "2020-01-01"}),
            ]
        },
        headers=_h(analyst_token),
    )
    assert edited.status_code == 200, edited.text
    with _upstream(KEYED_ANSWER) as upstream:
        assert checks.run_check(cert_id) == {"status": "skipped", "reason": "not_current"}
    upstream.assert_not_called()


def test_an_artifact_publishes_a_query_with_inputs_only_while_the_switch_is_on(env, analytics_subs, monkeypatch):
    client, admin_token, _ = env
    query = _owned(
        client,
        admin_token,
        sql=KEYED_SQL,
        parameters=PARAMS[:1],
        inputs=[_keyed_input(arguments={"view": "series"})],
    )
    certify = {
        "reference_params": {"n": 0},
        "expected_result": {"columns": ["month", "amount", "new_accounts"], "rows": KEYED_ROWS},
        "expected_definition_hash": query["definition_hash"],
    }
    with _upstream(KEYED_ANSWER):
        certified = client.put(
            f"/api/certified-queries/{query['id']}/certification", json=certify, headers=_h(admin_token)
        )
    assert certified.status_code == 200, certified.text
    from src.artifacts.certified_entries import pin_entry
    from src.artifacts.errors import ArtifactError
    from src.artifacts.queries import validate_manifest
    from src.repositories import table_registry_repo

    def publish():
        return validate_manifest(
            [{"name": "cac", "certified_query": "cac", "params": {"n": 0}}],
            remote_allowed=False,
            catalog=table_registry_repo(),
            certified_pinner=pin_entry,
        )

    assert publish().queries[0].pin["tables"] == ["subs_tbl"]
    _set_instance(monkeypatch, "features", "certified_query_mcp_inputs", False)
    with pytest.raises(ArtifactError) as refused:
        publish()
    assert (refused.value.code, refused.value.status) == ("feature_disabled", 422)


def _run(client, token, ref, params=None):
    body = {"params": REFERENCE if params is None else params}
    return client.post(f"/api/certified-queries/{ref}/run", json=body, headers=_h(token))


def test_a_non_owner_runs_a_query_with_their_own_login_alike_on_rest_cli_and_mcp(env, analytics_subs, monkeypatch):
    client, admin_token, analyst_token = env
    query = _owned(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input()])
    with _upstream(KEYED_ANSWER):
        assert _certify(client, admin_token, query, rows=KEYED_ROWS).status_code == 200
    from src.repositories import per_user_secrets_repo
    from tests.conftest import grant_table_via_package

    grant_table_via_package(None, "subs_tbl", "analyst1")
    per_user_secrets_repo().upsert("src_crm", "analyst1", "analyst-token")
    from cli.main import app as cli_app
    from tests._cli import CliRunner
    from tests.test_cli_api_parity import _patch_cli_to_testclient

    _patch_cli_to_testclient(monkeypatch, ["cli.commands.certified_query"], client, analyst_token)
    cli_args = ["certified-query", "run", query["slug"], "--param", "n=0", "--param", "date_from=2026-01-01", "--json"]
    with _upstream(KEYED_ANSWER) as upstream:
        rest = _run(client, analyst_token, query["slug"])
        assert rest.status_code == 200, rest.text
        cli = CliRunner().invoke(cli_app, cli_args)
        assert cli.exit_code == 0, cli.output
        mcp = _mcp_call(
            monkeypatch, client, analyst_token, "certified_query_run", query_id=query["slug"], params=REFERENCE
        )
    answers = [rest.json(), json.loads(cli.stdout), mcp]
    fetched_at = {answer["inputs_meta"][0].pop("fetched_at") for answer in answers}
    assert len(fetched_at) == 3
    for answer in answers:
        answer["check"].pop("next_sweep_at")
    assert answers[0] == answers[1] == answers[2]
    assert answers[0]["rows"] == KEYED_ROWS
    assert (answers[0]["truncated"], answers[0]["certification"]["state"]) == (False, "certified")
    assert (answers[0]["source"], answers[0]["row_scope"]) == ("server", None)
    assert answers[0]["inputs_meta"] == [
        {"name": "crm_mrr", "row_count": 2, "pages": 1, "complete": True, "missing_columns": []}
    ]

    assert upstream.await_count == 3
    assert {(c.kwargs["caller_user_id"], c.kwargs["reader_credential_only"]) for c in upstream.await_args_list} == {
        ("analyst1", True)
    }
    via = f"certified_query:{query['id']}"
    run_calls = [
        user
        for user, params in _audit_rows("mcp.passthrough_call")
        if (params.get("via"), params.get("run_kind")) == (via, "run")
    ]
    assert run_calls == ["analyst1"] * 3
    runs = _audit_rows("certified_query.run")
    assert [user for user, _ in runs] == ["analyst1"] * 3
    assert {(p["rows"], p["truncated"], tuple(p["inputs"])) for _, p in runs} == {(2, False, ("crm_mrr",))}


RUN_REFUSALS = [
    pytest.param("get_mrr", 422, "input_needs_connection", id="no_own_login"),
    pytest.param("secret_report", 403, "input_forbidden", id="no_tool_grant"),
]


@pytest.mark.parametrize(("tool", "status", "code"), RUN_REFUSALS)
def test_a_run_never_calls_a_tool_without_the_callers_own_login_and_grant(env, analytics_subs, tool, status, code):
    client, admin_token, analyst_token = env
    query = _owned(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input(tool=tool)])
    from tests.conftest import grant_table_via_package

    grant_table_via_package(None, "subs_tbl", "analyst1")
    with _upstream(KEYED_ANSWER) as upstream:
        refused = _run(client, analyst_token, query["slug"])
    upstream.assert_not_called()
    assert refused.status_code == status, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["input"]) == (code, "crm_mrr")
    if code == "input_needs_connection":
        assert detail["connect_url"].endswith("/settings/connections?source=src_crm")
    assert _audit_rows("mcp.passthrough_call") == []
    assert not [params for _, params in _audit_rows("certified_query.run") if "rows" in params]


def test_a_run_is_cut_at_the_row_limit_and_a_query_without_inputs_ignores_the_switch(env, analytics_subs, monkeypatch):
    client, admin_token, _ = env
    plain_sql = "SELECT month, amount FROM subs WHERE amount > $n ORDER BY month"
    assert (
        _create(client, admin_token, slug="plain", sql=plain_sql, parameters=PARAMS[:1], inputs=[]).status_code == 201
    )
    assert _create(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input()]).status_code == 201
    _set_instance(monkeypatch, "certified_queries", "run_max_rows", 2)
    _set_instance(monkeypatch, "features", "certified_query_mcp_inputs", False)
    with _upstream(KEYED_ANSWER) as upstream:
        cut = _run(client, admin_token, "plain", {"n": 0})
        off = _run(client, admin_token, "cac")
    upstream.assert_not_called()
    assert cut.status_code == 200, cut.text
    body = cut.json()
    assert (body["rows"], body["row_count"], body["truncated"], body["inputs_meta"]) == (
        [["2026-01", 100], ["2026-02", 200]],
        2,
        True,
        [],
    )
    assert (off.status_code, off.json()["detail"]["code"]) == (404, "feature_disabled")


def test_a_run_filtered_by_an_access_policy_says_so_on_rest_cli_and_mcp(env, analytics_subs, monkeypatch):
    client, admin_token, analyst_token = env
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    plain_sql = "SELECT month, amount FROM subs WHERE amount > $n ORDER BY month"
    assert (
        _create(client, admin_token, slug="plain", sql=plain_sql, parameters=PARAMS[:1], inputs=[]).status_code == 201
    )
    from cli.main import app as cli_app
    from cli.query_hints import row_scope_note
    from src.repositories import table_registry_repo
    from tests._cli import CliRunner
    from tests.conftest import grant_table_via_package
    from tests.test_cli_api_parity import _patch_cli_to_testclient

    grant_table_via_package(None, "subs_tbl", "analyst1")
    table_registry_repo().set_access_policy(
        "subs_tbl", sql="SELECT * FROM subs WHERE month <> '2026-02'", note="no February", updated_by="admin1"
    )
    rest = _run(client, analyst_token, "plain", {"n": 0})
    assert rest.status_code == 200, rest.text
    body = rest.json()
    assert body["rows"] == [["2026-01", 100], ["2026-03", 300]]
    assert body["row_scope"]["policied_tables"] == ["subs_tbl"]
    _patch_cli_to_testclient(monkeypatch, ["cli.commands.certified_query"], client, analyst_token)
    text = CliRunner().invoke(cli_app, ["certified-query", "run", "plain", "--param", "n=0"])
    assert text.exit_code == 0, text.output
    assert row_scope_note(body["row_scope"]) in text.stderr
    mcp = _mcp_call(monkeypatch, client, analyst_token, "certified_query_run", query_id="plain", params={"n": 0})
    assert mcp["row_scope"] == body["row_scope"]


def test_a_check_names_the_inputs_that_changed_alike_on_rest_cli_and_mcp(env, analytics_subs, monkeypatch):
    client, admin_token, _ = env
    query = _owned(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input()])
    with _upstream(KEYED_ANSWER):
        assert _certify(client, admin_token, query, rows=KEYED_ROWS).status_code == 200
    from src.repositories import certified_queries_repo
    from src.semantic import certified_query_checks as checks

    cert_id = certified_queries_repo().newest_active_certifications([query["id"]])[query["id"]]["id"]
    moved = {
        "series": {"total": {**KEYED_ANSWER["series"]["total"], "2026-02": {"movements": {"Net New": {"accounts": 6}}}}}
    }
    with _upstream(moved):
        assert checks.run_check(cert_id)["status"] == "mismatch"
    stored = certified_queries_repo().get_check(cert_id)["detail"]
    assert (stored["kind"], stored["inputs"]["crm_mrr"]["changed"]) == ("cells", True)

    rest = client.get(f"/api/certified-queries/{query['slug']}", headers=_h(admin_token)).json()
    assert (rest["check"]["status"], rest["check"]["inputs_changed"]) == ("mismatch", ["crm_mrr"])
    assert _mcp_get(monkeypatch, client, admin_token, query["slug"])["check"]["inputs_changed"] == ["crm_mrr"]
    from cli.main import app as cli_app
    from tests._cli import CliRunner
    from tests.test_cli_api_parity import _patch_cli_to_testclient

    _patch_cli_to_testclient(monkeypatch, ["cli.commands.certified_query"], client, admin_token)
    shown = CliRunner().invoke(cli_app, ["certified-query", "show", query["slug"]])
    assert shown.exit_code == 0, shown.output
    assert "Inputs changed since certification: crm_mrr" in shown.output

    plain = _owned(
        client,
        admin_token,
        slug="plain",
        sql="SELECT amount FROM subs WHERE amount > $n",
        parameters=PARAMS[:1],
        inputs=[],
    )
    body = {
        "reference_params": {"n": 250},
        "expected_result": {"columns": ["amount"], "rows": [[300]]},
        "expected_definition_hash": plain["definition_hash"],
    }
    certified = client.put(f"/api/certified-queries/{plain['id']}/certification", json=body, headers=_h(admin_token))
    assert certified.status_code == 200, certified.text
    assert certified.json()["reference"]["input_fingerprints"] is None
    assert certified.json()["check"]["inputs_changed"] is None


MONEY_SQL = "SELECT sum(mrr) AS total FROM crm_mrr WHERE mrr > $n"


def _money_input() -> dict:
    return _input(key_column="month", columns=[{"name": "mrr", "path": "mrr", "type": "DECIMAL(18,2)"}])


def test_a_sum_over_a_decimal_input_certifies_against_a_decimal_string_with_no_tolerance(env, analytics_subs):
    client, admin_token, _ = env
    query = _owned(client, admin_token, sql=MONEY_SQL, inputs=[_money_input()])
    answer = {"series": {"total": {f"2026-{month:02d}": {"mrr": "0.10"} for month in range(1, 11)}}}
    with _upstream(answer):
        certified = _certify(client, admin_token, query, rows=[["1.00"]], columns=("total",))
    assert certified.status_code == 200, certified.text
    with _upstream(answer):
        wrong = _certify(client, admin_token, query, rows=[["1.01"]], columns=("total",))
    assert (wrong.status_code, wrong.json()["detail"]["code"]) == (422, "reference_mismatch")
    with _upstream({"series": {"total": {"2026-01": {"mrr": "0.105"}}}}):
        refused = _certify(client, admin_token, query, rows=[["0.10"]], columns=("total",))
    assert (refused.status_code, refused.json()["detail"]["code"]) == (422, "input_type_mismatch")
    saved = _create(
        client,
        admin_token,
        slug="bad",
        sql=MONEY_SQL,
        inputs=[{**_money_input(), "columns": [{"name": "mrr", "path": "mrr", "type": "DECIMAL(39,2)"}]}],
    )
    assert (saved.status_code, saved.json()["detail"]["code"]) == (422, "input_spec_invalid")


def test_a_declared_column_missing_in_every_row_fails_certify_and_is_named_by_a_check_and_a_run(
    env, analytics_subs, monkeypatch
):
    client, admin_token, _ = env
    query = _owned(client, admin_token, sql=KEYED_SQL, inputs=[_keyed_input()])
    renamed = {
        "series": {"total": {month: {"movements": {"Net New": {"customers": 3}}} for month in ("2026-01", "2026-02")}}
    }
    with _upstream(renamed):
        refused = _certify(client, admin_token, query, rows=KEYED_ROWS)
    assert refused.status_code == 422, refused.text
    detail = refused.json()["detail"]
    assert (detail["code"], detail["input"], detail["column"]) == ("input_column_missing", "crm_mrr", "new_accounts")
    assert "new_accounts" in detail["message"]

    with _upstream({"series": {"total": {}}}):
        empty = _certify(client, admin_token, query, rows=[])
    assert empty.status_code == 200, empty.text
    nulls = {
        "series": {"total": {month: {"movements": {"Net New": {"accounts": None}}} for month in ("2026-01", "2026-02")}}
    }
    with _upstream(nulls):
        certified = _certify(client, admin_token, query, rows=[["2026-01", 100, None], ["2026-02", 200, None]])
    assert certified.status_code == 200, certified.text

    from src.repositories import certified_queries_repo
    from src.semantic import certified_query_checks as checks

    cert_id = certified_queries_repo().newest_active_certifications([query["id"]])[query["id"]]["id"]
    with _upstream(renamed):
        assert checks.run_check(cert_id)["status"] == "error"
        ran = _run(client, admin_token, query["slug"])
    stored = certified_queries_repo().get_check(cert_id)["detail"]
    assert (stored["reason"], stored["input"], stored["column"]) == ("input_column_missing", "crm_mrr", "new_accounts")
    assert ran.status_code == 200, ran.text
    assert ran.json()["rows"] == [["2026-01", 100, None], ["2026-02", 200, None]]
    assert [meta["missing_columns"] for meta in ran.json()["inputs_meta"]] == [["new_accounts"]]

    from cli.main import app as cli_app
    from tests._cli import CliRunner
    from tests.test_cli_api_parity import _patch_cli_to_testclient

    _patch_cli_to_testclient(monkeypatch, ["cli.commands.certified_query"], client, admin_token)
    args = ["certified-query", "run", query["slug"], "--param", "n=0", "--param", "date_from=2026-01-01"]
    with _upstream(renamed):
        text = CliRunner().invoke(cli_app, args)
    assert text.exit_code == 0, text.output
    assert "Input crm_mrr: no row had new_accounts" in text.output


def test_a_zero_hashes_alike_whatever_its_sign():
    from decimal import Decimal

    from src.query_inputs import InputRelation
    from src.semantic.certified_query_inputs import rows_sha256

    columns = (("amount", "DECIMAL(18,2)"), ("ratio", "DOUBLE"))
    plain = InputRelation(columns=columns, rows=((Decimal("0.00"), 0.0),))
    signed = InputRelation(columns=columns, rows=((Decimal("-0.00"), -0.0),))
    other = InputRelation(columns=columns, rows=((Decimal("-0.01"), 0.0),))
    assert rows_sha256(plain) == rows_sha256(signed) != rows_sha256(other)


def test_text_with_a_broken_character_has_a_fingerprint():
    from dataclasses import replace

    from src.query_inputs import InputRelation
    from src.semantic.certified_query_inputs import rows_sha256

    broken = InputRelation(columns=(("name", "VARCHAR"),), rows=(("caf\ud83d",),))
    assert rows_sha256(broken) != rows_sha256(replace(broken, rows=(("caf",),)))
