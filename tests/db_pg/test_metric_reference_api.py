from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.metric_governance_helpers import enable_metric_governance
from tests.db_pg.test_metric_approvals_api import METRIC_ID, _approve, _assign_owner, create_metric

REFERENCE_SQL = "SELECT 100 AS value FROM (SELECT 0 AS x) t WHERE x = $n"
PERIOD = {"from": "2026-01-01", "to": "2026-02-01"}


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def reference_env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    enable_metric_governance(monkeypatch)
    from src.repositories import metric_repo, profile_repo, table_registry_repo

    table_registry_repo().register(id="subs_tbl", name="subs", source_type="local", query_mode="local")
    profile_repo().save("subs_tbl", {"columns": [{"name": n} for n in ("amount", "status", "billed_on", "country")]})
    create_metric(metric_repo())

    import app.api.query as query_module

    real = query_module.run_catalog_query
    state = SimpleNamespace(value=100, before_return=None, metric_runs=0, error=None, truncated=False)

    def fake(sql, *, user, **kwargs):
        if '"subs"' not in sql:
            return real(sql, user=user, **kwargs)
        state.metric_runs += 1
        if state.error:
            raise state.error
        if state.before_return:
            state.before_return()
        return SimpleNamespace(columns=["value"], rows=[[state.value]], truncated=state.truncated)

    monkeypatch.setattr(query_module, "run_catalog_query", fake)
    assert _assign_owner(client, admin_token).status_code == 200
    assert _approve(client, admin_token).status_code == 200
    return client, admin_token, state


def _certified_query(client, token, expected=100):
    query = client.post(
        "/api/certified-queries",
        json={
            "slug": "mrr-reference",
            "title": "MRR reference",
            "question": "What was MRR in January?",
            "sql": REFERENCE_SQL,
            "parameters": [{"name": "n", "type": "int"}],
        },
        headers=_h(token),
    ).json()
    client.put(f"/api/admin/certified-query-owners/{query['id']}", json={"owner": "admin@test.com"}, headers=_h(token))
    certified = client.put(
        f"/api/certified-queries/{query['id']}/certification",
        json={
            "reference_params": {"n": 0},
            "expected_result": {"columns": ["value"], "rows": [[expected]]},
            "expected_definition_hash": query["definition_hash"],
        },
        headers=_h(token),
    )
    assert certified.status_code == 200, certified.text
    return query


def _couple(client, token, slug="mrr-reference"):
    return client.put(
        f"/api/metric-approvals/{METRIC_ID}/reference",
        json={"certified_query_id": slug, "reference_request": PERIOD},
        headers=_h(token),
    )


def _metric(client, token):
    return client.get(f"/api/metrics/{METRIC_ID}", headers=_h(token)).json()


def test_coupling_compares_the_metric_with_the_certified_value(reference_env):
    client, token, state = reference_env
    query = _certified_query(client, token)

    state.value = 90
    mismatch = _couple(client, token)
    assert mismatch.status_code == 422
    detail = mismatch.json()["detail"]
    assert detail["code"] == "reference_mismatch"
    assert detail["diff"]["differences"][0]["actual"] == 90
    assert _metric(client, token)["approval"]["reference"] is None

    state.value = 100
    coupled = _couple(client, token)
    assert coupled.status_code == 200, coupled.text
    block = coupled.json()["reference"]
    assert block["state"] == "ok"
    assert block["certified_query_id"] == query["id"]
    assert block["reference_request"]["to"] == "2026-02-01"
    assert block["last_comparison"]["match"] is True
    assert _metric(client, token)["approval"]["reference"]["state"] == "ok"
    linked = client.get(f"/api/certified-queries/{query['id']}", headers=_h(token)).json()
    assert linked["linked_metric_ids"] == [METRIC_ID]


def test_approving_a_coupled_metric_refuses_a_mismatch_and_records_the_reference(reference_env):
    client, token, state = reference_env
    _certified_query(client, token)
    assert _couple(client, token).status_code == 200
    first_id = _metric(client, token)["approval"]["approval_id"]

    state.value = 99
    refused = _approve(client, token)
    assert refused.status_code == 422
    assert refused.json()["detail"]["code"] == "reference_mismatch"
    assert _metric(client, token)["approval"]["approval_id"] == first_id

    state.value = 100
    approved = _approve(client, token)
    assert approved.status_code == 200
    assert approved.json()["approval_id"] != first_id
    from src.repositories import metric_approvals_repo

    recorded = metric_approvals_repo().get(approved.json()["approval_id"])
    assert recorded["reference_certification_id"]
    assert recorded["reference_request_hash"]


def test_a_certification_revoked_mid_flow_blocks_the_approval(reference_env):
    client, token, state = reference_env
    query = _certified_query(client, token)
    assert _couple(client, token).status_code == 200
    first_id = _metric(client, token)["approval"]["approval_id"]

    def revoke():
        state.before_return = None
        client.post(
            f"/api/certified-queries/{query['id']}/certification/revoke", json={"reason": "x"}, headers=_h(token)
        )

    state.before_return = revoke
    blocked = _approve(client, token)
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "reference_changed"
    assert _metric(client, token)["approval"]["approval_id"] == first_id


def test_the_reference_lapses_with_its_certification_and_can_be_removed(reference_env):
    client, token, _ = reference_env
    query = _certified_query(client, token)
    assert _couple(client, token).status_code == 200
    client.post(f"/api/certified-queries/{query['id']}/certification/revoke", json={"reason": "x"}, headers=_h(token))
    shown = _metric(client, token)["approval"]
    assert shown["state"] == "approved"
    assert shown["reference"]["state"] == "lapsed"
    assert shown["reference"]["reason"] == "certification_revoked"

    assert _approve(client, token).status_code == 409
    cleared = client.delete(f"/api/metric-approvals/{METRIC_ID}/reference", headers=_h(token))
    assert cleared.status_code == 204
    assert _metric(client, token)["approval"]["reference"] is None
    assert _approve(client, token).status_code == 200


def test_only_an_approved_metric_can_be_coupled_and_only_by_its_managers(reference_env):
    client, token, _ = reference_env
    from app.auth.jwt import create_access_token

    _certified_query(client, token)
    analyst = create_access_token("analyst1", "analyst@test.com")
    assert _couple(client, analyst).status_code == 403
    sandbox = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat-sandbox"})
    assert _couple(client, sandbox).status_code == 403
    client.post(f"/api/metric-approvals/{METRIC_ID}/revoke", json={"reason": "x"}, headers=_h(token))
    unapproved = _couple(client, token)
    assert unapproved.status_code == 409
    assert unapproved.json()["detail"]["code"] == "approval_required"


def test_only_the_reference_owner_or_an_admin_sees_values_or_couples(reference_env):
    client, token, state = reference_env
    from app.auth.jwt import create_access_token
    from src.repositories import (
        data_packages_repo,
        resource_grants_repo,
        table_registry_repo,
        user_group_members_repo,
        user_groups_repo,
    )

    group = user_groups_repo().create(name="ref-analysts", created_by="admin1")
    user_group_members_repo().add_member("analyst1", group["id"], source="admin", added_by="admin1")
    package = data_packages_repo().create(
        name="ref pkg", slug="ref-pkg", description=None, icon=None, color=None, created_by="admin1"
    )
    data_packages_repo().add_table(package, table_registry_repo().get_by_name("subs")["id"], added_by="admin1")
    resource_grants_repo().create(group["id"], "data_package", package, assigned_by="admin1", requirement="required")
    analyst = create_access_token("analyst1", "analyst@test.com")
    _certified_query(client, token)
    assert _assign_owner(client, token, "analyst@test.com").status_code == 200

    refused = _couple(client, analyst)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "reference_owner_required"

    assert _couple(client, token).status_code == 200
    state.value = 77
    runs = state.metric_runs
    refused_approval = _approve(client, analyst)
    assert refused_approval.status_code == 403
    assert refused_approval.json()["detail"]["code"] == "reference_owner_required"
    assert "77" not in refused_approval.text
    assert state.metric_runs == runs


def test_recertifying_the_query_and_reapproving_keeps_the_reference_ok(reference_env):
    client, token, _ = reference_env
    query = _certified_query(client, token)
    assert _couple(client, token).status_code == 200
    recertified = client.put(
        f"/api/certified-queries/{query['id']}/certification",
        json={
            "reference_params": {"n": 0},
            "expected_result": {"columns": ["value"], "rows": [[100]]},
            "expected_definition_hash": query["definition_hash"],
        },
        headers=_h(token),
    )
    assert recertified.status_code == 200
    assert _metric(client, token)["approval"]["reference"]["state"] == "lapsed"
    assert _approve(client, token).status_code == 200
    assert _metric(client, token)["approval"]["reference"]["state"] == "ok"


def test_revoking_the_approval_mid_flow_blocks_the_coupling(reference_env):
    client, token, state = reference_env
    _certified_query(client, token)

    def revoke():
        state.before_return = None
        client.post(f"/api/metric-approvals/{METRIC_ID}/revoke", json={"reason": "x"}, headers=_h(token))

    state.before_return = revoke
    blocked = _couple(client, token)
    assert blocked.status_code == 409
    assert blocked.json()["detail"]["code"] == "reference_changed"
    assert _metric(client, token)["approval"]["reference"] is None


def test_a_failing_reference_run_never_leaks_its_error(reference_env):
    client, token, state = reference_env
    _certified_query(client, token)
    assert _couple(client, token).status_code == 200
    state.error = RuntimeError("secret row 424242 is hidden")
    failed = _approve(client, token)
    assert failed.status_code == 422
    assert failed.json()["detail"] == {
        "code": "reference_execution_failed",
        "message": "the reference run failed",
        "category": "other",
    }
    assert "424242" not in failed.text

    state.error = None
    state.truncated = True
    too_large = _approve(client, token)
    assert too_large.status_code == 422
    assert too_large.json()["detail"]["code"] == "result_too_large"


def test_the_coupling_selects_the_query_and_hides_the_request_from_other_viewers(reference_env):
    client, token, _ = reference_env
    query = _certified_query(client, token)
    assert _couple(client, token).status_code == 200
    listed = client.get("/api/certified-queries", params={"metric_id": METRIC_ID}, headers=_h(token)).json()
    assert [q["id"] for q in listed["data"]] == [query["id"]]

    admin_view = _metric(client, token)["approval"]["reference"]
    assert admin_view["reference_request"]["from"] == PERIOD["from"]
    from src.semantic.metric_reference import reference_block

    assert reference_block(METRIC_ID, lambda cert: False)["reference_request"] is None
    assert reference_block(METRIC_ID, lambda cert: False)["state"] == "ok"
