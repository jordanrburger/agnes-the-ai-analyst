from __future__ import annotations

import pytest

from tests.db_pg._parity_sweep_util import build_seeded_client
from tests.metric_governance_helpers import enable_metric_governance

OPEN_SQL = "SELECT x FROM (SELECT 5 AS x UNION ALL SELECT 7 AS x) t WHERE x > $n ORDER BY x"
OPEN_PARAMS = [{"name": "n", "type": "int", "min": 0}]
TABLE_SQL = "SELECT amount FROM subs WHERE amount > $n"


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def cq_env(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    enable_metric_governance(monkeypatch)
    from app.auth.jwt import create_access_token
    from src.repositories import table_registry_repo

    table_registry_repo().register(id="subs_tbl", name="subs", source_type="local", query_mode="local")
    analyst_token = create_access_token("analyst1", "analyst@test.com")
    return client, admin_token, analyst_token


def _create(client, token, slug="big-values", sql=OPEN_SQL, parameters=None):
    return client.post(
        "/api/certified-queries",
        json={
            "slug": slug,
            "title": "Big values",
            "question": "Which values exceed a threshold?",
            "sql": sql,
            "parameters": OPEN_PARAMS if parameters is None else parameters,
        },
        headers=_h(token),
    )


def _certify(client, token, query, rows=None, expected_hash=None, **extra):
    body = {
        "reference_params": {"n": 4},
        "expected_result": {"columns": ["x"], "rows": [[5], [7]] if rows is None else rows},
        "expected_definition_hash": expected_hash or query["definition_hash"],
        **extra,
    }
    return client.put(f"/api/certified-queries/{query['id']}/certification", json=body, headers=_h(token))


def _owned(client, admin_token, owner="admin@test.com"):
    query = _create(client, admin_token).json()
    assigned = client.put(
        f"/api/admin/certified-query-owners/{query['id']}", json={"owner": owner}, headers=_h(admin_token)
    )
    assert assigned.status_code == 200
    return query


def test_owner_certifies_and_the_state_follows_the_definition(cq_env):
    client, admin_token, analyst_token = cq_env
    created = _create(client, admin_token)
    assert created.status_code == 201
    query = created.json()
    assert query["certification"]["state"] == "uncertified"
    assert query["owner"] is None

    assert _certify(client, admin_token, query).status_code == 409

    client.put(
        f"/api/admin/certified-query-owners/{query['id']}", json={"owner": "admin@test.com"}, headers=_h(admin_token)
    )
    certified = _certify(client, admin_token, query)
    assert certified.status_code == 200, certified.text
    body = certified.json()
    assert body["certification"]["state"] == "certified"
    assert body["certification"]["admin_override"] is False
    assert body["reference"]["expected_result"]["rows"] == [[5], [7]]

    changed = client.patch(
        f"/api/certified-queries/{query['id']}",
        json={"sql": OPEN_SQL.replace("x > $n", "x >= $n")},
        headers=_h(admin_token),
    ).json()
    assert changed["definition_hash"] != query["definition_hash"]
    assert changed["certification"]["state"] == "stale"
    assert changed["certification"]["reason"] == "definition_changed"

    again = _certify(client, admin_token, changed, expected_hash=changed["definition_hash"])
    assert again.json()["certification"]["state"] == "certified"

    client.put(
        f"/api/admin/certified-query-owners/{query['id']}", json={"owner": "analyst@test.com"}, headers=_h(admin_token)
    )
    shown = client.get(f"/api/certified-queries/{query['slug']}", headers=_h(admin_token)).json()
    assert shown["certification"]["state"] == "stale"
    assert shown["certification"]["reason"] == "owner_changed"
    assert shown["reference"] is not None
    transferred = client.get(f"/api/certified-queries/{query['slug']}", headers=_h(analyst_token)).json()
    assert transferred["capabilities"]["can_manage"] is True
    assert transferred["reference"] is None


def test_certification_runs_as_the_owner_not_the_admin(cq_env, monkeypatch):
    client, admin_token, _ = cq_env
    query = _owned(client, admin_token, owner="analyst@test.com")
    import app.api.query as query_module

    seen = []
    real = query_module.run_catalog_query

    def spy(sql, *, user, **kwargs):
        seen.append(user["id"])
        return real(sql, user=user, **kwargs)

    monkeypatch.setattr(query_module, "run_catalog_query", spy)
    response = _certify(client, admin_token, query)
    assert response.status_code == 200, response.text
    assert seen == ["analyst1"]
    assert response.json()["certification"]["admin_override"] is True


def test_mismatch_and_execution_failure_are_distinct_refusals(cq_env, monkeypatch):
    client, admin_token, _ = cq_env
    query = _owned(client, admin_token)

    with monkeypatch.context() as environment:
        environment.setenv("AGNES_MAX_QUERY_ROWS", "1")
        capped = _certify(client, admin_token, query)
    assert capped.status_code == 422, capped.text
    assert capped.json()["detail"]["code"] == "result_too_large"
    assert "query.max_rows of 1" in capped.json()["detail"]["message"]

    large = _create(
        client,
        admin_token,
        slug="large-reference-run",
        sql="SELECT range AS x FROM range(1005) WHERE range >= $n ORDER BY x",
    )
    assert large.status_code == 201, large.text
    large_query = large.json()
    assigned = client.put(
        f"/api/admin/certified-query-owners/{large_query['id']}",
        json={"owner": "admin@test.com"},
        headers=_h(admin_token),
    )
    assert assigned.status_code == 200
    with monkeypatch.context() as environment:
        environment.setenv("AGNES_MAX_QUERY_ROWS", "1000")
        tied = _certify(client, admin_token, large_query)
    assert tied.status_code == 422, tied.text
    assert tied.json()["detail"]["code"] == "result_too_large"
    assert "fixed limit of 1,000 rows" in tied.json()["detail"]["message"]

    mismatch = _certify(client, admin_token, query, rows=[[5], [8]])
    assert mismatch.status_code == 422
    detail = mismatch.json()["detail"]
    assert detail["code"] == "reference_mismatch"
    assert detail["diff"]["differences"][0] == {"row": 1, "column": "x", "expected": 8, "actual": 7}

    broken = client.post(
        "/api/certified-queries",
        json={
            "slug": "broken",
            "title": "Broken",
            "question": "Fails at run time",
            "sql": "SELECT CAST('abc' AS INTEGER) AS y FROM (SELECT 0 AS x) t WHERE x = $n",
            "parameters": [{"name": "n", "type": "int"}],
        },
        headers=_h(admin_token),
    ).json()
    client.put(
        f"/api/admin/certified-query-owners/{broken['id']}", json={"owner": "admin@test.com"}, headers=_h(admin_token)
    )
    failed = client.put(
        f"/api/certified-queries/{broken['id']}/certification",
        json={
            "reference_params": {"n": 0},
            "expected_result": {"columns": ["y"], "rows": []},
            "expected_definition_hash": broken["definition_hash"],
        },
        headers=_h(admin_token),
    )
    assert failed.status_code == 422
    assert failed.json()["detail"]["code"] == "reference_execution_failed"


def test_stale_expected_hash_is_a_definition_changed_conflict(cq_env):
    client, admin_token, _ = cq_env
    query = _owned(client, admin_token)
    response = _certify(client, admin_token, query, expected_hash="0" * 64)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "definition_changed"


def test_non_owner_cannot_manage_and_sandbox_credentials_are_refused(cq_env):
    client, admin_token, analyst_token = cq_env
    from app.auth.jwt import create_access_token

    query = _owned(client, admin_token)
    assert _certify(client, analyst_token, query).status_code == 403
    assert (
        client.patch(
            f"/api/certified-queries/{query['id']}", json={"title": "x"}, headers=_h(analyst_token)
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/admin/certified-query-owners/{query['id']}",
            json={"owner": "analyst@test.com"},
            headers=_h(analyst_token),
        ).status_code
        == 403
    )
    sandbox = create_access_token("admin1", "admin@test.com", extra_claims={"scope": "chat-sandbox"})
    assert _certify(client, sandbox, query).status_code == 403
    assert _create(client, sandbox, slug="sandboxed").status_code == 403
    revoke = client.post(
        f"/api/certified-queries/{query['id']}/certification/revoke", json={"reason": "x"}, headers=_h(sandbox)
    )
    assert revoke.status_code == 403


def test_list_hides_queries_on_tables_the_caller_cannot_read(cq_env):
    client, admin_token, analyst_token = cq_env
    hidden = _create(client, admin_token, slug="subs-amounts", sql=TABLE_SQL)
    assert hidden.status_code == 201
    visible = _create(client, admin_token, slug="open-values")
    assert visible.status_code == 201

    admin_slugs = {q["slug"] for q in client.get("/api/certified-queries", headers=_h(admin_token)).json()["data"]}
    assert admin_slugs == {"subs-amounts", "open-values"}
    analyst = client.get("/api/certified-queries", headers=_h(analyst_token)).json()
    assert [q["slug"] for q in analyst["data"]] == ["open-values"]
    first = client.get("/api/certified-queries", params={"limit": 1}, headers=_h(admin_token)).json()
    assert first["has_more"] is True
    second = client.get(
        "/api/certified-queries", params={"limit": 1, "cursor": first["next_cursor"]}, headers=_h(admin_token)
    ).json()
    assert second["has_more"] is False
    assert {first["data"][0]["slug"], second["data"][0]["slug"]} == {"subs-amounts", "open-values"}
    by_text = client.get("/api/certified-queries", params={"q": "OPEN-val"}, headers=_h(admin_token)).json()
    assert [q["slug"] for q in by_text["data"]] == ["open-values"]
    no_metric = client.get("/api/certified-queries", params={"metric_id": "revenue/mrr"}, headers=_h(admin_token))
    assert no_metric.json()["data"] == []
    assert client.get(f"/api/certified-queries/{hidden.json()['id']}", headers=_h(analyst_token)).status_code == 404
    assert client.get("/api/certified-queries/open-values", headers=_h(analyst_token)).status_code == 200

    assert _create(client, analyst_token, slug="analyst-subs", sql=TABLE_SQL).status_code == 403


def test_revoke_and_delete_keep_the_history_but_end_the_certification(cq_env):
    client, admin_token, _ = cq_env
    query = _owned(client, admin_token)
    assert _certify(client, admin_token, query).status_code == 200
    revoked = client.post(
        f"/api/certified-queries/{query['id']}/certification/revoke", json={"reason": "wrong"}, headers=_h(admin_token)
    )
    assert revoked.json()["certification"]["state"] == "uncertified"
    assert (
        client.post(
            f"/api/certified-queries/{query['id']}/certification/revoke",
            json={"reason": "again"},
            headers=_h(admin_token),
        ).status_code
        == 404
    )
    assert client.delete(f"/api/certified-queries/{query['id']}", headers=_h(admin_token)).status_code == 204
    assert client.get(f"/api/certified-queries/{query['id']}", headers=_h(admin_token)).status_code == 404
    assert _create(client, admin_token).status_code == 201


def test_duckdb_backend_answers_typed_501(tmp_path, monkeypatch, pg_engine):
    client, admin_token = build_seeded_client("duckdb", tmp_path, monkeypatch, pg_engine)
    enable_metric_governance(monkeypatch)
    for response in (
        client.get("/api/certified-queries", headers=_h(admin_token)),
        _create(client, admin_token),
        client.post("/api/certified-queries", json={}, headers=_h(admin_token)),
    ):
        assert response.status_code == 501
        assert response.json()["error"] == "requires_postgres_backend"


def test_switch_off_answers_404_feature_disabled(cq_env, monkeypatch):
    client, admin_token, _ = cq_env
    monkeypatch.setattr("app.instance_config.get_metric_governance_enabled", lambda: False)
    for response in (
        client.get("/api/certified-queries", headers=_h(admin_token)),
        client.post("/api/admin/certified-queries/x/check", headers=_h(admin_token)),
        client.put("/api/admin/certified-query-owners/x", json={"owner": "a"}, headers=_h(admin_token)),
    ):
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "feature_disabled"


def test_certifying_a_query_in_use_queues_its_check_and_never_fails_on_the_queue(cq_env, monkeypatch):
    client, admin_token, _ = cq_env
    from src.repositories import certified_queries_repo
    from src.semantic import certified_query_checks as checks

    query = _owned(client, admin_token)
    queued: list[str] = []
    monkeypatch.setattr(checks, "enqueue_check", queued.append)
    assert _certify(client, admin_token, query).status_code == 200
    assert queued == []

    monkeypatch.setattr(type(certified_queries_repo()), "swept_query_ids", lambda _self: [query["id"]])
    assert _certify(client, admin_token, query).status_code == 200
    newest = certified_queries_repo().newest_active_certifications([query["id"]])[query["id"]]
    assert queued == [newest["id"]]

    def broken(_certification_id):
        raise RuntimeError("queue down")

    monkeypatch.setattr(checks, "enqueue_check", broken)
    assert _certify(client, admin_token, query).status_code == 200
