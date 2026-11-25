from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.source_access import bq_references, stored_results
from src.source_access.bq_references import DryRun
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.helpers.bq_references import fake_service_dry_run
from tests.source_access import test_query_passthrough as _qp
from tests.source_access import test_service_bq_references as _refs
from tests.source_access.test_query_passthrough import _auth
from tests.source_access.test_service_bq_references import PROJECT, UE_REF, _register

mixed = _refs.mixed
_REAL_MATERIALIZED_RECORD = stored_results.materialized_record
passthrough = _qp.passthrough

SERVICE_BASE = [PROJECT, "ops", "svc_src"]
PASSTHROUGH_BASE = list(UE_REF)
_BILLING = SimpleNamespace(projects=SimpleNamespace(billing=PROJECT))


def _bq_row(table_id, name, bucket, source_table, *, per_person, query_mode="remote"):
    return {
        "id": table_id,
        "name": name,
        "source_type": "bigquery",
        "bucket": bucket,
        "source_table": source_table,
        "query_mode": query_mode,
        "enforcement_mode": "passthrough" if per_person else "service",
    }


ROWS = [
    _bq_row("bq.fin.ue", "ue", "fin", "ue_src", per_person=True),
    _bq_row("bq.ops.svc", "svc", "ops", "svc_src", per_person=False),
]


class _Resolver:
    def is_passthrough(self, row):
        return row.get("enforcement_mode") == "passthrough"

    is_protected = is_passthrough


def _gate(rows=ROWS):
    return stored_results.StoredResultGate(rows, resolver=_Resolver(), default_project=PROJECT)


def test_the_collector_records_what_the_dry_run_reports_and_what_the_statement_names():
    with bq_references.collect_source_bases() as bases:
        bq_references._note_source_bases(
            _BILLING, "SELECT * FROM `test-data-prj.ops.v`", DryRun(0, ((PROJECT, "raw", "base"),), "SELECT")
        )

    assert bases.record() == [[PROJECT, "ops", "v"], [PROJECT, "raw", "base"]]


@pytest.mark.parametrize(
    "sql, referenced",
    [
        ("SELECT * FROM `test-data-prj.ops.v`", None),
        ("SELECT * FROM (", ((PROJECT, "raw", "base"),)),
    ],
    ids=["unreported", "unparseable"],
)
def test_the_collector_records_nothing_it_cannot_vouch_for(sql, referenced):
    with bq_references.collect_source_bases() as bases:
        bq_references._note_source_bases(_BILLING, sql, DryRun(0, referenced, "SELECT"))

    assert bases.record() is None


def test_a_result_without_a_dry_run_has_no_record():
    with bq_references.collect_source_bases() as bases:
        pass

    assert bases.record() is None


def test_without_passthrough_the_service_statement_is_dry_run_only_to_record_its_tables(monkeypatch):
    monkeypatch.setattr(bq_references, "gate_active", lambda *a, **k: False)
    seen = fake_service_dry_run(monkeypatch, referenced=[(PROJECT, "raw", "base")])

    bq_references.assert_service_statement(None, _BILLING, "SELECT 1")
    assert seen == []

    with bq_references.collect_source_bases() as bases:
        bq_references.assert_service_statement(None, _BILLING, "SELECT * FROM `test-data-prj.ops.v`")
        bq_references.assert_service_statement(None, _BILLING, "SELECT * FROM `test-data-prj.ops.v`")

    assert len(seen) == 1
    assert bases.record() == [[PROJECT, "ops", "v"], [PROJECT, "raw", "base"]]


def test_a_failed_recording_dry_run_leaves_the_result_unrecorded(monkeypatch):
    monkeypatch.setattr(bq_references, "gate_active", lambda *a, **k: False)

    def _boom(*a, **k):
        raise RuntimeError("dry run failed")

    monkeypatch.setattr(bq_references, "service_dry_run", _boom)

    with bq_references.collect_source_bases() as bases:
        bq_references.assert_service_statement(None, _BILLING, "SELECT 1")

    assert bases.record() is None


def test_the_gate_withholds_a_result_built_from_a_table_that_now_reads_as_each_person():
    gate = _gate()

    assert gate.withholds([SERVICE_BASE, PASSTHROUGH_BASE]) is True
    assert gate.withholds([SERVICE_BASE]) is False
    assert gate.withholds([[None, "fin", "ue_src"]]) is True


def test_the_gate_withholds_an_unrecorded_bigquery_result_only():
    gate = _gate()

    assert gate.withholds(None) is True
    assert gate.withholds("garbage") is True
    assert gate.withholds(None, bigquery_sourced=False) is False


def test_without_passthrough_nothing_is_withheld():
    gate = _gate([_bq_row("bq.ops.svc", "svc", "ops", "svc_src", per_person=False)])

    assert gate.active is False
    assert gate.withholds(None) is False
    assert gate.withholds([PASSTHROUGH_BASE]) is False


def test_an_unreadable_registry_decides_no_stored_result(monkeypatch):
    from src.source_access.refusals import EnforcementUnresolvable

    def _boom():
        raise RuntimeError("registry down")

    monkeypatch.setattr("src.repositories.table_registry_repo", _boom)

    with pytest.raises(EnforcementUnresolvable):
        stored_results.materialized_withheld(
            _bq_row("bq.ops.mat", "mat", "ops", "mat", per_person=False, query_mode="materialized")
        )


def _mark_synced(table_id):
    from src.db import get_system_db
    from src.repositories.sync_state import SyncStateRepository

    conn = get_system_db()
    try:
        SyncStateRepository(conn).update_sync(table_id, rows=2, file_size_bytes=10, hash="h1", key_kind="id")
    finally:
        conn.close()


@pytest.fixture
def stored(mixed, monkeypatch):
    _register(
        "bq.ops.mat_svc",
        name="mat_svc",
        bucket="ops",
        source_table="mat_svc",
        connection_id="bq-service",
        query_mode="materialized",
        source_query="SELECT * FROM `test-data-prj.ops.v_salaries`",
    )
    _mark_synced("bq.ops.mat_svc")
    monkeypatch.setattr("src.source_access.modes.default_data_project", lambda: PROJECT)
    records = {"bq.ops.mat_svc": None}
    monkeypatch.setattr(stored_results, "materialized_record", lambda table_id: records.get(table_id))
    mixed.records = records
    return mixed


WITHHELD = {
    "passthrough-base": [SERVICE_BASE, PASSTHROUGH_BASE],
    "unrecorded": None,
}


@pytest.mark.parametrize("record", list(WITHHELD.values()), ids=list(WITHHELD))
def test_download_of_a_service_parquet_built_from_a_passthrough_table_is_refused(stored, record):
    stored.records["bq.ops.mat_svc"] = record

    for path in ("/api/data/mat_svc/download", "/api/data/mat_svc/check-access"):
        r = stored.client.get(path, headers=_auth(stored.token))

        assert r.status_code == 403, (path, r.text)
        assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"


def test_check_access_of_a_service_parquet_built_from_service_tables_is_served(stored):
    stored.records["bq.ops.mat_svc"] = [SERVICE_BASE]

    r = stored.client.get("/api/data/mat_svc/check-access", headers=_auth(stored.token))

    assert r.status_code == 204, r.text


def test_an_unrecorded_parquet_is_served_while_nothing_reads_as_each_person(stored):
    set_bigquery_connection_mode("service")

    r = stored.client.get("/api/data/mat_svc/check-access", headers=_auth(stored.token))

    assert r.status_code == 204, r.text


def test_manifest_retracts_a_service_parquet_built_from_a_passthrough_table(stored):
    stored.records["bq.ops.mat_svc"] = WITHHELD["passthrough-base"]

    body = stored.client.get("/api/sync/manifest", headers=_auth(stored.token)).json()

    entry = body["tables"]["mat_svc"]
    assert entry["server_only"] is True
    assert entry["source_passthrough"] is True
    assert "stored_withheld" not in entry
    assert "mat_svc" in body["source_passthrough"]["bigquery"]
    assert "mat_svc" not in body.get("withheld_stored", [])


def _old_cli_prunes(manifest: dict) -> set[str]:
    return {tid for tid, info in manifest["tables"].items() if info.get("server_only")}


def test_manifest_withholds_an_unrecorded_service_parquet_without_retracting_it(stored):
    stored.records["bq.ops.mat_svc"] = WITHHELD["unrecorded"]

    body = stored.client.get("/api/sync/manifest", headers=_auth(stored.token)).json()

    entry = body["tables"]["mat_svc"]
    assert entry["server_only"] is False
    assert "signed_url" not in entry
    assert "mat_svc" not in _old_cli_prunes(body)
    assert entry["stored_withheld"] is True
    assert "source_passthrough" not in entry
    assert "mat_svc" in body["withheld_stored"]
    assert "mat_svc" not in body["source_passthrough"]["bigquery"]


def test_manifest_retracts_an_unrecorded_parquet_whose_query_names_a_passthrough_table(stored):
    stored.records["bq.ops.mat_svc"] = None
    _register(
        "bq.ops.mat_svc",
        name="mat_svc",
        bucket="ops",
        source_table="mat_svc",
        connection_id="bq-service",
        query_mode="materialized",
        source_query="SELECT * FROM `test-data-prj.fin.ue_src`",
    )

    body = stored.client.get("/api/sync/manifest", headers=_auth(stored.token)).json()

    entry = body["tables"]["mat_svc"]
    assert entry["source_passthrough"] is True
    assert "stored_withheld" not in entry
    assert "mat_svc" in body["source_passthrough"]["bigquery"]


def test_manifest_parses_the_query_of_an_unrecorded_parquet_once(stored, monkeypatch):
    import sqlglot

    query = "SELECT s.* FROM `test-data-prj.fin.ue_src` AS s WHERE s.week IS NOT NULL"
    stored.records["bq.ops.mat_svc"] = None
    _register(
        "bq.ops.mat_svc",
        name="mat_svc",
        bucket="ops",
        source_table="mat_svc",
        connection_id="bq-service",
        query_mode="materialized",
        source_query=query,
    )
    parsed = []
    real_parse = sqlglot.parse

    def recording_parse(sql, *args, **kwargs):
        parsed.append(sql)
        return real_parse(sql, *args, **kwargs)

    monkeypatch.setattr(sqlglot, "parse", recording_parse)

    bodies = [stored.client.get("/api/sync/manifest", headers=_auth(stored.token)).json() for _ in range(2)]

    assert [body["tables"]["mat_svc"]["source_passthrough"] for body in bodies] == [True, True]
    assert parsed.count(query) == 1


@pytest.mark.parametrize(
    "marks, server_only, mark",
    [((False, True), False, "stored_withheld"), ((True, True), True, "source_passthrough")],
    ids=["withheld", "retracted"],
)
def test_a_typed_section_entry_marks_only_a_retracted_parquet_server_only(monkeypatch, marks, server_only, mark):
    from app.api import sync

    monkeypatch.setattr(sync, "_bigquery_passthrough_marks", lambda reg, resolver=None: marks)
    monkeypatch.setattr(sync, "_compute_manifest_policy_fingerprint", lambda reg, principal: None)

    entry = sync._table_manifest_entry(
        {"table_id": "mat_svc"}, {"id": "bq.ops.mat_svc", "name": "mat_svc", "source_type": "bigquery"}
    )

    assert entry["server_only"] is server_only
    assert entry[mark] is True


def test_an_unreadable_lineage_record_withholds_without_retracting(stored, monkeypatch):
    def _unreadable_repo():
        raise RuntimeError("lineage store down")

    _register(
        "bq.ops.mat_svc",
        name="mat_svc",
        bucket="ops",
        source_table="mat_svc",
        connection_id="bq-service",
        query_mode="materialized",
        source_query="SELECT * FROM `test-data-prj.fin.ue_src`",
    )
    monkeypatch.setattr(stored_results, "materialized_record", _REAL_MATERIALIZED_RECORD)
    monkeypatch.setattr(stored_results, "_use_pg", lambda: True)
    monkeypatch.setattr("src.repositories.materialized_result_bases_repo", _unreadable_repo)

    body = stored.client.get("/api/sync/manifest", headers=_auth(stored.token)).json()

    entry = body["tables"]["mat_svc"]
    assert entry["stored_withheld"] is True
    assert "source_passthrough" not in entry
    assert "mat_svc" not in body["source_passthrough"]["bigquery"]
    assert "mat_svc" not in _old_cli_prunes(body)


@pytest.mark.parametrize(
    "section", ["_build_data_packages_section", "_build_direct_tables_section"], ids=["packages", "direct-tables"]
)
def test_manifest_answers_503_when_a_table_section_cannot_be_built(stored, monkeypatch, section):
    def _boom(*args, **kwargs):
        raise RuntimeError("section down")

    monkeypatch.setattr(f"app.api.sync.{section}", _boom)

    r = stored.client.get("/api/sync/manifest", headers=_auth(stored.token))

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["error"] == "manifest_unavailable"
    assert r.headers["Retry-After"] == "5"


def test_manifest_answers_503_when_the_modes_cannot_be_read(stored, monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("connections down")

    monkeypatch.setattr("src.repositories.source_connections_repo", _boom)

    r = stored.client.get("/api/sync/manifest", headers=_auth(stored.token))

    assert r.status_code == 503, r.text
    assert r.json()["detail"]["reason"] == "enforcement_unresolvable"


def test_manifest_keeps_a_service_parquet_built_from_service_tables(stored):
    stored.records["bq.ops.mat_svc"] = [SERVICE_BASE]

    body = stored.client.get("/api/sync/manifest", headers=_auth(stored.token)).json()

    entry = body["tables"]["mat_svc"]
    assert entry["server_only"] is False
    assert entry.get("source_passthrough") is not True
    assert "mat_svc" not in body["source_passthrough"]["bigquery"]


def test_query_over_a_stale_service_parquet_is_refused(stored):
    stored.records["bq.ops.mat_svc"] = [PASSTHROUGH_BASE]

    r = stored.client.post("/api/query", json={"sql": "SELECT * FROM mat_svc"}, headers=_auth(stored.token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"


@pytest.mark.parametrize("path", ["/api/v2/scan", "/api/v2/scan/estimate"])
def test_scan_of_a_stale_service_parquet_is_refused(stored, path):
    stored.records["bq.ops.mat_svc"] = None

    r = stored.client.post(path, json={"table_id": "bq.ops.mat_svc"}, headers=_auth(stored.token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"


def test_stored_profile_of_a_stale_service_parquet_is_refused(stored):
    from src.repositories import profile_repo

    profile_repo().save("bq.ops.mat_svc", {"columns": []})
    stored.records["bq.ops.mat_svc"] = [PASSTHROUGH_BASE]

    r = stored.client.get("/api/catalog/profile/mat_svc", headers=_auth(stored.token))

    assert r.status_code == 403, r.text


class _RecordingLineage:
    def __init__(self, parquet, *, fail_before=False):
        self.parquet = parquet
        self.fail_before = fail_before
        self.calls: list[tuple] = []

    def before_publish(self, bases):
        self.calls.append(("before", bases, self.parquet.read_bytes() if self.parquet.exists() else None))
        if self.fail_before:
            raise RuntimeError("record write failed")

    def after_publish(self, bases):
        self.calls.append(("after", bases, self.parquet.read_bytes() != b"old"))


def _materialize_with(monkeypatch, tmp_path, lineage_factory):
    from connectors.bigquery.extractor import materialize_query
    from tests.test_bq_materialize import _make_stub_bq

    monkeypatch.setattr(bq_references, "gate_active", lambda *a, **k: False)
    fake_service_dry_run(monkeypatch, referenced=[("test-data", "raw", "base")])
    out = tmp_path / "extracts" / "bigquery"
    (out / "data").mkdir(parents=True)
    parquet = out / "data" / "orders_m.parquet"
    parquet.write_bytes(b"old")
    lineage = lineage_factory(parquet)
    bq = _make_stub_bq({"bq.test.orders": "SELECT 1 AS n"})
    return materialize_query, bq, out, parquet, lineage


def test_materialize_records_the_lineage_before_and_after_the_publish(monkeypatch, tmp_path):
    materialize_query, bq, out, _parquet, lineage = _materialize_with(
        monkeypatch, tmp_path, lambda p: _RecordingLineage(p)
    )

    materialize_query(
        table_id="orders_m", sql="SELECT * FROM bq.test.orders", bq=bq, output_dir=str(out), lineage=lineage
    )

    assert [c[0] for c in lineage.calls] == ["before", "after"]
    assert lineage.calls[0][2] == b"old"
    assert lineage.calls[1][2] is True
    assert ["test-data", "raw", "base"] in lineage.calls[0][1]


def test_a_failed_pre_publish_record_keeps_the_old_parquet(monkeypatch, tmp_path):
    materialize_query, bq, out, parquet, lineage = _materialize_with(
        monkeypatch, tmp_path, lambda p: _RecordingLineage(p, fail_before=True)
    )

    with pytest.raises(RuntimeError, match="record write failed"):
        materialize_query(
            table_id="orders_m", sql="SELECT * FROM bq.test.orders", bq=bq, output_dir=str(out), lineage=lineage
        )

    assert parquet.read_bytes() == b"old"
    assert [c[0] for c in lineage.calls] == ["before"]
    assert sorted(p.name for p in parquet.parent.iterdir()) == ["orders_m.parquet", "orders_m.parquet.lock"]


def test_materialize_returns_the_tables_its_dry_run_reported(monkeypatch, tmp_path):
    from connectors.bigquery.extractor import materialize_query
    from tests.test_bq_materialize import _make_stub_bq

    monkeypatch.setattr(bq_references, "gate_active", lambda *a, **k: False)
    fake_service_dry_run(monkeypatch, referenced=[("test-data", "raw", "base")])
    out = tmp_path / "extracts" / "bigquery"
    out.mkdir(parents=True)
    bq = _make_stub_bq({"bq.test.orders": "SELECT 1 AS n"})

    stats = materialize_query(table_id="orders_m", sql="SELECT * FROM bq.test.orders", bq=bq, output_dir=str(out))

    assert ["test-data", "raw", "base"] in stats["source_bases"]
