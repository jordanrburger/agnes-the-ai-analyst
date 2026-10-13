from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

from src.source_access.refusals import SourceAccessRefusal
from tests._remote_attach_gate_util import allow_every_remote_source
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import UE_ROW, _auth, passthrough  # noqa: F401


@pytest.fixture
def pt(request):
    return request.getfixturevalue("passthrough")


def _register_pinned(table_id: str, *, name: str, connection_id: str, query_mode: str = "remote") -> None:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id=table_id,
            name=name,
            source_type="bigquery",
            bucket="fin",
            source_table=name,
            query_mode=query_mode,
            connection_id=connection_id,
            **({"source_query": "SELECT 1"} if query_mode == "materialized" else {}),
        )
    finally:
        conn.close()


def _pin_service_table(name: str = "svc") -> None:
    set_bigquery_connection_mode("service", connection_id="bq-service", default=False)
    _register_pinned(f"bq.fin.{name}", name=name, connection_id="bq-service")


def _service_transport(monkeypatch):
    from tests.source_access.passthrough_fixture import allow_service_jobs
    from tests.source_access.test_service_bq_references import _service_bq

    service = _service_bq()
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    allow_service_jobs(monkeypatch)
    return service


def test_mixed_statement_is_refused(pt):
    _pin_service_table()

    r = pt.client.post("/api/query", json={"sql": "SELECT * FROM ue JOIN svc ON true"}, headers=_auth(pt.token))

    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "mixed_enforcement_unsupported"
    assert detail["passthrough_tables"] == ["ue"]
    assert detail["service_tables"] == ["svc"]
    assert "same enforcement mode" in detail["hint"]
    assert pt.runner.calls == []
    assert pt.token_calls == []
    assert pt.analytics.fetched == []


def test_service_table_runs_on_the_service_path_next_to_a_passthrough_table(pt, monkeypatch):
    from tests.helpers.bq_references import fake_service_dry_run

    _pin_service_table()
    service = _service_transport(monkeypatch)
    fake_service_dry_run(monkeypatch, referenced=[("test-data-prj", "fin", "svc")])

    r = pt.client.post("/api/query", json={"sql": "SELECT * FROM svc"}, headers=_auth(pt.token))

    assert r.status_code == 200, r.text
    assert pt.runner.calls == []
    assert pt.token_calls == []
    calls = service.client().calls
    assert len(calls) == 1 and "svc" in calls[0]["sql"]
    assert not any("bigquery_query(" in s for s in pt.analytics.fetched)


def test_passthrough_table_still_reads_as_the_person_next_to_a_service_table(pt):
    _pin_service_table()

    r = pt.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(pt.token))

    assert r.status_code == 200, r.text
    [call] = pt.runner.calls
    assert call["bq"].user_id == "admin1"
    assert pt.analytics.fetched == []


def test_passthrough_table_under_a_service_connection(pt):
    set_bigquery_connection_mode("service")
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    _register_pinned("bq.fin.pt", name="pt", connection_id="bq-pt")

    r = pt.client.post("/api/query", json={"sql": "SELECT * FROM pt"}, headers=_auth(pt.token))

    assert r.status_code == 200, r.text
    assert [c["bq"].user_id for c in pt.runner.calls] == ["admin1"]


@pytest.mark.parametrize(
    ("connection_mode", "override", "expected"),
    [("service", "passthrough", "passthrough"), ("passthrough", "service", None)],
)
def test_table_override_decides_the_path(pt, connection_mode, override, expected):
    from app.api.query import _passthrough_bq_or_none

    set_bigquery_connection_mode(connection_mode)
    row = {**UE_ROW, "id": "bq.fin.ue_alt", "source_table": "ue_alt", "enforcement_mode": override}
    result = _passthrough_bq_or_none({"id": "admin1", "email": "admin@test.com"}, None, rows=[row])

    assert ("passthrough" if result is not None else None) == expected


def test_mixed_by_override_is_refused_by_the_classifier(pt):
    from app.api.query import _passthrough_bq_or_none

    with pytest.raises(SourceAccessRefusal) as exc:
        _passthrough_bq_or_none(
            {"id": "admin1"},
            None,
            rows=[
                UE_ROW,
                {**UE_ROW, "id": "bq.fin.svc", "name": "svc", "source_table": "svc", "enforcement_mode": "service"},
            ],
        )
    assert exc.value.reason == "mixed_enforcement_unsupported"
    assert exc.value.status_code == 400


def test_manifest_marks_only_passthrough_tables(pt):
    _pin_service_table()

    body = pt.client.get("/api/sync/manifest", headers=_auth(pt.token)).json()

    assert body["source_passthrough"] == {"bigquery": ["bq.fin.ue", "ue"]}


def test_manifest_has_no_passthrough_list_when_every_table_is_service(pt):
    set_bigquery_connection_mode("service")

    body = pt.client.get("/api/sync/manifest", headers=_auth(pt.token)).json()

    assert "source_passthrough" not in body


def test_v2_scan_refuses_only_a_passthrough_table(pt):
    from app.api.v2_scan import refuse_local_copy_in_passthrough

    _pin_service_table()
    from src.repositories import table_registry_repo

    svc = table_registry_repo().get("bq.fin.svc")
    ue = table_registry_repo().get("bq.fin.ue")
    refuse_local_copy_in_passthrough({"id": "admin1"}, [svc])
    with pytest.raises(SourceAccessRefusal) as exc:
        refuse_local_copy_in_passthrough({"id": "admin1"}, [svc, ue])
    assert exc.value.reason == "local_copy_forbidden"


def _write_two_table_extract(data_dir: Path) -> None:
    db_file = data_dir / "extracts" / "bigquery" / "extract.duckdb"
    db_file.parent.mkdir(parents=True, exist_ok=True)
    c = duckdb.connect(str(db_file))
    try:
        c.execute(
            "CREATE TABLE _meta (table_name VARCHAR, description VARCHAR, rows BIGINT, size_bytes BIGINT, "
            "extracted_at TIMESTAMP, query_mode VARCHAR)"
        )
        c.execute("INSERT INTO _meta VALUES ('ue', '', 1, 0, now(), 'remote'), ('svc', '', 1, 0, now(), 'remote')")
        c.execute("CREATE VIEW ue AS SELECT 'passthrough-row-read-as-service' AS v")
        c.execute("CREATE VIEW svc AS SELECT 'svc-row' AS v")
    finally:
        c.close()


@pytest.fixture
def mixed_instance(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("AGNES_ANALYTICS_BACKEND", raising=False)
    allow_every_remote_source(monkeypatch)
    _write_two_table_extract(tmp_path)
    set_bigquery_connection_mode("service")
    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    _register_pinned("bq.fin.ue", name="ue", connection_id="bq-pt")
    _register_pinned("bq.fin.svc", name="svc", connection_id="bq-mode")
    return tmp_path


def _views(conn) -> set[str]:
    return {
        r[0]
        for r in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_type='VIEW' AND table_catalog = current_database()"
        ).fetchall()
    }


def _read(sql: str):
    from src.db import get_analytics_db_readonly

    conn = get_analytics_db_readonly()
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def test_rebuild_publishes_no_master_view_for_a_passthrough_table(mixed_instance):
    from src.db import get_analytics_db_readonly
    from src.orchestrator import SyncOrchestrator

    SyncOrchestrator().rebuild()

    conn = get_analytics_db_readonly()
    try:
        views = _views(conn)
    finally:
        conn.close()
    assert "svc" in views
    assert "ue" not in views


def test_plain_reader_serves_service_and_refuses_passthrough(mixed_instance):
    from src.orchestrator import SyncOrchestrator

    SyncOrchestrator().rebuild()

    assert _read("SELECT v FROM svc") == [("svc-row",)]
    for sql in ("SELECT v FROM ue", "SELECT v FROM bigquery.ue", 'SELECT v FROM "bigquery"."ue"'):
        with pytest.raises(SourceAccessRefusal) as exc:
            _read(sql)
        assert exc.value.reason == "passthrough_path_unsupported"


def test_switch_to_passthrough_is_refused_before_the_next_rebuild(mixed_instance):
    from src.orchestrator import SyncOrchestrator

    set_bigquery_connection_mode("service", connection_id="bq-pt", default=False)
    SyncOrchestrator().rebuild()
    assert _read("SELECT v FROM ue") == [("passthrough-row-read-as-service",)]

    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)

    with pytest.raises(SourceAccessRefusal):
        _read("SELECT v FROM ue")
    assert _read("SELECT v FROM svc") == [("svc-row",)]

    SyncOrchestrator().rebuild()
    from src.db import get_analytics_db_readonly

    conn = get_analytics_db_readonly()
    try:
        assert "ue" not in _views(conn)
    finally:
        conn.close()


def test_rebuild_withholds_every_bigquery_view_when_the_registry_is_unreadable(mixed_instance, monkeypatch):
    from src.orchestrator import _passthrough_view_names, _view_withheld_for_passthrough

    def _boom():
        raise RuntimeError("down")

    monkeypatch.setattr("src.repositories.table_registry_repo", _boom)
    withheld = _passthrough_view_names()
    assert withheld is None
    assert _view_withheld_for_passthrough("bigquery", "svc", "remote", withheld)
    assert not _view_withheld_for_passthrough("keboola", "orders", "remote", withheld)
    assert not _view_withheld_for_passthrough("bigquery", "svc", "local", withheld)


def test_attaching_views_requires_an_explicit_passthrough_set():
    import inspect

    from src.orchestrator import SyncOrchestrator

    parameter = inspect.signature(SyncOrchestrator._attach_and_create_views).parameters["passthrough_views"]
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is inspect.Parameter.empty
    with pytest.raises(TypeError):
        SyncOrchestrator()._attach_and_create_views(None, "bigquery", "unused.duckdb")


def test_the_rebuild_a_mode_change_queues_drops_the_master_view(mixed_instance, monkeypatch):
    from app.api import admin
    from src.orchestrator import SyncOrchestrator

    set_bigquery_connection_mode("service", connection_id="bq-pt", default=False)
    SyncOrchestrator().rebuild()
    assert _read("SELECT v FROM ue") == [("passthrough-row-read-as-service",)]
    before = admin.bigquery_state_now()

    set_bigquery_connection_mode("passthrough", connection_id="bq-pt", default=False)
    monkeypatch.setattr("connectors.bigquery.extractor.rebuild_from_registry", lambda conn=None: {})

    class _Inline:
        def add_task(self, fn, *args, **kwargs):
            fn(*args, **kwargs)

    assert admin.rebuild_bigquery_extract_if_changed(_Inline(), before) is True
    from src.db import get_analytics_db_readonly

    conn = get_analytics_db_readonly()
    try:
        assert "ue" not in _views(conn)
        assert "svc" in _views(conn)
    finally:
        conn.close()
