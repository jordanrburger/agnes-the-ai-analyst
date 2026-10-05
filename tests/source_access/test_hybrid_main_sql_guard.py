from __future__ import annotations

import contextlib

import duckdb
import pytest

from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import _auth
from tests.source_access.test_read_guard import COMMENT_SPLIT_PATHS, UNSERIALIZABLE_SHAPES


def _register_pinned(table_id: str, *, name: str, bucket: str, source_table: str, connection_id: str) -> None:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id=table_id,
            name=name,
            source_type="bigquery",
            bucket=bucket,
            source_table=source_table,
            query_mode="remote",
            connection_id=connection_id,
        )
    finally:
        conn.close()


def _bigquery_file(tmp_path) -> str:
    path = tmp_path / "bq.duckdb"
    source = duckdb.connect(str(path))
    try:
        source.execute("CREATE SCHEMA fin")
        source.execute("CREATE SCHEMA ops")
        source.execute("CREATE TABLE fin.ue_src AS SELECT 'SERVICE-SECRET' AS secret, 1 AS x")
        source.execute("CREATE TABLE ops.svc_src AS SELECT 'svc-row' AS secret, 1 AS x")
    finally:
        source.close()
    return str(path)


@pytest.fixture
def mixed_hybrid(seeded_app, monkeypatch, tmp_path):
    from src.source_access import modes
    from src.source_access.read_guard import guard_reader

    set_bigquery_connection_mode("service")
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    _register_pinned("bq.fin.ue", name="ue", bucket="fin", source_table="ue_src", connection_id="bq-pt")
    _register_pinned("bq.ops.svc", name="svc", bucket="ops", source_table="svc_src", connection_id="bq-mode")
    path = _bigquery_file(tmp_path)
    opened: list[object] = []

    def _reader():
        conn = duckdb.connect(":memory:")
        conn.execute(f"ATTACH '{path}' AS bq (READ_ONLY)")
        posture = modes.bigquery_read_posture()
        assert posture.service_attach and posture.any_passthrough
        opened.append(conn)
        return guard_reader(conn, posture.protection)

    monkeypatch.setattr("app.api.query_hybrid.get_analytics_db_readonly", _reader)
    yield seeded_app, opened
    for conn in opened:
        with contextlib.suppress(duckdb.Error):
            conn.close()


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
    r = _hybrid(seeded_app, "SELECT * FROM (PIVOT bq.ops/**/.svc_src ON x USING first(secret))")

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["svc-row"]]
    assert seen == ["SELECT 1 FROM `test-data-prj.ops.svc_src`"]
