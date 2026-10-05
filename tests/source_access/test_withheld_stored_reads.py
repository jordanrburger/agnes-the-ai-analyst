from __future__ import annotations

import os
from pathlib import Path

import duckdb
import pytest

from src.source_access import stored_results
from src.source_access.refusals import SourceAccessRefusal
from tests.source_access import test_stored_service_results as _stored
from tests.source_access.test_query_passthrough import _auth

mixed = _stored.mixed
passthrough = _stored.passthrough
stored = _stored.stored
SERVICE_BASE = _stored.SERVICE_BASE
PASSTHROUGH_BASE = _stored.PASSTHROUGH_BASE

WITHHELD = {"passthrough-base": [SERVICE_BASE, PASSTHROUGH_BASE], "unrecorded": None}


def _write_bigquery_extract(rows=(("service-copy",),)):
    target = Path(os.environ["DATA_DIR"]) / "extracts" / "bigquery"
    target.mkdir(parents=True, exist_ok=True)
    conn = duckdb.connect(str(target / "extract.duckdb"))
    try:
        conn.execute("CREATE OR REPLACE TABLE mat_svc (v VARCHAR)")
        conn.executemany("INSERT INTO mat_svc VALUES (?)", list(rows))
    finally:
        conn.close()


@pytest.mark.parametrize("record", list(WITHHELD.values()), ids=list(WITHHELD))
def test_the_read_posture_protects_a_withheld_materialized_table(stored, record):
    from src.source_access import modes

    stored.records["bq.ops.mat_svc"] = record

    protection = modes.bigquery_read_posture().protection

    assert "mat_svc" in protection.names


def test_the_read_posture_leaves_a_materialized_table_built_from_service_tables(stored):
    from src.source_access import modes

    stored.records["bq.ops.mat_svc"] = [SERVICE_BASE]

    protection = modes.bigquery_read_posture().protection

    assert "mat_svc" not in protection.names


@pytest.mark.parametrize("sql", ["SELECT * FROM bigquery.mat_svc", 'SELECT * FROM "mat_svc"', "SELECT 1 FROM mat_svc"])
def test_the_guard_refuses_a_withheld_materialized_table_with_the_stored_result_hint(stored, sql):
    from src.source_access import modes
    from src.source_access.read_guard import guard_reader

    stored.records["bq.ops.mat_svc"] = [PASSTHROUGH_BASE]
    conn = duckdb.connect(":memory:")
    conn.execute("ATTACH ':memory:' AS bigquery")
    conn.execute("CREATE TABLE bigquery.mat_svc (v VARCHAR)")
    conn.execute("CREATE TABLE mat_svc (v VARCHAR)")
    reader = guard_reader(conn, modes.bigquery_read_posture().protection)

    with pytest.raises(SourceAccessRefusal) as exc:
        reader.execute(sql)

    assert exc.value.reason == "passthrough_path_unsupported"
    assert exc.value.hint == stored_results.STORED_RESULT_FINAL_HINT


def test_the_analytics_reader_refuses_a_withheld_materialized_table(stored):
    from src.db import get_analytics_db_readonly

    stored.records["bq.ops.mat_svc"] = [PASSTHROUGH_BASE]
    _write_bigquery_extract()

    reader = get_analytics_db_readonly()
    try:
        with pytest.raises(SourceAccessRefusal):
            reader.execute("SELECT * FROM bigquery.mat_svc").fetchall()
    finally:
        reader.close()


def test_the_analytics_reader_serves_a_materialized_table_built_from_service_tables(stored):
    from src.db import get_analytics_db_readonly

    stored.records["bq.ops.mat_svc"] = [SERVICE_BASE]
    _write_bigquery_extract()

    reader = get_analytics_db_readonly()
    try:
        assert reader.execute("SELECT * FROM bigquery.mat_svc").fetchall() == [("service-copy",)]
    finally:
        reader.close()


@pytest.mark.parametrize("record", list(WITHHELD.values()), ids=list(WITHHELD))
def test_mcp_query_table_refuses_a_withheld_materialized_table(stored, record):
    stored.records["bq.ops.mat_svc"] = record

    r = stored.client.post("/api/mcp/query-table/bq.ops.mat_svc", json={"limit": 5}, headers=_auth(stored.token))

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "passthrough_path_unsupported"
    assert detail["table"] == "bq.ops.mat_svc"


def test_mcp_query_table_passes_a_materialized_table_built_from_service_tables(stored):
    stored.records["bq.ops.mat_svc"] = [SERVICE_BASE]

    r = stored.client.post("/api/mcp/query-table/bq.ops.mat_svc", json={"limit": 5}, headers=_auth(stored.token))

    assert r.status_code != 403, r.text


def test_hybrid_refuses_reading_a_withheld_materialized_table(stored):
    stored.records["bq.ops.mat_svc"] = [PASSTHROUGH_BASE]
    _write_bigquery_extract()

    r = stored.client.post(
        "/api/query/hybrid", json={"sql": "SELECT * FROM bigquery.mat_svc"}, headers=_auth(stored.token)
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "service-copy" not in r.text


def test_hybrid_reads_a_materialized_table_built_from_service_tables(stored):
    stored.records["bq.ops.mat_svc"] = [SERVICE_BASE]
    _write_bigquery_extract()

    r = stored.client.post(
        "/api/query/hybrid", json={"sql": "SELECT * FROM bigquery.mat_svc"}, headers=_auth(stored.token)
    )

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["service-copy"]]


def _write_bigquery_extract_with_id_relation():
    _write_bigquery_extract()
    conn = duckdb.connect(str(Path(os.environ["DATA_DIR"]) / "extracts" / "bigquery" / "extract.duckdb"))
    try:
        conn.execute("""CREATE OR REPLACE TABLE "bq.ops.mat_svc" AS SELECT 'id-copy' AS v""")
    finally:
        conn.close()


def _hybrid(stored, sql):
    return stored.client.post("/api/query/hybrid", json={"sql": sql}, headers=_auth(stored.token))


@pytest.mark.parametrize("sql", ["SELECT * FROM bigquery.mat_svc", "SELECT * FROM bigquery.main.mat_svc"])
@pytest.mark.parametrize(
    ("record", "readable"),
    [([SERVICE_BASE], True), ([PASSTHROUGH_BASE], False), (None, False)],
    ids=["service-base", "passthrough-base", "unrecorded"],
)
def test_hybrid_reads_a_materialized_table_by_its_catalog_name_only_when_its_lineage_allows(
    stored, record, readable, sql
):
    stored.records["bq.ops.mat_svc"] = record
    _write_bigquery_extract_with_id_relation()

    r = _hybrid(stored, sql)

    if readable:
        assert r.status_code == 200, r.text
        assert r.json()["rows"] == [["service-copy"]]
    else:
        assert r.status_code == 403, r.text
        assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
        assert "service-copy" not in r.text


@pytest.mark.parametrize(
    "sql", ['SELECT * FROM bigquery."bq.ops.mat_svc"', 'SELECT * FROM bigquery.main."bq.ops.mat_svc"']
)
@pytest.mark.parametrize("record", [[SERVICE_BASE], [PASSTHROUGH_BASE]], ids=["service-base", "passthrough-base"])
def test_hybrid_never_reads_a_materialized_table_under_its_registry_id(stored, record, sql):
    stored.records["bq.ops.mat_svc"] = record
    _write_bigquery_extract_with_id_relation()

    r = _hybrid(stored, sql)

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "id-copy" not in r.text


def _policied_withheld_row():
    from src.repositories import table_registry_repo

    return {
        **table_registry_repo().get("bq.ops.mat_svc"),
        "server_only": True,
        "access_policy_sql": "SELECT * FROM mat_svc WHERE v = $user_email",
    }


def test_effective_access_does_not_count_rows_of_a_withheld_materialized_table(stored, monkeypatch):
    from app.api import access

    stored.records["bq.ops.mat_svc"] = [PASSTHROUGH_BASE]

    def _no_count(relation):
        raise AssertionError("counted rows of a withheld stored service result")

    monkeypatch.setattr(access, "_count_through_relation", _no_count)
    monkeypatch.setattr(
        "src.access_policy.policied_relation",
        lambda table_id, principal: type("R", (), {"policied": False, "table_id": table_id, "params": []})(),
    )

    diagnosis = access._table_policy_diagnosis(_policied_withheld_row(), {"id": "u1", "email": "u1@example.com"})

    assert diagnosis["rows_visible"] is None
    assert diagnosis["applies"] is True
    assert "withheld" in diagnosis["note"]


def test_effective_access_counts_rows_of_a_materialized_table_built_from_service_tables(stored, monkeypatch):
    from app.api import access

    stored.records["bq.ops.mat_svc"] = [SERVICE_BASE]
    monkeypatch.setattr(access, "_count_through_relation", lambda relation: 7)
    monkeypatch.setattr(
        "src.access_policy.policied_relation",
        lambda table_id, principal: type("R", (), {"policied": False, "table_id": table_id, "params": []})(),
    )

    diagnosis = access._table_policy_diagnosis(_policied_withheld_row(), {"id": "u1", "email": "u1@example.com"})

    assert diagnosis["rows_visible"] == 7


def test_both_analytics_readers_take_the_withheld_names_from_one_posture(stored):
    from src import ducklake_session
    from src.db import _bigquery_read_posture

    stored.records["bq.ops.mat_svc"] = [PASSTHROUGH_BASE]

    assert ducklake_session._bigquery_read_posture is _bigquery_read_posture
    assert "mat_svc" in _bigquery_read_posture().protection.withheld
