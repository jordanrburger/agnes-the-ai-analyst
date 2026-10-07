from __future__ import annotations

import pytest

from src.source_access import bq_references
from src.source_access.bq_references import RegistryTargets, UnparseableStatement, named_references
from src.source_access.catalog_names import physical_reference
from src.source_access.refusals import SourceAccessRefusal
from tests.source_access import test_service_bq_references as _refs
from tests.source_access import test_service_catalog_names as _names
from tests.source_access.passthrough_fixture import _auth, passthrough  # noqa: F401
from tests.source_access.test_service_bq_references import PROJECT, _no_service_bigquery, _Resolver, _row

mixed = _refs.mixed
with_passthrough_view = _refs.with_passthrough_view
analyst_with_svc = _refs.analyst_with_svc
renamed_view = _names.renamed_view

PIPE_HINT = "pipe syntax is not supported for service-mode bigquery queries on this instance"

ANALYST_PIPE_SPELLINGS = [
    "WITH q AS (SELECT * FROM svc) FROM fin.hidden_v |> SELECT *",
    "WITH q AS (SELECT * FROM svc) FROM q, fin.hidden_v |> SELECT *",
    "SELECT * FROM svc WHERE id IN (WITH q AS (SELECT 1) FROM fin.hidden_v |> SELECT id)",
    "SELECT * FROM svc |> WHERE id > 0",
]

ADMIN_PIPE_SPELLINGS = [
    "WITH q AS (SELECT * FROM svc) FROM `fin.hidden_v` |> SELECT *",
    "WITH q AS (SELECT * FROM svc) FROM fin.hidden_v |> SELECT *",
    "WITH q AS (SELECT 1 AS id) FROM svc |> JOIN fin.hidden_v USING (id) |> SELECT *",
]


def _post(pt, token, sql):
    return pt.client.post("/api/query", json={"sql": sql}, headers=_auth(token))


def _assert_pipe_refusal(r):
    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "passthrough_path_unsupported"
    assert PIPE_HINT in detail["hint"].lower()


@pytest.mark.parametrize("sql", ANALYST_PIPE_SPELLINGS)
def test_query_refuses_pipe_syntax_from_an_analyst(renamed_view, analyst_with_svc, sql):
    r = _post(renamed_view, analyst_with_svc, sql)

    _assert_pipe_refusal(r)
    _no_service_bigquery(renamed_view)


@pytest.mark.parametrize("sql", ADMIN_PIPE_SPELLINGS)
def test_query_refuses_pipe_syntax_from_an_admin(renamed_view, sql):
    r = _post(renamed_view, renamed_view.token, sql)

    _assert_pipe_refusal(r)
    _no_service_bigquery(renamed_view)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM svc WHERE note = 'a |> b'",
        "SELECT * FROM svc -- |> SELECT *\n",
        "SELECT * FROM svc /* |> */",
    ],
)
def test_pipe_characters_inside_literals_and_comments_are_not_pipe_syntax(renamed_view, analyst_with_svc, sql):
    r = _post(renamed_view, analyst_with_svc, sql)

    assert r.status_code == 200, r.text


@pytest.mark.parametrize(
    "sql",
    [
        "WITH q AS (SELECT 1 AS a) FROM `test-data-prj.fin.hidden_v` |> SELECT *",
        "WITH q AS (SELECT 1 AS id) FROM q |> JOIN `test-data-prj.fin.hidden_v` USING (id) |> SELECT *",
        "SELECT * FROM `test-data-prj.ops.svc_src` |> WHERE id > 0",
    ],
)
def test_hybrid_registration_refuses_pipe_syntax(renamed_view, sql):
    from src.remote_query import RemoteQueryEngine

    engine = RemoteQueryEngine(renamed_view.analytics, bq_access=renamed_view.service)

    with pytest.raises(SourceAccessRefusal) as exc:
        engine.register_bq("o", sql)

    assert exc.value.reason == "passthrough_path_unsupported"
    assert PIPE_HINT in exc.value.hint.lower()


@pytest.mark.parametrize(
    "sql",
    [
        "WITH q AS (SELECT 1 AS a) FROM `test-data-prj.fin.hidden_v` |> SELECT *",
        "WITH q AS (SELECT 1 AS a) FROM fin.hidden_v |> AGGREGATE COUNT(*) AS n",
    ],
)
def test_materialize_refuses_pipe_syntax(renamed_view, tmp_path, sql):
    from connectors.bigquery.extractor import materialize_query

    with pytest.raises(SourceAccessRefusal) as exc:
        materialize_query(table_id="mat_t", sql=sql, bq=renamed_view.service, output_dir=str(tmp_path))

    assert PIPE_HINT in exc.value.hint.lower()


def test_pipe_syntax_is_not_refused_without_passthrough(monkeypatch):
    monkeypatch.setattr(bq_references, "gate_active", lambda *_a: False)

    assert bq_references.assert_service_statement(None, _refs._service_bq(), "FROM a.b |> SELECT *") is None


LOST_BY_THE_PIPE_REWRITE = [
    "|> SELECT *",
    "|> EXTEND 1 AS b",
    "|> AGGREGATE COUNT(*) AS n",
    "|> AS t",
    "|> AS t |> WHERE a > 0",
    "|> UNION ALL (SELECT 1)",
    "|> WHERE a > 0 |> SELECT *",
]

HIDDEN_PASSTHROUGH = RegistryTargets.from_rows(
    [_row("bq.fin.hidden", "hidden", "fin", "hidden_v")],
    resolver=_Resolver({"bq.fin.hidden"}),
    default_project=PROJECT,
)


def _layer_one_refuses(sql):
    try:
        named = named_references(sql, job_project=PROJECT)
    except UnparseableStatement:
        return True
    return HIDDEN_PASSTHROUGH.classify_named(named).passthrough == ("hidden",)


@pytest.mark.parametrize("tail", LOST_BY_THE_PIPE_REWRITE)
def test_layer_one_refuses_a_with_pipe_statement_whatever_the_parser_keeps(tail):
    assert _layer_one_refuses(f"WITH q AS (SELECT 1 AS a) FROM fin.hidden_v {tail}")


@pytest.mark.parametrize(
    "sql",
    [
        "WITH q AS (SELECT 1 AS id) FROM q |> JOIN fin.hidden_v USING (id) |> SELECT *",
        "WITH q AS (SELECT 1 AS id) FROM q |> JOIN fin.hidden_v USING (id) |> AS t",
        "WITH t AS (SELECT 1 AS a) FROM fin.hidden_v |> AS t",
        "WITH __tmp1 AS (SELECT 1 AS a) FROM fin.hidden_v |> SELECT *",
        "SELECT * FROM ops.s WHERE a IN (WITH q AS (SELECT 1) FROM fin.hidden_v |> AS t)",
        "SELECT ARRAY(WITH q AS (SELECT 1) FROM fin.hidden_v |> AS t) FROM ops.s",
    ],
)
def test_layer_one_refuses_a_pipe_table_whatever_the_parser_keeps(sql):
    assert _layer_one_refuses(sql)


def test_layer_one_lets_a_pipe_statement_over_service_tables_through():
    assert not _layer_one_refuses("WITH q AS (SELECT 1 AS a) FROM ops.svc_src |> AS t |> WHERE a > 0")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM hidden_v",
        "SELECT * FROM __tmp1",
        "SELECT * FROM ops.svc_src, hidden_v",
        "WITH a AS (SELECT * FROM hidden_v) SELECT * FROM a",
    ],
)
def test_layer_one_refuses_a_one_part_name_that_is_not_a_visible_cte(sql):
    with pytest.raises(UnparseableStatement):
        named_references(sql, job_project=PROJECT)


def test_layer_one_refuses_names_the_parser_synthesized():
    with pytest.raises(UnparseableStatement):
        named_references("FROM fin.hidden_v |> SELECT *", job_project=PROJECT)


@pytest.mark.parametrize(
    "sql, expected",
    [
        ("WITH a AS (SELECT * FROM ops.svc_src) SELECT * FROM a", ((PROJECT, "ops", "svc_src"),)),
        ("SELECT * FROM ops.svc_src AS t, t.tags", ((PROJECT, "ops", "svc_src"), (PROJECT, "t", "tags"))),
        ("SELECT * FROM `fin.ue view`", ((PROJECT, "fin", "ue view"),)),
        ("SELECT * FROM fin.ue_*", ((PROJECT, "fin", "ue_*"),)),
        ("SELECT * FROM `test-data-prj`.fin.`tvf`(1)", ()),
        ("SELECT EXTRACT(YEAR FROM t.d) FROM ops.svc_src AS t", ((PROJECT, "ops", "svc_src"),)),
        (
            "SELECT * FROM ML.PREDICT(MODEL `fin.m`, TABLE fin.ue_src)",
            ((PROJECT, "fin", "m"), (PROJECT, "fin", "ue_src")),
        ),
    ],
)
def test_layer_one_keeps_statements_whose_every_table_it_can_account_for(sql, expected):
    assert set(named_references(sql, job_project=PROJECT)) == set(expected)


def test_a_with_pipe_statement_leaves_its_record_unknown():
    from types import SimpleNamespace

    from src.source_access.bq_references import DryRun

    billing = SimpleNamespace(projects=SimpleNamespace(billing=PROJECT))
    with bq_references.collect_source_bases() as bases:
        bq_references._note_source_bases(
            billing,
            "WITH q AS (SELECT 1 AS a) FROM fin.hidden_v |> SELECT *",
            DryRun(0, ((PROJECT, "raw", "employees"),), "SELECT"),
        )

    assert bases.record() is None


@pytest.mark.parametrize(
    "sql",
    [
        "WITH q AS (SELECT 1 AS a) FROM fin.hidden_v",
        "WITH q AS (SELECT * FROM svc) FROM fin.hidden_v |> SELECT *",
        "WITH q AS (SELECT * FROM svc) FROM q, fin.hidden_v |> SELECT *",
        "SELECT * FROM svc WHERE id IN (WITH q AS (SELECT 1) FROM fin.hidden_v |> SELECT id)",
        "(WITH q AS (SELECT 1) FROM fin.hidden_v)",
        "WITH RECURSIVE q AS (SELECT 1 AS a) FROM fin.hidden_v",
        "SELECT a FROM svc UNION DISTINCT FROM fin.hidden_v",
        "SELECT a FROM svc INTERSECT DISTINCT FROM fin.hidden_v",
        "SELECT ARRAY(WITH q AS (SELECT 1) FROM fin.hidden_v) FROM svc",
    ],
)
def test_the_lexer_reads_every_from_outside_a_function_call_as_a_table_position(sql):
    assert physical_reference(sql, catalog_names=["svc"]) == "a BigQuery path"


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT EXTRACT(YEAR FROM t.created_at) FROM svc AS t",
        "SELECT SUBSTRING(t.note FROM 1 FOR 2) FROM svc AS t",
        "SELECT TRIM(BOTH 'x' FROM t.note) FROM svc AS t",
        "SELECT * FROM svc WHERE a IS DISTINCT FROM svc.b",
        "SELECT * FROM svc WHERE a IS NOT DISTINCT FROM svc.b",
        "WITH q AS (SELECT 1 AS a) SELECT * FROM q, svc",
    ],
)
def test_the_lexer_leaves_from_inside_function_calls_and_distinct_comparisons(sql):
    assert physical_reference(sql, catalog_names=["svc"]) is None


def test_a_comment_naming_a_synthesized_table_does_not_excuse_the_parser_rewrite():
    with pytest.raises(UnparseableStatement):
        named_references("FROM fin.hidden_v |> SELECT * -- __tmp1 __tmp2 __tmp3", job_project=PROJECT)


def test_a_cte_sharing_the_last_part_of_a_dropped_table_does_not_account_for_it(monkeypatch):
    from src.source_access import catalog_names

    monkeypatch.setattr(catalog_names, "table_position_names", lambda sql: [["fin", "hidden_v"]])
    with pytest.raises(UnparseableStatement):
        named_references("WITH hidden_v AS (SELECT 1 AS id) SELECT * FROM hidden_v", job_project=PROJECT)
