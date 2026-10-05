from __future__ import annotations

from types import SimpleNamespace

import pytest

from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import _auth, _register

PREVIEW_HINT = "preview runs under the service identity; not available in passthrough — run agnes query (or ask in chat) as that user"


class _Mode:
    def __setitem__(self, key, value):
        set_bigquery_connection_mode("passthrough" if value else "service")


@pytest.fixture
def other_paths(seeded_app, monkeypatch):
    def _forbidden(*a, **k):
        raise AssertionError("a service-identity BigQuery path ran in passthrough mode")

    monkeypatch.setattr("src.remote_query.RemoteQueryEngine.register_bq", _forbidden)
    _register("bq.fin.ue", name="ue", source_table="ue")
    state = _Mode()
    state["passthrough"] = True
    return SimpleNamespace(client=seeded_app["client"], token=seeded_app["admin_token"], state=state)


def _assert_unsupported(r, hint_fragment: str) -> None:
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "passthrough_path_unsupported"
    assert detail["connection"] == "bigquery"
    assert hint_fragment in detail["hint"]
    assert "rows" not in r.json()


def test_mcp_query_table_refuses_bigquery_in_passthrough(other_paths, monkeypatch):
    def _no_analytics():
        raise AssertionError("the analytics connection was opened for a refused BigQuery read")

    monkeypatch.setattr("app.api.mcp_per_table.get_analytics_db_readonly", _no_analytics)
    r = other_paths.client.post(
        "/api/mcp/query-table/bq.fin.ue", json={"filter": {}, "limit": 5}, headers=_auth(other_paths.token)
    )

    _assert_unsupported(r, "MCP query tool")


def test_mcp_query_table_bigquery_not_refused_in_service_mode(other_paths):
    other_paths.state["passthrough"] = False
    r = other_paths.client.post(
        "/api/mcp/query-table/bq.fin.ue", json={"filter": {}, "limit": 5}, headers=_auth(other_paths.token)
    )

    assert r.status_code != 403, r.text


def test_hybrid_refuses_bigquery_registration_in_passthrough(other_paths, monkeypatch):
    def _no_analytics():
        raise AssertionError("the analytics connection was opened for a refused hybrid request")

    monkeypatch.setattr("app.api.query_hybrid.get_analytics_db_readonly", _no_analytics)
    r = other_paths.client.post(
        "/api/query/hybrid",
        json={"sql": "SELECT * FROM o", "register_bq": {"o": "SELECT 1 FROM `p.fin.ue`"}},
        headers=_auth(other_paths.token),
    )

    _assert_unsupported(r, "/api/query")


def test_hybrid_allows_a_service_subquery_while_another_table_is_passthrough(other_paths, monkeypatch):
    registered: list[str] = []

    def _register_bq(self, alias, bq_sql, **kwargs):
        registered.append(bq_sql)
        self._conn.execute(f"CREATE OR REPLACE TEMP TABLE {alias} AS SELECT 1 AS n")

    monkeypatch.setattr("src.remote_query.RemoteQueryEngine.register_bq", _register_bq)
    r = other_paths.client.post(
        "/api/query/hybrid",
        json={"sql": "SELECT n FROM o", "register_bq": {"o": "SELECT 1 FROM `p.fin.other`"}},
        headers=_auth(other_paths.token),
    )

    assert r.status_code != 403, r.text
    assert registered == ["SELECT 1 FROM `p.fin.other`"]


def test_hybrid_refuses_when_the_mode_is_unresolvable(other_paths, monkeypatch):
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    def _boom(**_kw):
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(modes, "load_snapshot", _boom)
    r = other_paths.client.post(
        "/api/query/hybrid",
        json={"sql": "SELECT * FROM o", "register_bq": {"o": "SELECT 1 FROM `p.fin.other`"}},
        headers=_auth(other_paths.token),
    )

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["reason"] == "enforcement_unresolvable"
    assert r.headers.get("retry-after") == "5"


def test_hybrid_without_bigquery_registration_still_runs(other_paths):
    r = other_paths.client.post(
        "/api/query/hybrid", json={"sql": "SELECT 42 AS n", "register_bq": {}}, headers=_auth(other_paths.token)
    )

    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    "path, body",
    [
        ("preview", {"sql": "SELECT * FROM ue", "as_groups": ["Everyone"]}),
        ("preview-groups", {"sql": "SELECT * FROM ue"}),
        ("preview-matrix", {"sql": "SELECT * FROM ue"}),
    ],
)
def test_policy_preview_refused_for_bigquery_in_passthrough(other_paths, monkeypatch, path, body):
    def _no_analytics():
        raise AssertionError("the analytics connection was opened for a refused preview")

    monkeypatch.setattr("src.db.get_analytics_db_readonly", _no_analytics)
    r = other_paths.client.post(
        f"/api/admin/registry/bq.fin.ue/policy/{path}", json=body, headers=_auth(other_paths.token)
    )

    _assert_unsupported(r, PREVIEW_HINT)


def test_policy_preview_not_refused_in_service_mode(other_paths):
    other_paths.state["passthrough"] = False
    r = other_paths.client.post(
        "/api/admin/registry/bq.fin.ue/policy/preview",
        json={"sql": "SELECT * FROM ue", "as_groups": ["Everyone"]},
        headers=_auth(other_paths.token),
    )

    assert r.status_code != 403, r.text


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM bigquery_query('p', 'SELECT 1')",
        "SELECT * FROM \"bigquery_query\"('p', 'SELECT 1')",
        "SELECT * FROM bigquery_query/**/('p', 'SELECT 1')",
        "SELECT * FROM bigquery_query -- x\n('p', 'SELECT 1')",
        "SELECT * FROM \"main\".\"bigquery_query\"('p', 'SELECT 1')",
        "SELECT * FROM BIGQUERY_SCAN ('p.d.t')",
        "SELECT * FROM \"bigquery_scan\"('p.d.t')",
        "SELECT * FROM query('SELECT * FROM w' || 'rap')",
        "SELECT * FROM \"query\"('SELECT 1')",
        "SELECT * FROM query/**/('SELECT 1')",
        "SELECT * FROM query_table('w' || 'rap')",
        "SELECT * FROM \"query_table\"/**/('wrap')",
        "SELECT * FROM bigquery_execute('p', 'DROP TABLE d.t')",
        "SELECT * FROM \"BIGQUERY_EXECUTE\" ('p', 'SELECT 1')",
        "SELECT * FROM bigquery_jobs('p')",
        "SELECT * FROM \"bigquery_jobs\"/**/('p')",
    ],
)
def test_hybrid_blocklist_refuses_sql_string_table_functions(sql):
    from src.remote_query import RemoteQueryError, _validate_sql

    with pytest.raises(RemoteQueryError):
        _validate_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT query_id FROM t",
        "SELECT * FROM saved_queries",
        "SELECT 'bigquery_query(' AS s FROM t",
        "SELECT q.query AS text FROM t AS q",
    ],
)
def test_hybrid_blocklist_leaves_lookalikes_alone(sql):
    from src.remote_query import _validate_sql

    _validate_sql(sql)


def test_hybrid_refuses_quoted_bigquery_query_in_service_mode(other_paths):
    other_paths.state["passthrough"] = False
    r = other_paths.client.post(
        "/api/query/hybrid",
        json={"sql": "SELECT * FROM \"bigquery_query\"('p', 'SELECT 1')", "register_bq": {}},
        headers=_auth(other_paths.token),
    )

    assert r.status_code == 400, r.text
    assert "Blocked SQL pattern" in r.text, r.text


def test_shared_refusal_helper(seeded_app):
    from src.source_access.refusals import SourceAccessRefusal, refuse_unsupported_bigquery_path

    set_bigquery_connection_mode("passthrough")
    bq_remote = {"id": "t", "source_type": "bigquery", "query_mode": "remote"}
    with pytest.raises(SourceAccessRefusal) as exc:
        refuse_unsupported_bigquery_path({"id": "u1"}, hint="use /api/query", row=bq_remote)
    assert exc.value.reason == "passthrough_path_unsupported"
    assert exc.value.user_id == "u1"
    assert exc.value.to_detail()["hint"] == "use /api/query"
    with pytest.raises(SourceAccessRefusal):
        refuse_unsupported_bigquery_path(
            {"id": "u1"}, hint="h", row={"id": "m", "source_type": "bigquery", "query_mode": "materialized"}
        )
    refuse_unsupported_bigquery_path({"id": "u1"}, hint="h", row={"source_type": "keboola", "query_mode": "remote"})
    refuse_unsupported_bigquery_path({"id": "u1"}, hint="h", row={**bq_remote, "enforcement_mode": "service"})
    set_bigquery_connection_mode("service")
    refuse_unsupported_bigquery_path({"id": "u1"}, hint="h", row=bq_remote)
    refuse_unsupported_bigquery_path({"id": "u1"}, hint="h", row=None)


def test_per_table_override_decides_mcp_query_table(other_paths):
    from src.source_access.refusals import SourceAccessRefusal, refuse_unsupported_bigquery_path

    other_paths.state["passthrough"] = False
    with pytest.raises(SourceAccessRefusal):
        refuse_unsupported_bigquery_path(
            None,
            hint="h",
            row={"id": "x", "source_type": "bigquery", "query_mode": "remote", "enforcement_mode": "passthrough"},
        )
