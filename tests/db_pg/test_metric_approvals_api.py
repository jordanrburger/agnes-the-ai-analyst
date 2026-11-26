from __future__ import annotations

import json

import pytest

from tests._page_refusal import refused_with
from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.metric_governance_helpers import enable_metric_governance

METRIC_ID = "revenue/mrr"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _metric_governance_on(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    enable_metric_governance(monkeypatch)


@pytest.fixture
def approvals_env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.auth.jwt import create_access_token
    from src.repositories import metric_repo, profile_repo, table_registry_repo

    table_registry_repo().register(id="subs_tbl", name="subs", source_type="local", query_mode="local")
    profile_repo().save(
        "subs_tbl",
        {"columns": [{"name": n} for n in ("amount", "status", "billed_on", "country")]},
    )
    create_metric(metric_repo())
    analyst_token = create_access_token("analyst1", "analyst@test.com")
    return client, admin_token, analyst_token


def create_metric(repo, **overrides):
    fields = {
        "id": METRIC_ID,
        "name": "mrr",
        "display_name": "MRR",
        "category": "revenue",
        "sql": "SELECT SUM(amount) FROM subs WHERE status = 'active'",
        "table_name": "subs",
        "expression": "SUM(amount)",
        "time_column": "billed_on",
        "filters": ["status = 'active'"],
        "dimensions": ["country"],
        "source": "manual",
    }
    fields.update(overrides)
    return repo.create(**fields)


def _assign_owner(client, token, owner="admin@test.com"):
    return client.put(f"/api/admin/metric-owners/{METRIC_ID}", json={"owner": owner}, headers=_h(token))


def _approve(client, token, expected=None, **overrides):
    preview = client.get(f"/api/metric-approvals/{METRIC_ID}/preview", headers=_h(token)).json()
    contract = {**preview["contract"], "grains": ["day", "month"], **overrides}
    body = {
        "contract": contract,
        "max_age_s": 3600,
        "expected_definition_hash": expected or preview["metric_definition_hash"],
    }
    return client.put(f"/api/metric-approvals/{METRIC_ID}", json=body, headers=_h(token))


def test_owner_approves_and_state_follows_the_definition(approvals_env):
    client, admin_token, _ = approvals_env
    assert _assign_owner(client, admin_token).status_code == 200

    preview = client.get(f"/api/metric-approvals/{METRIC_ID}/preview", headers=_h(admin_token)).json()
    assert preview["eligible"] is True
    assert preview["contract"]["table"] == "subs_tbl"
    assert preview["contract"]["required_predicates"] == ["status = 'active'"]

    approved = _approve(client, admin_token)
    assert approved.status_code == 200
    assert approved.json()["state"] == "approved"
    assert approved.json()["admin_override"] is False

    shown = client.get(f"/api/metrics/{METRIC_ID}", headers=_h(admin_token)).json()
    assert shown["approval"]["state"] == "approved"
    assert shown["approval"]["contract"]["aggregate"] == "SUM(amount)"

    from src.repositories import metric_repo

    create_metric(metric_repo(), expression="SUM(amount * 2)")
    lapsed = client.get(f"/api/metrics/{METRIC_ID}", headers=_h(admin_token)).json()
    assert lapsed["approval"]["state"] == "lapsed"

    revoked = client.post(
        f"/api/metric-approvals/{METRIC_ID}/revoke", json={"reason": "wrong"}, headers=_h(admin_token)
    )
    assert revoked.status_code == 200
    assert revoked.json()["state"] == "none"


def test_admin_approving_for_another_owner_records_override(approvals_env):
    client, admin_token, _ = approvals_env
    assert _assign_owner(client, admin_token, "analyst@test.com").status_code == 200
    approved = _approve(client, admin_token)
    assert approved.status_code == 200
    assert approved.json()["admin_override"] is True


def test_stale_expected_hash_is_a_definition_changed_conflict(approvals_env):
    client, admin_token, _ = approvals_env
    _assign_owner(client, admin_token)
    response = _approve(client, admin_token, expected="0" * 64)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "definition_changed"
    assert detail["current_definition_hash"]


def test_non_owner_non_admin_is_refused(approvals_env):
    client, admin_token, analyst_token = approvals_env
    _assign_owner(client, admin_token)
    response = client.put(
        f"/api/metric-approvals/{METRIC_ID}",
        json={"contract": {}, "max_age_s": 3600, "expected_definition_hash": "x"},
        headers=_h(analyst_token),
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "approval_forbidden"
    assert (
        client.put(
            f"/api/admin/metric-owners/{METRIC_ID}", json={"owner": "analyst@test.com"}, headers=_h(analyst_token)
        ).status_code
        == 403
    )


def test_metric_without_owner_cannot_be_approved(approvals_env):
    client, admin_token, _ = approvals_env
    response = _approve(client, admin_token, expected="x")
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "owner_required"


def test_contract_with_a_subquery_is_refused_with_findings(approvals_env):
    client, admin_token, _ = approvals_env
    _assign_owner(client, admin_token)
    response = _approve(client, admin_token, required_predicates=["status IN (SELECT status FROM secrets)"])
    assert response.status_code == 422
    assert response.json()["detail"]["findings"]


def test_duckdb_backend_answers_typed_501(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    response = client.put(
        f"/api/admin/metric-owners/{METRIC_ID}", json={"owner": "admin@test.com"}, headers=_h(admin_token)
    )
    assert response.status_code == 501
    assert response.json()["error"] == "requires_postgres_backend"


def test_deleting_a_metric_whose_id_ends_in_owner_still_deletes_it(approvals_env):
    client, admin_token, _ = approvals_env
    from src.repositories import metric_repo

    create_metric(metric_repo(), id="sales/owner", name="owner", category="sales")
    response = client.delete("/api/admin/metrics/sales/owner", headers=_h(admin_token))
    assert response.status_code == 204
    assert metric_repo().get("sales/owner") is None


def test_sandbox_scoped_credential_cannot_approve_or_assign(approvals_env):
    client, admin_token, _ = approvals_env
    from app.auth.jwt import create_access_token

    _assign_owner(client, admin_token)
    sandbox = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat-sandbox"})
    approve = client.put(
        f"/api/metric-approvals/{METRIC_ID}",
        json={"contract": {}, "max_age_s": 3600, "expected_definition_hash": "x"},
        headers=_h(sandbox),
    )
    assert approve.status_code == 403
    revoke = client.post(f"/api/metric-approvals/{METRIC_ID}/revoke", json={"reason": "x"}, headers=_h(sandbox))
    assert revoke.status_code == 403
    assign = client.put(
        f"/api/admin/metric-owners/{METRIC_ID}", json={"owner": "analyst@test.com"}, headers=_h(sandbox)
    )
    assert assign.status_code == 403


def test_contract_column_missing_from_the_table_is_not_eligible(approvals_env):
    client, admin_token, _ = approvals_env
    _assign_owner(client, admin_token)
    response = _approve(client, admin_token, dimensions=["nonexistent"])
    assert response.status_code == 422
    findings = response.json()["detail"]["findings"]
    assert any(f["code"] == "unknown_column" and "nonexistent" in f["message"] for f in findings)


def test_table_without_column_metadata_is_not_eligible(approvals_env):
    client, admin_token, _ = approvals_env
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="bare", name="bare", source_type="local", query_mode="local")
    from src.repositories import metric_repo

    create_metric(metric_repo(), table_name="bare")
    preview = client.get(f"/api/metric-approvals/{METRIC_ID}/preview", headers=_h(admin_token)).json()
    assert preview["eligible"] is False
    assert any(f["code"] == "columns_unknown" for f in preview["findings"])


def test_text_time_column_is_not_eligible_until_a_cast_is_declared(approvals_env, tmp_path):
    from src.duckdb_conn import _open_duckdb

    client, admin_token, _ = approvals_env
    _assign_owner(client, admin_token)
    parquet = tmp_path / "extracts" / "local" / "data" / "subs.parquet"
    parquet.parent.mkdir(parents=True)
    seed = _open_duckdb(":memory:")
    seed.execute(
        f"COPY (SELECT 1.5 AS amount, 'active' AS status, '2026-10-05' AS billed_on, 'CZ' AS country) "
        f"TO '{parquet}' (FORMAT PARQUET)"
    )
    seed.close()

    preview = client.get(f"/api/metric-approvals/{METRIC_ID}/preview", headers=_h(admin_token)).json()
    assert preview["eligible"] is False
    assert any(f["code"] == "time_column_not_temporal" for f in preview["findings"])
    refused = _approve(client, admin_token)
    assert refused.status_code == 422
    assert any(f["code"] == "time_column_not_temporal" for f in refused.json()["detail"]["findings"])

    cast_preview = client.get(
        f"/api/metric-approvals/{METRIC_ID}/preview", params={"time_column_cast": "DATE"}, headers=_h(admin_token)
    ).json()
    assert cast_preview["eligible"] is True
    assert cast_preview["contract"]["time_column_cast"] == "DATE"
    approved = _approve(client, admin_token, time_column_cast="DATE")
    assert approved.status_code == 200
    assert approved.json()["contract"]["time_column_cast"] == "DATE"


def test_preview_validates_the_draft_time_column_not_the_metric_row(approvals_env):
    from src.repositories import metric_repo

    client, admin_token, _ = approvals_env
    metric_repo().delete(METRIC_ID)
    create_metric(metric_repo(), time_column=None)

    row_preview = client.get(f"/api/metric-approvals/{METRIC_ID}/preview", headers=_h(admin_token)).json()
    assert row_preview["eligible"] is False

    draft_preview = client.post(
        f"/api/metric-approvals/{METRIC_ID}/preview",
        json={
            "time_column": "billed_on",
            "time_column_cast": "DATE",
            "required_predicates": ["status = 'active'"],
            "dimensions": ["country"],
            "grains": ["day"],
        },
        headers=_h(admin_token),
    ).json()
    assert draft_preview["eligible"] is True
    assert draft_preview["contract"]["time_column"] == "billed_on"
    assert draft_preview["contract"]["grains"] == ["day"]
    assert not any("grains is empty" in w for w in draft_preview["warnings"])


def _mirrored_document(aggregate: str) -> dict:
    return {
        "semantic_model": [
            {
                "name": "retail",
                "datasets": [{"name": "arr_subs", "source": "db.RAW.SUBS", "fields": []}],
                "metrics": [
                    {
                        "name": "arr",
                        "expression": {"dialects": [{"dialect": "ANSI_SQL", "expression": aggregate}]},
                        "custom_extensions": [{"vendor_name": "AGNES", "data": json.dumps({"dataset": "db.RAW.SUBS"})}],
                    }
                ],
            }
        ]
    }


def test_approval_survives_reprojecting_the_same_document_and_lapses_on_change(approvals_env):
    from src.repositories import profile_repo, table_registry_repo
    from src.semantic.projection import project_document

    client, admin_token, _ = approvals_env
    table_registry_repo().register(
        id="arr_tbl", name="arr_subs", source_type="local", query_mode="local", bucket="RAW", source_table="SUBS"
    )
    profile_repo().save(
        "arr_tbl",
        {"columns": [{"name": n} for n in ("amount", "status", "billed_on", "country")]},
    )
    mirrored_id = "git/repo-a/retail/arr"
    project_document(_mirrored_document("SUM(amount)"), source="git", source_ref="repo-a")
    owner = client.put(
        f"/api/admin/metric-owners/{mirrored_id}", json={"owner": "admin@test.com"}, headers=_h(admin_token)
    )
    assert owner.status_code == 200
    contract = {
        "table": "arr_tbl",
        "aggregate": "SUM(amount)",
        "required_predicates": [],
        "time_column": "billed_on",
        "timezone": "UTC",
        "dimensions": ["country"],
        "grains": ["day"],
    }
    preview = client.get(f"/api/metric-approvals/{mirrored_id}/preview", headers=_h(admin_token)).json()
    approved = client.put(
        f"/api/metric-approvals/{mirrored_id}",
        json={
            "contract": contract,
            "max_age_s": 3600,
            "expected_definition_hash": preview["metric_definition_hash"],
        },
        headers=_h(admin_token),
    )
    assert approved.status_code == 200, approved.text

    def approval_block() -> dict:
        return client.get(f"/api/metrics/{mirrored_id}", headers=_h(admin_token)).json()["approval"]

    before = approval_block()
    assert before["state"] == "approved"

    project_document(_mirrored_document("SUM(amount)"), source="git", source_ref="repo-a")
    assert approval_block() == before

    project_document(_mirrored_document("SUM(amount * 2)"), source="git", source_ref="repo-a")
    lapsed = approval_block()
    assert lapsed["state"] == "lapsed"
    assert lapsed["contract"] == before["contract"]


def test_contract_aggregate_must_equal_the_metric_expression(approvals_env):
    client, admin_token, _ = approvals_env
    _assign_owner(client, admin_token)
    response = _approve(client, admin_token, aggregate="COUNT(*)")
    assert response.status_code == 422
    findings = response.json()["detail"]["findings"]
    assert any(f["code"] == "aggregate_mismatch" for f in findings)


def test_deleting_and_recreating_a_metric_drops_its_old_sign_off(approvals_env):
    client, admin_token, _ = approvals_env
    from src.repositories import metric_repo

    _assign_owner(client, admin_token)
    assert _approve(client, admin_token).status_code == 200
    assert client.delete(f"/api/admin/metrics/{METRIC_ID}", headers=_h(admin_token)).status_code == 204
    create_metric(metric_repo())
    shown = client.get(f"/api/metrics/{METRIC_ID}", headers=_h(admin_token)).json()
    assert shown["approval"]["state"] == "none"
    assert shown["approval"]["owner"] is None


def _catalog(client, token, **params):
    response = client.get(
        "/api/metrics", params={"view": "summary", "include": "approval", **params}, headers=_h(token)
    )
    assert response.status_code == 200
    return response.json()


def _ids(payload):
    return {row["id"] for row in payload["metrics"]}


def _untabled(repo):
    return create_metric(
        repo,
        id="ops/tickets",
        name="tickets",
        display_name="Tickets",
        category="ops",
        table_name=None,
        expression=None,
    )


def test_catalog_summary_filters_and_attention_preset(approvals_env):
    client, admin_token, _ = approvals_env
    from src.repositories import metric_repo

    _untabled(metric_repo())
    _assign_owner(client, admin_token)
    payload = _catalog(client, admin_token)
    assert _ids(payload) == {METRIC_ID, "ops/tickets"}
    row = next(r for r in payload["metrics"] if r["id"] == METRIC_ID)
    assert "sql" not in row and row["approval"]["state"] == "none"
    assert row["capabilities"] == {"can_manage": True, "can_assign_owner": True}
    assert _ids(_catalog(client, admin_token, owner="mine")) == {METRIC_ID}
    assert _ids(_catalog(client, admin_token, owner="unassigned")) == {"ops/tickets"}
    assert _ids(_catalog(client, admin_token, q="mrr")) == {METRIC_ID}
    assert _ids(_catalog(client, admin_token, q="revenue/m")) == {METRIC_ID}
    assert _ids(_catalog(client, admin_token, q="OPS")) == {"ops/tickets"}
    reasons = {r["id"]: r["attention_reasons"] for r in payload["metrics"]}
    assert reasons == {METRIC_ID: ["your_approval_needed"], "ops/tickets": ["no_owner"]}
    assert payload["facets"]["model"] == {}
    assert payload["facets"]["no_model"] == {"count": 2}
    assert _ids(_catalog(client, admin_token, no_model="true")) == {METRIC_ID, "ops/tickets"}
    assert _ids(_catalog(client, admin_token, model="direct")) == set()
    assert _ids(_catalog(client, admin_token, domain=["ops", "nope"])) == {"ops/tickets"}
    assert _ids(_catalog(client, admin_token, model="no-such-model")) == set()
    assert _ids(_catalog(client, admin_token, preset="attention")) == {METRIC_ID, "ops/tickets"}
    assert _approve(client, admin_token).status_code == 200
    assert _ids(_catalog(client, admin_token, state="approved")) == {METRIC_ID}
    assert _ids(_catalog(client, admin_token, preset="attention")) == {"ops/tickets"}
    create_metric(metric_repo(), expression="SUM(amount * 2)")
    assert _ids(_catalog(client, admin_token, state="lapsed")) == {METRIC_ID}


def test_catalog_counts_only_readable_metrics_and_non_owners_are_read_only(approvals_env):
    client, admin_token, analyst_token = approvals_env
    from src.repositories import metric_repo

    _untabled(metric_repo())
    _assign_owner(client, admin_token, "analyst@test.com")
    payload = _catalog(client, analyst_token)
    assert _ids(payload) == {"ops/tickets"}
    assert payload["facets"]["domain"] == {"ops": 1}
    assert payload["facets"]["owner"]["all"] == 1
    assert payload["metrics"][0]["capabilities"] == {"can_manage": False, "can_assign_owner": False}
    assert _ids(_catalog(client, analyst_token, owner="mine")) == set()
    assert _ids(_catalog(client, analyst_token, preset="attention")) == set()


def test_duckdb_catalog_answers_with_unavailable_approval(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    from src.repositories import metric_repo

    _untabled(metric_repo())
    payload = _catalog(client, admin_token, owner="mine", preset="attention")
    assert payload["governance"] is False
    assert payload["metrics"][0]["approval"]["state"] == "unavailable"
    assert payload["metrics"][0]["capabilities"] == {"can_manage": False, "can_assign_owner": False}


def test_metric_page_lookup_follows_the_api_readability(approvals_env):
    client, admin_token, analyst_token = approvals_env
    assert client.get(f"/metric-catalog/{METRIC_ID}", headers=_h(admin_token)).status_code == 200
    assert refused_with(client, f"/metric-catalog/{METRIC_ID}", headers=_h(analyst_token)) == 404
    assert refused_with(client, "/metric-catalog/no/such", headers=_h(admin_token)) == 404


def test_refresh_on_open_policy_is_owner_or_admin_only_and_never_touches_the_approval(approvals_env):
    client, admin_token, analyst_token = approvals_env
    _assign_owner(client, admin_token)
    assert _approve(client, admin_token).status_code == 200
    before = client.get(f"/api/metrics/{METRIC_ID}", headers=_h(admin_token)).json()["approval"]
    assert before["refresh_on_open"] is False
    url = f"/api/metric-approvals/{METRIC_ID}/policy"
    body = {"refresh_on_open": True}

    assert client.put(url, json=body, headers=_h(analyst_token)).status_code == 403

    from app.auth.jwt import create_access_token

    sandbox = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat-sandbox"})
    assert client.put(url, json=body, headers=_h(sandbox)).status_code == 403

    enabled = client.put(url, json=body, headers=_h(admin_token))
    assert enabled.status_code == 200
    assert enabled.json()["refresh_on_open"] is True
    after = client.get(f"/api/metrics/{METRIC_ID}", headers=_h(admin_token)).json()["approval"]
    assert after["refresh_on_open"] is True
    assert after["approval_id"] == before["approval_id"]
    assert after["state"] == "approved"
