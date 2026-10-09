from __future__ import annotations

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client

METRIC_ID = "revenue/mrr"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def approvals_env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.auth.jwt import create_access_token
    from src.repositories import metric_repo, table_registry_repo

    table_registry_repo().register(id="subs", name="subs", source_type="local", query_mode="local")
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
    return client.put(f"/api/admin/metrics/{METRIC_ID}/owner", json={"owner": owner}, headers=_h(token))


def _approve(client, token, expected=None, **overrides):
    preview = client.get(f"/api/metrics/{METRIC_ID}/approval/preview", headers=_h(token)).json()
    contract = {**preview["contract"], "grains": ["day", "month"], **overrides}
    body = {
        "contract": contract,
        "max_age_s": 3600,
        "expected_definition_hash": expected or preview["metric_definition_hash"],
    }
    return client.put(f"/api/metrics/{METRIC_ID}/approval", json=body, headers=_h(token))


def test_owner_approves_and_state_follows_the_definition(approvals_env):
    client, admin_token, _ = approvals_env
    assert _assign_owner(client, admin_token).status_code == 200

    preview = client.get(f"/api/metrics/{METRIC_ID}/approval/preview", headers=_h(admin_token)).json()
    assert preview["eligible"] is True
    assert preview["contract"]["table"] == "subs"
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
        f"/api/metrics/{METRIC_ID}/approval/revoke", json={"reason": "wrong"}, headers=_h(admin_token)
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
        f"/api/metrics/{METRIC_ID}/approval",
        json={"contract": {}, "max_age_s": 3600, "expected_definition_hash": "x"},
        headers=_h(analyst_token),
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "approval_forbidden"
    assert (
        client.put(
            f"/api/admin/metrics/{METRIC_ID}/owner", json={"owner": "analyst@test.com"}, headers=_h(analyst_token)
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
        f"/api/admin/metrics/{METRIC_ID}/owner", json={"owner": "admin@test.com"}, headers=_h(admin_token)
    )
    assert response.status_code == 501
    assert response.json()["error"] == "requires_postgres_backend"
