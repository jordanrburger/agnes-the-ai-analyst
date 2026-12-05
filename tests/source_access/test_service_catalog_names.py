from __future__ import annotations

import pytest

from src.source_access.bq_references import RegistryTargets, UnparseableStatement, named_references
from src.source_access.refusals import SourceAccessRefusal
from tests.helpers.bq_references import fake_service_dry_run
from tests.source_access import test_service_bq_references as _refs
from tests.source_access.passthrough_fixture import _auth, passthrough  # noqa: F401
from tests.source_access.test_service_bq_references import (
    PROJECT,
    SVC_REF,
    _FakeQuota,
    _no_service_bigquery,
    _register,
)

mixed = _refs.mixed
with_passthrough_view = _refs.with_passthrough_view
analyst_with_svc = _refs.analyst_with_svc

HIDDEN_REF = (PROJECT, "fin", "hidden_v")


@pytest.fixture
def renamed_view(with_passthrough_view, monkeypatch):
    _register("bq.fin.hr_view", name="hr_view", bucket="fin", source_table="hidden_v")
    monkeypatch.setattr("src.source_access.modes._default_project", lambda *_a: PROJECT)
    views = {(PROJECT, "fin", "ue_view"), (PROJECT, "ops", "svc_view"), HIDDEN_REF}
    monkeypatch.setattr(
        "connectors.bigquery.access.bq_object_type",
        lambda bq, p, d, t: "VIEW" if (p, d, t) in views else "TABLE",
    )
    fake_service_dry_run(monkeypatch, referenced=[SVC_REF, (PROJECT, "raw", "employees")])
    return with_passthrough_view


def _post(pt, token, sql):
    return pt.client.post("/api/query", json={"sql": sql}, headers=_auth(token))


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `991519178344.fin.hidden_v`",
        "SELECT * FROM `991519178344`.fin.hidden_v",
        "SELECT * FROM `991519178344.fin`.hidden_v",
        "SELECT * FROM `0abc.fin.hidden_v`",
        "SELECT * FROM `-proj.fin.hidden_v`",
        "SELECT * FROM `example.com:991519178344.fin.hidden_v`",
    ],
)
def test_layer_one_refuses_a_project_outside_the_project_id_grammar(sql):
    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `example.com:my-proj.fin.hidden_v`",
        "SELECT * FROM `test-data-prj.fin.hidden_v`",
        "SELECT * FROM `TEST-DATA-PRJ`.fin.hidden_v",
    ],
)
def test_layer_one_keeps_project_ids(sql):
    assert named_references(sql, job_project=PROJECT)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM ops.svc_src AS fin, `fin.hidden_v`",
        "SELECT * FROM ops.svc_src AS fin CROSS JOIN `fin.hidden_v`",
        "SELECT * FROM ops.svc_src AS fin JOIN `fin.hidden_v` USING (id)",
        "FROM ops.svc_src AS fin |> CROSS JOIN `fin.hidden_v`",
        "SELECT * FROM ops.svc_src AS `test-data-prj`, `test-data-prj.fin`.hidden_v",
        "SELECT * FROM ops.svc_src AS fin, fin.hidden_v",
    ],
    ids=["comma", "cross-join", "join-using", "pipe", "project-alias", "unquoted"],
)
def test_layer_one_keeps_a_dotted_name_after_a_matching_alias_as_a_table(sql):
    refs = named_references(sql, job_project=PROJECT)
    assert any(r[1] == "fin" and r[2] == "hidden_v" for r in refs), refs


def test_a_configured_project_number_matches_any_project():
    row = {
        "id": "bq.fin.hr_view",
        "name": "hr_view",
        "source_type": "bigquery",
        "query_mode": "remote",
        "bucket": "fin",
        "source_table": "hidden_v",
    }

    class _All:
        def is_passthrough(self, r):
            return True

        is_protected = is_passthrough

    targets = RegistryTargets.from_rows([row], resolver=_All(), default_project="991519178344")
    assert targets.classify_named([("test-data-prj", "fin", "hidden_v")]).passthrough == ("hr_view",)


@pytest.mark.parametrize(
    "spelling",
    ["`991519178344`.fin.hidden_v", "`991519178344.fin`.hidden_v"],
)
def test_query_refuses_a_project_number_for_an_admin(renamed_view, spelling):
    r = _post(renamed_view, renamed_view.token, f"SELECT * FROM svc CROSS JOIN {spelling}")

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    _no_service_bigquery(renamed_view)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc AS fin, `fin.hidden_v`",
        "SELECT * FROM svc AS fin CROSS JOIN `fin.hidden_v`",
        "SELECT * FROM svc AS fin JOIN `fin.hidden_v` USING (id)",
    ],
)
def test_query_refuses_an_alias_shadowed_passthrough_view_for_an_admin(renamed_view, sql):
    r = _post(renamed_view, renamed_view.token, sql)

    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "mixed_enforcement_unsupported"
    assert r.json()["detail"]["passthrough_tables"] == ["hr_view"]
    _no_service_bigquery(renamed_view)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc CROSS JOIN `991519178344`.fin.hidden_v",
        "SELECT * FROM svc CROSS JOIN `991519178344.fin`.hidden_v",
        "SELECT * FROM svc AS fin, `fin.hidden_v`",
        "SELECT * FROM svc AS fin CROSS JOIN `fin.hidden_v`",
        "SELECT * FROM svc AS fin JOIN `fin.hidden_v` USING (id)",
        "SELECT * FROM svc CROSS JOIN fin.hidden_v",
        "SELECT * FROM svc CROSS JOIN raw.employees",
        "SELECT * FROM svc, raw . employees",
        "SELECT * FROM svc, raw/* x */.employees",
        "SELECT * FROM svc AS fin, fin.hidden_v",
        "SELECT * FROM svc WHERE id IN (SELECT id FROM fin.hidden_v)",
        "SELECT * FROM svc WHERE EXISTS (FROM fin.hidden_v)",
        "SELECT ARRAY(SELECT AS STRUCT * FROM fin.hidden_v) FROM svc",
        "SELECT * FROM svc JOIN (fin.hidden_v) USING (id)",
        "SELECT * FROM svc JOIN svc AS b ON svc.id = b.id, fin.hidden_v",
        "SELECT * FROM svc |> JOIN fin.hidden_v USING (id)",
        "SELECT * FROM svc |> UNION ALL (FROM fin.hidden_v)",
        "SELECT * FROM svc CROSS JOIN test-data-prj.fin.hidden_v",
        'SELECT * FROM svc CROSS JOIN "fin"."hidden_v"',
        "SELECT * FROM svc CROSS JOIN bq.fin.hidden_v",
        "SELECT * FROM svc CROSS JOIN ML.PREDICT(MODEL fin.m, TABLE fin.hidden_v)",
        "SELECT `svc`.id FROM svc",
        "SELECT * FROM svc WHERE `a b` = 1",
        "SELECT `id` FROM svc, `fin.hidden_v`",
        "SELECT * FROM svc CROSS JOIN `hidden_v`",
        "SELECT * FROM svc CROSS JOIN fin.`hidden_v`",
        "SELECT * FROM svc WHERE note = 'unterminated",
    ],
)
def test_query_accepts_only_catalog_names_from_an_analyst(renamed_view, analyst_with_svc, sql):
    r = _post(renamed_view, analyst_with_svc, sql)

    assert r.status_code in (400, 403), r.text
    _no_service_bigquery(renamed_view)


def test_the_catalog_names_refusal_says_what_to_use(renamed_view, analyst_with_svc, monkeypatch):
    r = _post(renamed_view, analyst_with_svc, "SELECT * FROM svc CROSS JOIN raw.employees")

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "passthrough_path_unsupported"
    assert "catalog name" in detail["hint"]
    assert "catalog_names" not in detail

    from src.source_access.catalog_names import assert_catalog_names_only

    from connectors.bigquery.access import BqProjects

    analyst = {"id": "analyst1", "email": "analyst@test.com"}

    def suggested(sql, billing="test-data-prj"):
        projects = BqProjects(billing=billing, data="test-data-prj")
        monkeypatch.setattr("connectors.bigquery.access.bigquery_projects", lambda: projects)
        with pytest.raises(SourceAccessRefusal) as exc:
            assert_catalog_names_only(analyst, sql, admin=False)
        return exc.value.to_detail().get("catalog_names")

    for spelling in ("ops.svc_src", "`test-data-prj.ops.svc_src`", "`test-data-prj`.ops.svc_src"):
        assert suggested(f"SELECT * FROM {spelling} CROSS JOIN fin.hidden_v") == {spelling.replace("`", ""): "svc"}
    assert suggested("SELECT * FROM ops.SVC_SRC") is None
    assert suggested("SELECT * FROM ops.svc_src", billing="billing-prj") is None
    assert suggested("SELECT * FROM `test-data-prj.ops.svc_src`", billing="billing-prj") == {
        "test-data-prj.ops.svc_src": "svc"
    }


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc CROSS JOIN fin.hidden_v",
        "SELECT * FROM svc CROSS JOIN bq.fin.hidden_v",
        "SELECT * FROM svc CROSS JOIN `test-data-prj.fin.hidden_v`",
        "SELECT * FROM svc CROSS JOIN `test-data-prj`.fin.hidden_v",
    ],
)
def test_an_analyst_refusal_says_what_to_use_and_never_names_an_ungranted_table(renamed_view, analyst_with_svc, sql):
    r = _post(renamed_view, analyst_with_svc, sql)

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "passthrough_path_unsupported"
    assert "catalog name" in detail["hint"]
    assert "hr_view" not in r.text.replace(sql, "")
    _no_service_bigquery(renamed_view)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc",
        "SELECT svc.id FROM svc",
        "SELECT t.id, u.id FROM svc AS t JOIN svc AS u ON t.id = u.id",
        "SELECT * FROM (SELECT * FROM svc) AS s",
        "WITH a AS (SELECT * FROM svc) SELECT a.id FROM a",
        "SELECT EXTRACT(YEAR FROM t.created_at) FROM svc AS t",
        "SELECT * FROM svc WHERE note = '`fin.hidden_v` FROM fin.hidden_v'",
        "SELECT * FROM svc -- FROM `fin.hidden_v`\n",
        "SELECT * FROM svc WHERE a IS DISTINCT FROM svc.b",
        "SELECT * FROM svc AS t, UNNEST(t.tags) AS tag",
        "SELECT SAFE.PARSE_DATE('%Y', t.y) FROM svc AS t",
        "SELECT SUM(s.`id`) FROM svc AS s",
        "SELECT `id` FROM svc",
        "SELECT id AS `group` FROM svc",
        "SELECT * FROM svc WHERE note = 'x' OR `id` = 1",
    ],
)
def test_query_runs_catalog_names_for_an_analyst(renamed_view, analyst_with_svc, sql):
    r = _post(renamed_view, analyst_with_svc, sql)

    assert r.status_code == 200, r.text


def test_an_admin_keeps_physical_references(renamed_view):
    r = _post(renamed_view, renamed_view.token, "SELECT * FROM svc CROSS JOIN raw.employees")

    assert r.status_code == 200, r.text


def test_an_analyst_keeps_physical_references_without_passthrough(seeded_app, monkeypatch):
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from tests.conftest import grant_table_via_package
    from tests.source_access.test_service_bq_references import _service_bq

    _register("bq.ops.svc", name="svc", bucket="ops", source_table="svc_src")
    conn = get_system_db()
    try:
        grant_table_via_package(conn, "bq.ops.svc", "analyst1", group_name="SvcReaders")
    finally:
        conn.close()
    from src.source_access import catalog_names

    service = _service_bq()
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    calls: list[str] = []
    real = catalog_names.physical_reference

    def _spy(sql, **kwargs):
        calls.append(sql)
        return real(sql, **kwargs)

    monkeypatch.setattr(catalog_names, "physical_reference", _spy)
    token = create_access_token("analyst1", "analyst@test.com")
    seeded_app["client"].post(
        "/api/query", json={"sql": "SELECT * FROM svc CROSS JOIN raw.employees"}, headers=_auth(token)
    )

    assert calls == []


def test_snapshot_from_query_accepts_only_catalog_names_from_an_analyst(renamed_view, analyst_with_svc):
    from app.api.query import run_remote_select_to_arrow
    from src.db import get_system_db

    conn = get_system_db()
    try:
        with pytest.raises((SourceAccessRefusal, Exception)) as exc:
            run_remote_select_to_arrow(
                conn,
                {"id": "analyst1", "email": "analyst@test.com"},
                "SELECT * FROM svc CROSS JOIN raw.employees",
                renamed_view.service,
                _FakeQuota(),
            )
    finally:
        conn.close()
    refusal = exc.value
    reason = getattr(refusal, "reason", None) or (getattr(refusal, "detail", None) or {}).get("reason")
    assert reason == "passthrough_path_unsupported"
    _no_service_bigquery(renamed_view)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `991519178344`.fin.hidden_v",
        "SELECT * FROM `991519178344.fin`.hidden_v",
        "SELECT * FROM `test-data-prj.ops.svc_src` AS fin, `fin.hidden_v`",
        "SELECT * FROM `test-data-prj.ops.svc_src` AS fin CROSS JOIN `fin.hidden_v`",
    ],
)
def test_hybrid_registration_refuses_project_numbers_and_alias_shadowing(renamed_view, sql):
    from src.remote_query import RemoteQueryEngine

    engine = RemoteQueryEngine(renamed_view.analytics, bq_access=renamed_view.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", sql)

    assert exc.value.reason in ("passthrough_path_unsupported", "mixed_enforcement_unsupported")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `991519178344`.fin.hidden_v",
        "SELECT * FROM `991519178344.fin.hidden_v`",
        "SELECT * FROM `test-data-prj.ops.svc_src` AS fin, `fin.hidden_v`",
    ],
)
def test_materialize_refuses_project_numbers_and_alias_shadowing(renamed_view, tmp_path, sql):
    from connectors.bigquery.extractor import materialize_query

    with pytest.raises(SourceAccessRefusal):
        materialize_query(table_id="mat_t", sql=sql, bq=renamed_view.service, output_dir=str(tmp_path))


def test_v2_scan_refuses_a_backtick_name_in_an_analyst_where(renamed_view, analyst_with_svc, monkeypatch):
    from connectors.bigquery.access import get_bq_access

    app = renamed_view.client.app
    app.dependency_overrides[get_bq_access] = lambda: renamed_view.service
    monkeypatch.setattr("app.api.v2_scan._build_quota_tracker", lambda: _FakeQuota(), raising=False)
    monkeypatch.setattr("app.api.v2_scan._resolve_schema", lambda *a, **k: {"id": "INT64"})

    def _no_scan(*a, **k):
        raise AssertionError("the service identity scanned")

    monkeypatch.setattr("app.api.v2_scan._run_bq_scan", _no_scan)
    try:
        r = renamed_view.client.post(
            "/api/v2/scan",
            json={"table_id": "bq.ops.svc", "where": "`ops.svc_src`.id = 1"},
            headers=_auth(analyst_with_svc),
        )
    finally:
        app.dependency_overrides.pop(get_bq_access, None)

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"


def test_a_cte_name_hides_a_table_only_inside_the_query_that_defines_it():
    sql = "SELECT * FROM (WITH hidden_v AS (SELECT 1 AS x) SELECT * FROM hidden_v) AS a, hidden_v"

    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT)
    assert named_references("WITH hidden_v AS (SELECT 1) SELECT * FROM hidden_v", job_project=PROJECT) == ()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM (SELECT * FROM fin.ue)",
        "SELECT * FROM svc JOIN (SELECT * FROM fin.ue) USING (id)",
        "SELECT * FROM (SELECT * EXCEPT (a) FROM fin.ue)",
        "SELECT * FROM ((SELECT * FROM fin.ue))",
    ],
)
def test_the_lexical_gate_reads_a_derived_table_after_from_or_join(sql):
    from src.source_access.catalog_names import physical_reference, table_position_names

    assert ["fin", "ue"] in table_position_names(sql)
    assert physical_reference(sql) == "a BigQuery path"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1 FROM svc WHERE id IN ((SELECT 1) UNION ALL FROM fin.ue)",
        "SELECT 1 FROM svc WHERE EXISTS(((SELECT 1)) EXCEPT DISTINCT FROM fin.ue)",
    ],
)
def test_the_lexical_gate_reads_a_from_first_operand_after_a_parenthesised_query(sql):
    from src.source_access.catalog_names import physical_reference, table_position_names

    assert ["fin", "ue"] in table_position_names(sql)
    assert physical_reference(sql) == "a BigQuery path"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT EXTRACT(DAY FROM ts) FROM svc",
        "SELECT * FROM UNNEST([1, 2]) AS n",
        "SELECT * FROM (svc)",
        "SELECT COUNT(*) FROM svc WHERE (a) IS NOT DISTINCT FROM (b)",
        "SELECT * FROM (SELECT * FROM svc)",
    ],
)
def test_the_lexical_gate_keeps_function_from_and_catalog_names(sql):
    from src.source_access.catalog_names import physical_reference

    assert physical_reference(sql, catalog_names=["svc"]) is None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SUM(r.`orders`) FROM t AS r",
        "SELECT `orders` FROM t",
        "SELECT x AS `group` FROM t",
        "SELECT * FROM `orders`",
        "SELECT * FROM `t` AS `select`",
    ],
)
def test_the_lexical_gate_allows_a_plain_quoted_identifier_that_is_no_qualifier(sql):
    from src.source_access.catalog_names import physical_reference

    assert physical_reference(sql, catalog_names=["t", "orders"]) is None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `my-project.ds.t`",
        "SELECT * FROM `ds.t`",
        "SELECT * FROM `my-project`.ds.t",
        "SELECT * FROM `ds`.`t`",
        "SELECT * FROM `ds` . t",
        "SELECT * FROM `ds`/* c */.t",
        "SELECT * FROM ds.`t`",
        "SELECT * FROM t, ds.`t`",
        "SELECT `t`.col FROM t",
        "SELECT * FROM `a b`",
        "SELECT * FROM `my-project`",
        "SELECT * FROM `123`",
        "SELECT * FROM `a\\b`",
        "SELECT * FROM `a\\`b`",
        "SELECT * FROM ``",
        "SELECT * FROM `orders",
        "SELECT `orders` FROM `ds.t`",
        "SELECT `ds.t`.col, `orders` FROM t",
        "SELECT `orders` FROM t, `ds`.t",
    ],
)
def test_the_lexical_gate_refuses_a_quoted_name_that_could_be_a_path(sql):
    from src.source_access.catalog_names import physical_reference

    assert physical_reference(sql, catalog_names=["t", "orders"]) is not None


def test_a_plain_quoted_table_is_the_same_single_part_name_as_the_unquoted_one():
    from src.source_access.catalog_names import table_position_names

    quoted = table_position_names("SELECT * FROM `orders`")
    assert quoted == table_position_names("SELECT * FROM orders") == [["orders"]]
    assert table_position_names("SELECT * FROM `where` AS w, ds.t") == [["where"], ["ds", "t"]]


def test_table_position_entries_point_at_each_reference():
    from src.source_access.catalog_names import table_position_entries
    from src.sql_masking import mask_engine_sql

    sql = "select a from juno j join orders o on j.id = o.id where x in (select 1 from `p.d.t` where y = 'from z')"
    masked = mask_engine_sql(sql, dialect="bigquery", mask_identifiers=False)
    entries = table_position_entries(sql)
    assert entries
    for offset, end, parts in entries:
        assert masked[offset:].lstrip("`").startswith(parts[0])
        assert masked[offset:end].rstrip("`").endswith(parts[-1])


ANALYST = {"id": "analyst1", "email": "analyst@test.com"}
PATH = "`test-data-prj.ops.svc_src`"


def _rewritten(sql, *, admin=False):
    from src.source_access.catalog_names import rewrite_registered_paths

    return rewrite_registered_paths(ANALYST, sql, is_admin=lambda: admin)


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        (f"SELECT * FROM {PATH}", "SELECT * FROM svc AS svc_src"),
        ("SELECT * FROM test-data-prj.ops.svc_src", "SELECT * FROM svc AS svc_src"),
        ("SELECT * FROM `test-data-prj`.ops.svc_src WHERE id = 1", "SELECT * FROM svc AS svc_src WHERE id = 1"),
        ("SELECT svc_src.id FROM test-data-prj.ops.svc_src", "SELECT svc_src.id FROM svc AS svc_src"),
        (f"SELECT svc_src FROM {PATH}", "SELECT svc_src FROM svc AS svc_src"),
        (f"SELECT t.id FROM {PATH} t WHERE t.id = 1", "SELECT t.id FROM svc t WHERE t.id = 1"),
        (f"SELECT id FROM {PATH} GROUP BY id", "SELECT id FROM svc AS svc_src GROUP BY id"),
        (f"SELECT * FROM {PATH} pivot WHERE pivot.id = 1", "SELECT * FROM svc pivot WHERE pivot.id = 1"),
        (
            f"SELECT svc_src.id FROM {PATH} PIVOT (SUM(x) FOR y IN ('a'))",
            "SELECT svc_src.id FROM svc AS svc_src PIVOT (SUM(x) FOR y IN ('a'))",
        ),
        (
            f"SELECT svc_src.id FROM {PATH} MATCH_RECOGNIZE (ORDER BY id PATTERN (a) DEFINE a AS true)",
            "SELECT svc_src.id FROM svc AS svc_src MATCH_RECOGNIZE (ORDER BY id PATTERN (a) DEFINE a AS true)",
        ),
        (f"SELECT * FROM (SELECT * FROM {PATH}) AS s", "SELECT * FROM (SELECT * FROM svc AS svc_src) AS s"),
        (f"(SELECT id FROM {PATH}) UNION ALL (SELECT 1)", "(SELECT id FROM svc AS svc_src) UNION ALL (SELECT 1)"),
        (
            f"SELECT * FROM {PATH} -- FROM fin.hidden_v\nJOIN {PATH} AS b USING (id)",
            "SELECT * FROM svc AS svc_src -- FROM fin.hidden_v\nJOIN svc AS b USING (id)",
        ),
    ],
)
def test_a_path_to_a_readable_registered_table_becomes_its_catalog_name(renamed_view, analyst_with_svc, sql, expected):
    rewritten, names = _rewritten(sql)

    assert rewritten == expected
    assert names == {"test-data-prj.ops.svc_src": "svc"}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc",
        "SELECT * FROM ops.svc_src",
        "SELECT o.id FROM main.svc_src AS o",
        "SELECT * FROM svc AS ops, ops.svc_src",
        "SELECT * FROM `test-data-prj.fin.hidden_v`",
        f"SELECT * FROM {PATH} CROSS JOIN `test-data-prj.fin.hidden_v`",
        f"SELECT * FROM {PATH} CROSS JOIN `test-data-prj.raw.employees`",
        f"SELECT * FROM {PATH} CROSS JOIN ops.svc_src",
        "SELECT * FROM `test-data-prj.ops.SVC_SRC`",
        "SELECT * FROM `test-data-prj.ops.svc_*`",
        "SELECT * FROM `test-data-prj.ops.svc_src$20260101`",
        "SELECT * FROM `test-data-prj.ops. svc_src`",
        "SELECT * FROM test-data-prj.ops/**/.svc_src",
        "SELECT * FROM bq.ops.svc_src",
        f"SELECT `svc_src`.id FROM {PATH}",
        f"SELECT * FROM {PATH} WHERE note = 'unterminated",
        f"SELECT * FROM {PATH})",
        f"WITH svc AS (SELECT 1 AS id) SELECT * FROM {PATH}",
        f"WITH `svc` AS (SELECT 1 AS id) SELECT * FROM {PATH}",
        f"SELECT * FROM (SELECT 1 AS id) AS svc, {PATH}",
        f"SELECT * FROM {PATH} AS t JOIN svc AS u ON t.id = u.id",
        f"SELECT * FROM APPENDS(TABLE {PATH}, NULL, NULL)",
        f"DELETE FROM {PATH} WHERE true",
    ],
)
def test_a_statement_is_left_untouched_unless_every_path_can_be_rewritten(renamed_view, analyst_with_svc, sql):
    assert _rewritten(sql) == (sql, {})


@pytest.mark.parametrize(
    ("table", "following", "expected"),
    [
        ("orders_src", "", " AS orders_src"),
        ("orders_src", " WHERE id = 1", " AS orders_src"),
        ("orders_src", " o WHERE o.id = 1", ""),
        ("orders", "", ""),
        ("group", " GROUP BY id", ""),
        ("graph_table", " WHERE id = 1", ""),
        ("user", "", " AS user"),
        ("grant", "", " AS grant"),
        ("offset", "", None),
        ("lambda", "", None),
        ("offset", " AS o", ""),
    ],
)
def test_the_tables_own_name_is_kept_as_alias_unless_it_is_reserved(table, following, expected):
    from src.source_access.catalog_names import _implicit_alias

    assert _implicit_alias(f"SELECT * FROM x{following}", len("SELECT * FROM x"), "orders", table) == expected


def test_a_reserved_table_name_is_judged_by_each_engine_through_the_rewrite(
    renamed_view, analyst_with_svc, monkeypatch
):
    _register("bq.ops.user", name="account_users", bucket="ops", source_table="user", connection_id="bq-service")
    _register("bq.ops.lambda", name="functions", bucket="ops", source_table="lambda", connection_id="bq-service")
    monkeypatch.setattr("src.rbac.can_access_table", lambda *_a, **_k: True)
    unreserved, reserved = "SELECT * FROM `test-data-prj.ops.user`", "SELECT * FROM `test-data-prj.ops.lambda`"

    assert _rewritten(unreserved) == (
        "SELECT * FROM account_users AS user",
        {"test-data-prj.ops.user": "account_users"},
    )
    assert _rewritten(reserved) == (reserved, {})


def test_an_admin_statement_is_never_rewritten(renamed_view, analyst_with_svc):
    sql = f"SELECT * FROM {PATH}"

    assert _rewritten(sql, admin=True) == (sql, {})


@pytest.mark.parametrize(
    "other_table",
    [
        {"table_id": "bq.ops.svc_twin", "name": "svc_twin", "bucket": "ops", "source_table": "svc_src"},
        {"table_id": "bq.fin.other", "name": "svc_src", "bucket": "fin", "source_table": "other_src"},
    ],
    ids=["shares_the_location", "has_the_kept_alias_as_its_catalog_name"],
)
def test_a_path_is_not_rewritten_when_another_registered_table_makes_it_ambiguous(
    renamed_view, analyst_with_svc, other_table
):
    row = dict(other_table)
    _register(row.pop("table_id"), connection_id="bq-service", **row)
    sql = f"SELECT * FROM {PATH}"

    assert _rewritten(sql) == (sql, {})


def test_nothing_is_rewritten_without_a_passthrough_table(renamed_view, analyst_with_svc, monkeypatch):
    monkeypatch.setattr("src.source_access.bq_references.gate_active", lambda *_a: False)
    sql = f"SELECT * FROM {PATH}"

    assert _rewritten(sql) == (sql, {})


@pytest.mark.parametrize(
    "sql", ["SELECT t.id FROM svc AS t WHERE t.note = 'a.b.c'", "SELECT o.id FROM main.orders AS o"]
)
def test_a_statement_without_a_three_part_path_reads_neither_the_registry_nor_the_snapshot(monkeypatch, sql):
    from src.source_access import catalog_names

    def _unexpected(*_a, **_k):
        raise AssertionError("no lookup is expected for a statement that names no three-part path")

    monkeypatch.setattr("src.source_access.bq_references.gate_active", _unexpected)
    monkeypatch.setattr(catalog_names, "_registered_locations", _unexpected)

    assert catalog_names.rewrite_registered_paths(ANALYST, sql, is_admin=_unexpected) == (sql, {})


@pytest.mark.parametrize(
    "sql",
    [
        f"SELECT * FROM {PATH}",
        "SELECT svc_src.id FROM test-data-prj.ops.svc_src",
        f"SELECT t.id FROM {PATH} AS t WHERE t.id = 1",
    ],
)
def test_query_runs_a_path_to_a_readable_registered_table_for_an_analyst(renamed_view, analyst_with_svc, sql):
    r = _post(renamed_view, analyst_with_svc, sql)

    assert r.status_code == 200, r.text


def test_the_query_audit_row_names_the_rule_that_fired_and_counts_rewritten_paths(
    renamed_view, analyst_with_svc, monkeypatch
):
    audits: list[dict] = []

    class _Audit:
        def log(self, **kw):
            audits.append(kw)

    monkeypatch.setattr("app.api.query.audit_repo", lambda: _Audit())

    refused = _post(renamed_view, analyst_with_svc, "SELECT * FROM svc CROSS JOIN raw.employees")
    ran = _post(renamed_view, analyst_with_svc, f"SELECT * FROM {PATH}")

    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["variant"] == "catalog_names"
    assert ran.status_code == 200, ran.text
    by_result = {a["result"]: a["params"] for a in audits if a.get("action") == "query.remote"}
    assert by_result["error.403"]["variant"] == "catalog_names"
    assert "credential" not in by_result["error.403"]
    assert by_result["success"]["rewritten_paths"] == 1
    assert "credential" not in by_result["success"]


def test_a_refused_path_to_a_table_in_a_package_the_caller_can_add_says_how_to_add_it(
    renamed_view, analyst_with_svc, monkeypatch
):
    import json

    from src.db import get_system_db
    from src.mcp_tooling import TOOL_ERROR_LIMIT
    from tests.conftest import grant_table_via_package

    monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "0")
    monkeypatch.delenv("AGNES_INSTANCE_EXPERIENCE", raising=False)
    _register("bq.ops.extra", name="extra", bucket="ops", source_table="extra_src", connection_id="bq-service")
    _register("bq.ops.more", name="more", bucket="ops", source_table="more_src", connection_id="bq-service")
    conn = get_system_db()
    try:
        extra_pkg = grant_table_via_package(
            conn, "bq.ops.extra", "analyst1", group_name="ExtraReaders", requirement="available"
        )
        more_pkg = grant_table_via_package(
            conn, "bq.ops.more", "analyst1", group_name="MoreReaders", requirement="available"
        )
    finally:
        conn.close()

    r = _post(
        renamed_view,
        analyst_with_svc,
        "SELECT * FROM `test-data-prj.ops.extra_src` JOIN `test-data-prj.ops.more_src` USING (id) "
        "CROSS JOIN `test-data-prj.ops.svc_src` CROSS JOIN fin.hidden_v",
    )

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["variant"] == "catalog_names"
    assert detail["addable_packages"]["test-data-prj.ops.extra_src"]["catalog_name"] == "extra"
    [package] = detail["addable_packages"]["test-data-prj.ops.more_src"]["packages"]
    assert package["id"] == more_pkg
    shown_to_an_mcp_caller = json.dumps(detail, ensure_ascii=False)[:TOOL_ERROR_LIMIT]
    assert extra_pkg in shown_to_an_mcp_caller
    assert more_pkg in shown_to_an_mcp_caller
    assert detail["catalog_names"] == {"test-data-prj.ops.svc_src": "svc"}
    assert "test-data-prj.ops.svc_src -> svc" in shown_to_an_mcp_caller
    assert "hr_view" not in r.text
