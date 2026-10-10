from __future__ import annotations

import contextlib

import duckdb
import pytest

from src.db import snapshot_local_views
from src.sql_ident import quote_ident
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import _auth
from tests.source_access.test_read_guard import COMMENT_SPLIT_PATHS, UNSERIALIZABLE_SHAPES


def _register_pinned(table_id: str, *, name: str, bucket: str, source_table: str, connection_id: str) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=table_id,
        name=name,
        source_type="bigquery",
        bucket=bucket,
        source_table=source_table,
        query_mode="remote",
        connection_id=connection_id,
    )


def _bigquery_file(tmp_path) -> str:
    path = tmp_path / "bq.duckdb"
    source = duckdb.connect(str(path))
    try:
        source.execute("CREATE SCHEMA fin")
        source.execute("CREATE SCHEMA ops")
        source.execute("CREATE TABLE fin.ue_src AS SELECT 'SERVICE-SECRET' AS secret, 1 AS x")
        source.execute("CREATE TABLE ops.svc_src AS SELECT 'svc-row' AS secret, 1 AS x")
        source.execute("CREATE TABLE ops.other_src AS SELECT 'UNREGISTERED-SECRET' AS secret, 1 AS x")
    finally:
        source.close()
    return str(path)


def _register_materialized(table_id: str, *, name: str, source_query: str) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=table_id,
        name=name,
        source_type="bigquery",
        bucket="ops",
        source_table=name,
        source_query=source_query,
        query_mode="materialized",
        connection_id="bq-mode",
    )


def _bigquery_extract_file(tmp_path) -> str:
    path = tmp_path / "bigquery_extract.duckdb"
    extract = duckdb.connect(str(path))
    try:
        for relation, marker in EXTRACT_RELATIONS.items():
            extract.execute(f"CREATE TABLE {quote_ident(relation)} AS SELECT '{marker}' AS secret, 1 AS x")
    finally:
        extract.close()
    return str(path)


EXTRACT_RELATIONS = {
    "ue": "PT-BY-NAME",
    "bq.fin.ue": "PT-BY-ID",
    "svc": "svc-via-extract",
    "mat_pt": "MAT-BY-NAME",
    "mat_pt_id": "MAT-BY-ID",
    "unreg": "UNREG-ROW",
}


def _mixed_deployment() -> None:
    set_bigquery_connection_mode("service")
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    _register_pinned("bq.fin.ue", name="ue", bucket="fin", source_table="ue_src", connection_id="bq-pt")
    _register_pinned("bq.ops.svc", name="svc", bucket="ops", source_table="svc_src", connection_id="bq-mode")


def _guarded_reader(monkeypatch, attaches: dict[str, str]) -> list[object]:
    from src.source_access import modes
    from src.source_access.read_guard import guard_reader

    opened: list[object] = []

    def _reader():
        conn = duckdb.connect(":memory:")
        for alias, path in attaches.items():
            conn.execute(f"ATTACH '{path}' AS {alias} (READ_ONLY)")
        snapshot_local_views(conn)
        posture = modes.bigquery_read_posture()
        assert posture.service_attach and posture.any_passthrough
        opened.append(conn)
        return guard_reader(conn, posture.protection)

    monkeypatch.setattr("app.api.query_hybrid.get_analytics_db_readonly", _reader)
    return opened


def _close(opened: list[object]) -> None:
    for conn in opened:
        with contextlib.suppress(duckdb.Error):
            conn.close()


@pytest.fixture
def mixed_hybrid(seeded_app, monkeypatch, tmp_path):
    _mixed_deployment()
    opened = _guarded_reader(monkeypatch, {"bq": _bigquery_file(tmp_path)})
    yield seeded_app, opened
    _close(opened)


@pytest.fixture
def mixed_hybrid_extract(seeded_app, monkeypatch, tmp_path):
    from connectors.bigquery.access import BqAccess, BqProjects
    from tests.helpers.bq_references import fake_service_dry_run

    _mixed_deployment()
    _register_materialized("mat_pt_id", name="mat_pt", source_query="SELECT * FROM `test-data-prj.fin.ue_src`")
    opened = _guarded_reader(
        monkeypatch, {"bq": _bigquery_file(tmp_path), "bigquery": _bigquery_extract_file(tmp_path)}
    )
    service = BqAccess(BqProjects(billing="test-data-prj", data="test-data-prj"), client_factory=lambda p: object())
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: service)
    fake_service_dry_run(monkeypatch, referenced=[("test-data-prj", "ops", "svc_src")])
    yield seeded_app, opened
    _close(opened)


def _hybrid(seeded_app, sql):
    return seeded_app["client"].post(
        "/api/query/hybrid", json={"sql": sql, "register_bq": {}}, headers=_auth(seeded_app["admin_token"])
    )


@pytest.mark.parametrize("shape", UNSERIALIZABLE_SHAPES)
@pytest.mark.parametrize("path", COMMENT_SPLIT_PATHS)
def test_hybrid_main_sql_never_returns_a_passthrough_row_through_a_comment_split_path(mixed_hybrid, shape, path):
    seeded_app, opened = mixed_hybrid
    r = _hybrid(seeded_app, shape.format(path=path))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "SERVICE-SECRET" not in r.text
    assert opened == []


def test_hybrid_main_sql_reads_a_comment_split_service_path(mixed_hybrid, monkeypatch):
    from connectors.bigquery.access import BqAccess, BqProjects
    from tests.helpers.bq_references import fake_service_dry_run

    service = BqAccess(BqProjects(billing="test-data-prj", data="test-data-prj"), client_factory=lambda p: object())
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: service)
    seen = fake_service_dry_run(monkeypatch, referenced=[("test-data-prj", "ops", "svc_src")])
    seeded_app, _opened = mixed_hybrid
    r = _hybrid(seeded_app, "SELECT secret FROM bq.ops/**/.svc_src")

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["svc-row"]]
    assert seen == ["SELECT 1 FROM `test-data-prj.ops.svc_src`"]


def test_hybrid_main_sql_refuses_a_pivot_over_a_service_path(mixed_hybrid, monkeypatch):
    from connectors.bigquery.access import BqAccess, BqProjects
    from tests.helpers.bq_references import fake_service_dry_run

    service = BqAccess(BqProjects(billing="test-data-prj", data="test-data-prj"), client_factory=lambda p: object())
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: service)
    fake_service_dry_run(monkeypatch, referenced=[("test-data-prj", "ops", "svc_src")])
    seeded_app, _opened = mixed_hybrid
    r = _hybrid(seeded_app, "SELECT * FROM (PIVOT bq.ops/**/.svc_src ON x USING first(secret))")

    assert r.status_code == 400, r.text
    assert "svc-row" not in r.text


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM bigquery.mat_pt_id",
        "SELECT * FROM bigquery.main.mat_pt_id",
        'SELECT * FROM "bigquery"."main"."MAT_PT_ID"',
        "SELECT * FROM bigquery.mat_pt",
        "SELECT * FROM bigquery.main.mat_pt",
        'SELECT * FROM bigquery."bq.fin.ue"',
        'SELECT * FROM bigquery.main."bq.fin.ue"',
        "SELECT * FROM bigquery.ue",
        "SELECT * FROM bigquery.main.ue",
        "SELECT * FROM bigquery.unreg",
        "SELECT * FROM bigquery.main.unreg",
        "SELECT * FROM bq.unreg",
        "SELECT * FROM bq.svc",
        "SELECT * FROM bq.ops.unreg_view",
    ],
)
def test_hybrid_main_sql_refuses_a_bigquery_extract_relation_that_cannot_be_read_now(mixed_hybrid_extract, sql):
    seeded_app, _opened = mixed_hybrid_extract
    r = _hybrid(seeded_app, sql)

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert not [marker for marker in EXTRACT_RELATIONS.values() if marker in r.text]


@pytest.mark.parametrize("sql", ["SELECT * FROM bigquery.svc", "SELECT * FROM bigquery.main.svc"])
def test_hybrid_main_sql_reads_a_service_table_through_the_bigquery_extract(mixed_hybrid_extract, sql):
    seeded_app, _opened = mixed_hybrid_extract
    r = _hybrid(seeded_app, sql)

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["svc-via-extract", 1]]


OTHER_SRC_ROWS = {
    "label-only": {"bucket": "ops", "source_table": "other_src", "bq_fqn": "test-data-prj.ops.svc_src"},
    "other-project": {"bucket": "ops", "source_table": "other_src", "bq_fqn": "other-prj.ops.other_src"},
    "materialized": {
        "bucket": "ops",
        "source_table": "other_src",
        "query_mode": "materialized",
        "source_query": "SELECT 1",
    },
}


def _register_other_src(**fields) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        **{
            "id": "bq.ops.other",
            "name": "other",
            "source_type": "bigquery",
            "query_mode": "remote",
            "connection_id": "bq-mode",
            **fields,
        }
    )


@pytest.fixture
def mixed_hybrid_service(mixed_hybrid, monkeypatch):
    from connectors.bigquery.access import BqAccess, BqProjects
    from tests.helpers.bq_references import fake_service_dry_run

    service = BqAccess(BqProjects(billing="test-data-prj", data="test-data-prj"), client_factory=lambda p: object())
    monkeypatch.setattr("connectors.bigquery.access.get_bq_access", lambda: service)
    monkeypatch.setattr("src.source_access.modes._default_project", lambda *_a: "test-data-prj")
    fake_service_dry_run(monkeypatch)
    return mixed_hybrid


@pytest.mark.parametrize("row", OTHER_SRC_ROWS.values(), ids=OTHER_SRC_ROWS.keys())
def test_hybrid_main_sql_refuses_a_bigquery_path_no_row_reads_in_the_attached_project(mixed_hybrid_service, row):
    _register_other_src(**row)
    seeded_app, _opened = mixed_hybrid_service
    r = _hybrid(seeded_app, "SELECT * FROM bq.ops.other_src")

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "UNREGISTERED-SECRET" not in r.text


@pytest.mark.parametrize(
    "row",
    [
        {"bucket": "ops", "source_table": "other_src"},
        {"bucket": "label", "source_table": "label", "bq_fqn": "test-data-prj.ops.other_src"},
    ],
    ids=["default-project", "pinned-to-the-attached-project"],
)
def test_hybrid_main_sql_reads_a_bigquery_path_a_row_reads_in_the_attached_project(mixed_hybrid_service, row):
    _register_other_src(**row)
    seeded_app, _opened = mixed_hybrid_service
    r = _hybrid(seeded_app, "SELECT * FROM bq.ops.other_src")

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["UNREGISTERED-SECRET", 1]]


@pytest.mark.parametrize(
    "sql",
    ["SELECT bq.total FROM (SELECT 7 AS total) AS bq", "WITH bq AS (SELECT 7 AS total) SELECT bq.total FROM bq"],
)
def test_hybrid_main_sql_reads_a_local_relation_aliased_like_the_catalog(mixed_hybrid, sql):
    seeded_app, _opened = mixed_hybrid
    r = _hybrid(seeded_app, sql)

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [[7]]


def test_hybrid_main_sql_refuses_an_unregistered_path_beside_a_catalog_named_alias(mixed_hybrid):
    seeded_app, opened = mixed_hybrid
    r = _hybrid(seeded_app, "SELECT * FROM (SELECT 7 AS total) AS bq, bq.ops.other_src")

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "UNREGISTERED-SECRET" not in r.text
    assert opened == []
