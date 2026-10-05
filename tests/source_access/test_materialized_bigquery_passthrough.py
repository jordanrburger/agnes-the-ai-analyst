from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import duckdb
import pytest

from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.test_query_passthrough import _auth, _register
from tests.source_access.test_v2_passthrough import v2  # noqa: F401


def _mark_synced(table_id: str) -> None:
    from src.db import get_system_db
    from src.repositories.sync_state import SyncStateRepository

    conn = get_system_db()
    try:
        SyncStateRepository(conn).update_sync(table_id, rows=2, file_size_bytes=10, hash="h1", key_kind="id")
    finally:
        conn.close()


@pytest.fixture
def materialized(v2):  # noqa: F811
    _register("bq.fin.mat", name="mat", source_table="mat", query_mode="materialized")
    _register("kb.orders", name="kb_orders", source_type="keboola", bucket="in.c-x", query_mode="local")
    _mark_synced("bq.fin.mat")
    _mark_synced("kb.orders")
    return v2


@pytest.mark.parametrize("path", ["/api/v2/scan", "/api/v2/scan/estimate"])
def test_scan_of_a_materialized_bigquery_table_is_refused(materialized, path):
    r = materialized.client.post(
        path, json={"table_id": "bq.fin.mat"}, headers=_auth(materialized.seeded["admin_token"])
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert materialized.token_calls == []


def test_query_over_a_materialized_bigquery_table_is_refused(materialized):
    r = materialized.client.post(
        "/api/query", json={"sql": "SELECT * FROM mat"}, headers=_auth(materialized.seeded["admin_token"])
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert materialized.runner.calls == []


def test_download_of_a_materialized_bigquery_parquet_is_refused(materialized):
    for path in ("/api/data/mat/download", "/api/data/mat/check-access"):
        r = materialized.client.get(path, headers=_auth(materialized.seeded["admin_token"]))

        assert r.status_code == 403, (path, r.text)
        assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"


def test_manifest_marks_bigquery_tables_and_withholds_materialized_copies(materialized):
    _mark_synced("bq.fin.ue")

    r = materialized.client.get("/api/sync/manifest", headers=_auth(materialized.seeded["admin_token"]))

    assert r.status_code == 200, r.text
    body = r.json()
    tables = body["tables"]
    assert tables["mat"]["server_only"] is True
    assert tables["mat"]["source_passthrough"] is True
    assert "signed_url" not in tables["mat"]
    assert tables["ue"]["source_passthrough"] is True
    assert tables["kb_orders"].get("source_passthrough") is not True
    assert tables["kb_orders"]["server_only"] is False
    assert body["source_passthrough"] == {
        "bigquery": sorted({"bq.fin.mat", "mat", "bq.fin.ue", "ue"}),
    }


def test_manifest_in_service_mode_carries_no_passthrough_marks(materialized):

    set_bigquery_connection_mode("service")

    body = materialized.client.get("/api/sync/manifest", headers=_auth(materialized.seeded["admin_token"])).json()

    assert "source_passthrough" not in body
    assert "source_passthrough" not in body["tables"]["mat"]
    assert body["tables"]["mat"]["server_only"] is False


def test_typed_manifest_entry_withholds_a_materialized_bigquery_copy(monkeypatch):
    from app.api.sync import _table_manifest_entry

    entry = _table_manifest_entry(
        {"table_id": "bq.fin.mat", "hash": "h"},
        {
            "id": "bq.fin.mat",
            "name": "mat",
            "source_type": "bigquery",
            "query_mode": "materialized",
            "enforcement_mode": "passthrough",
        },
    )

    assert entry["server_only"] is True
    assert entry["source_passthrough"] is True


@pytest.fixture
def stub_bq():
    from connectors.bigquery.access import BqAccess, BqProjects

    @contextmanager
    def _session(_p):
        conn = duckdb.connect(":memory:")
        try:
            yield conn
        finally:
            conn.close()

    return BqAccess(
        BqProjects(billing="t", data="t"),
        client_factory=lambda _p: MagicMock(),
        duckdb_session_factory=_session,
    )


def test_materialize_pass_skips_bigquery_rows_in_passthrough(tmp_path, monkeypatch, stub_bq):
    from app.api import sync as sync_module
    from src.repositories.sync_state import SyncStateRepository
    from src.repositories.table_registry import TableRegistryRepository
    from tests._system_db import migrated_system_db

    conn = migrated_system_db(str(tmp_path / "system.duckdb"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("app.api.sync.table_registry_repo", lambda: TableRegistryRepository(conn))
    monkeypatch.setattr("app.api.sync.sync_state_repo", lambda: SyncStateRepository(conn))
    set_bigquery_connection_mode("passthrough")
    audits: list[dict] = []
    monkeypatch.setattr("src.audit_helpers.log_safe", lambda **kw: audits.append(kw))
    TableRegistryRepository(conn).register(
        id="bq_sessions",
        name="bq_sessions",
        source_type="bigquery",
        query_mode="materialized",
        source_query="SELECT 1 AS n",
        sync_schedule="every 1m",
    )

    try:
        with patch("app.api.sync._materialize_table") as materialize:
            summary = sync_module._run_materialized_pass(conn, stub_bq, source_type="bigquery")
            state = SyncStateRepository(conn).get_table_state("bq_sessions")
    finally:
        conn.close()

    materialize.assert_not_called()
    assert summary["materialized"] == []
    assert {"table": "bq_sessions", "reason": "bigquery_passthrough"} in summary["skipped"]
    assert state is not None
    assert [a["action"] for a in audits] == ["source_access.materialize_skipped"]
    assert audits[0]["params"]["table"] == "bq_sessions"


@pytest.mark.parametrize("key", ["mat", "bq.fin.mat"])
def test_stored_profile_of_a_materialized_bigquery_table_is_refused(materialized, key):
    from src.repositories import profile_repo

    profile_repo().save(key, {"columns": [{"name": "email", "sample_values": ["a@example.com"]}]})

    r = materialized.client.get(f"/api/catalog/profile/{key}", headers=_auth(materialized.seeded["admin_token"]))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "a@example.com" not in r.text


def test_reprofiling_a_materialized_bigquery_table_is_refused(materialized, monkeypatch):
    def _forbidden(*a, **k):
        raise AssertionError("the service-identity parquet was profiled in passthrough mode")

    monkeypatch.setattr("src.profiler.profile_table", _forbidden)
    monkeypatch.setattr("app.utils.resolve_local_layout_target", _forbidden)

    r = materialized.client.post("/api/catalog/profile/mat/refresh", headers=_auth(materialized.seeded["admin_token"]))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"


def test_stored_profile_of_a_keboola_table_is_served_in_passthrough(materialized):
    from src.repositories import profile_repo

    profile_repo().save("kb_orders", {"columns": [{"name": "n"}]})

    r = materialized.client.get("/api/catalog/profile/kb_orders", headers=_auth(materialized.seeded["admin_token"]))

    assert r.status_code == 200, r.text


def test_policy_builder_withholds_samples_of_a_materialized_bigquery_table(materialized):
    from src.repositories import profile_repo

    profile_repo().save("bq.fin.mat", {"columns": [{"name": "email", "sample_values": ["a@example.com"]}]})

    r = materialized.client.get(
        "/api/admin/registry/bq.fin.mat/policy/columns", headers=_auth(materialized.seeded["admin_token"])
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert "a@example.com" not in r.text


def test_typed_manifest_entry_follows_a_service_override(monkeypatch):
    from app.api.sync import _table_manifest_entry

    entry = _table_manifest_entry(
        {"table_id": "bq.fin.mat", "hash": "h"},
        {
            "id": "bq.fin.mat",
            "name": "mat",
            "source_type": "bigquery",
            "query_mode": "materialized",
            "enforcement_mode": "service",
        },
    )

    assert entry["server_only"] is False
    assert "source_passthrough" not in entry
