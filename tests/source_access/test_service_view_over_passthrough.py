from __future__ import annotations

import pytest

from src.source_access.refusals import SourceAccessRefusal
from tests.helpers.bq_references import fake_service_dry_run
from tests.source_access import test_service_bq_references as _refs
from tests.source_access.passthrough_fixture import _auth, _register, passthrough  # noqa: F401
from tests.source_access.test_service_bq_references import PROJECT, SVC_REF, UE_REF, _FakeQuota

mixed = _refs.mixed
with_passthrough_view = _refs.with_passthrough_view

SVC_VIEW_PATH = f"`{PROJECT}.ops.svc_view`"


def _svc_view_reads(base):
    def _referenced(sql):
        if SVC_VIEW_PATH in sql or "svc_view" in sql:
            return [base]
        return [SVC_REF]

    return _referenced


@pytest.fixture
def svc_view_over_ue(with_passthrough_view, monkeypatch):

    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")
    fake_service_dry_run(monkeypatch, referenced=_svc_view_reads(UE_REF))
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: with_passthrough_view.service)
    return with_passthrough_view


def _assert_refused_before_anything_ran(r, pt):
    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "mixed_enforcement_unsupported"
    assert detail["passthrough_tables"] == ["ue"]
    assert pt.analytics.fetched == []
    assert pt.runner.calls == []


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc_view",
        "SELECT * FROM svc_view -- loc",
        "SELECT * FROM svc_view /* loc */",
        "SELECT * FROM svc_view JOIN loc USING (id)",
        "SELECT * FROM loc WHERE id IN (SELECT id FROM svc_view)",
    ],
)
def test_query_refuses_a_service_view_over_a_passthrough_table_on_every_branch(svc_view_over_ue, sql):
    r = svc_view_over_ue.client.post("/api/query", json={"sql": sql}, headers=_auth(svc_view_over_ue.token))

    _assert_refused_before_anything_ran(r, svc_view_over_ue)


def test_mcp_per_table_refuses_a_service_view_over_a_passthrough_table(svc_view_over_ue, monkeypatch):
    def _no_analytics():
        raise AssertionError("the analytics connection was opened for a refused service view")

    monkeypatch.setattr("app.api.mcp_per_table.get_analytics_db_readonly", _no_analytics)
    r = svc_view_over_ue.client.post(
        "/api/mcp/query-table/bq.ops.svc_view", json={"filter": {}, "limit": 5}, headers=_auth(svc_view_over_ue.token)
    )

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"


def test_hybrid_main_sql_refuses_a_service_view_over_a_passthrough_table(svc_view_over_ue, monkeypatch):
    def _no_analytics():
        raise AssertionError("the analytics connection was opened for a refused hybrid statement")

    monkeypatch.setattr("app.api.query_hybrid.get_analytics_db_readonly", _no_analytics)
    for sql in ("SELECT * FROM svc_view", "SELECT * FROM bq.ops.svc_view"):
        r = svc_view_over_ue.client.post(
            "/api/query/hybrid", json={"sql": sql, "register_bq": {}}, headers=_auth(svc_view_over_ue.token)
        )
        assert r.status_code == 400, r.text
        assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"


def test_snapshot_from_query_refuses_a_service_view_over_a_passthrough_table_off_the_push_down(svc_view_over_ue):
    from app.api.query import run_remote_select_to_arrow
    from src.db import get_system_db

    conn = get_system_db()
    try:
        with pytest.raises(SourceAccessRefusal) as exc:
            run_remote_select_to_arrow(
                conn,
                {"id": "admin1", "email": "admin@test.com"},
                "SELECT * FROM svc_view JOIN loc USING (id)",
                svc_view_over_ue.service,
                _FakeQuota(),
            )
    finally:
        conn.close()

    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert svc_view_over_ue.analytics.fetched == []


def test_a_service_view_over_unregistered_tables_still_runs_off_the_push_down(with_passthrough_view, monkeypatch):

    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")
    fake_service_dry_run(monkeypatch, referenced=_svc_view_reads((PROJECT, "raw", "base_a")))

    r = with_passthrough_view.client.post(
        "/api/query",
        json={"sql": "SELECT * FROM svc_view JOIN loc USING (id)"},
        headers=_auth(with_passthrough_view.token),
    )

    assert r.status_code == 200, r.text
    assert with_passthrough_view.analytics.fetched


def _local_join(pt, sql):
    return pt.client.post("/api/query", json={"sql": sql}, headers=_auth(pt.token))


def test_a_service_table_is_dry_run_on_every_read(with_passthrough_view, monkeypatch):
    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")
    seen = fake_service_dry_run(monkeypatch)

    for _ in range(3):
        r = _local_join(with_passthrough_view, "SELECT * FROM svc JOIN loc USING (id)")
        assert r.status_code == 200, r.text

    assert seen.count(f"SELECT 1 FROM `{PROJECT}.ops.svc_src`") == 3


def test_a_service_base_table_replaced_by_a_view_over_a_passthrough_table_is_refused_on_the_next_read(
    with_passthrough_view, monkeypatch
):
    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")
    behind = {"svc_src": SVC_REF}
    fake_service_dry_run(monkeypatch, referenced=lambda sql: [behind["svc_src"]] if "svc_src" in sql else [SVC_REF])

    assert _local_join(with_passthrough_view, "SELECT * FROM svc JOIN loc USING (id)").status_code == 200
    behind["svc_src"] = UE_REF
    fetched = len(with_passthrough_view.analytics.fetched)
    r = _local_join(with_passthrough_view, "SELECT * FROM svc JOIN loc USING (id)")

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"
    assert len(with_passthrough_view.analytics.fetched) == fetched


def test_a_service_view_is_dry_run_on_every_read(with_passthrough_view, monkeypatch):

    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")
    seen = fake_service_dry_run(monkeypatch, referenced=_svc_view_reads((PROJECT, "raw", "base_a")))

    for _ in range(3):
        r = _local_join(with_passthrough_view, "SELECT * FROM svc_view JOIN loc USING (id)")
        assert r.status_code == 200, r.text

    assert seen.count(f"SELECT 1 FROM {SVC_VIEW_PATH}") == 3


def test_a_service_view_redefined_onto_a_passthrough_table_is_refused_on_the_next_read(
    with_passthrough_view, monkeypatch
):

    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")
    base = {"now": (PROJECT, "raw", "base_a")}
    fake_service_dry_run(monkeypatch, referenced=lambda sql: [base["now"]] if "svc_view" in sql else [SVC_REF])

    assert _local_join(with_passthrough_view, "SELECT * FROM svc_view JOIN loc USING (id)").status_code == 200
    base["now"] = UE_REF
    fetched = len(with_passthrough_view.analytics.fetched)
    r = _local_join(with_passthrough_view, "SELECT * FROM svc_view JOIN loc USING (id)")

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"
    assert len(with_passthrough_view.analytics.fetched) == fetched


def test_a_service_table_whose_bigquery_name_has_a_space_is_admitted(with_passthrough_view, monkeypatch):

    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")
    _refs._register(
        "bq.ops.quarterly",
        name="quarterly",
        bucket="ops",
        source_table="Quarterly Results",
        connection_id="bq-service",
    )
    seen = fake_service_dry_run(monkeypatch)

    r = _local_join(with_passthrough_view, "SELECT * FROM quarterly JOIN loc USING (id)")

    assert r.status_code == 200, r.text
    assert f"SELECT 1 FROM `{PROJECT}.ops.Quarterly Results`" in seen


@pytest.mark.parametrize(
    "bucket, source_table",
    [("ops", "a`b"), ("ops", "a\\b"), ("ops", "a\nb"), ("o ps", "t"), ("o`ps", "t")],
    ids=["backtick", "backslash", "newline", "dataset-space", "dataset-backtick"],
)
def test_a_service_row_target_that_cannot_be_quoted_is_refused(bucket, source_table):
    from types import SimpleNamespace

    from src.source_access.bq_references import _service_row_target

    row = {"id": "bq.ops.x", "source_type": "bigquery", "bucket": bucket, "source_table": source_table}
    bq = SimpleNamespace(projects=SimpleNamespace(data=PROJECT))

    assert _service_row_target(row, PROJECT, bq) is None


def test_a_failed_admission_dry_run_refuses_the_service_view(with_passthrough_view, monkeypatch):
    import src.source_access.bq_references as refs

    _register("kb.loc", name="loc", source_type="keboola", bucket="in", source_table="loc", query_mode="local")

    def _boom(*_a, **_k):
        raise RuntimeError("bigquery is down")

    monkeypatch.setattr(refs, "service_dry_run", _boom)
    r = with_passthrough_view.client.post(
        "/api/query",
        json={"sql": "SELECT * FROM svc_view JOIN loc USING (id)"},
        headers=_auth(with_passthrough_view.token),
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert with_passthrough_view.analytics.fetched == []


def test_a_catalog_sample_of_a_service_view_over_a_passthrough_table_is_refused(svc_view_over_ue, monkeypatch):
    import app.api.v2_sample as sample

    def _no_fetch(*_a, **_k):
        raise AssertionError("the sample ran under the service identity")

    monkeypatch.setattr(sample, "_fetch_bq_sample", _no_fetch)
    overrides = svc_view_over_ue.client.app.dependency_overrides
    overrides[sample.get_bq_access] = lambda: svc_view_over_ue.service
    try:
        r = svc_view_over_ue.client.get("/api/v2/sample/bq.ops.svc_view?n=1", headers=_auth(svc_view_over_ue.token))
    finally:
        overrides.pop(sample.get_bq_access, None)

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"


@pytest.mark.parametrize(
    "sql",
    [
        "WITH x AS (SELECT * FROM svc_view) SELECT * FROM x",
        "SELECT * FROM query_table('svc' || '_view')",
        "SELECT * FROM query('SELECT * FROM ' || 'svc_view')",
        "CREATE TEMP VIEW v AS SELECT * FROM svc_view; SELECT * FROM v",
        "SELECT * FROM (FROM svc_view)",
    ],
)
def test_hybrid_main_sql_refuses_a_service_view_reached_through_an_indirection(svc_view_over_ue, monkeypatch, sql):
    def _no_analytics():
        raise AssertionError("the analytics connection was opened for a refused hybrid statement")

    monkeypatch.setattr("app.api.query_hybrid.get_analytics_db_readonly", _no_analytics)
    r = svc_view_over_ue.client.post(
        "/api/query/hybrid", json={"sql": sql, "register_bq": {}}, headers=_auth(svc_view_over_ue.token)
    )

    assert r.status_code in (400, 403), r.text
    assert r.json()["detail"]["reason"] in ("mixed_enforcement_unsupported", "passthrough_path_unsupported")
