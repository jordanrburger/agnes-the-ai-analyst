from __future__ import annotations

import duckdb
import pytest

from tests.remote import _content_collections as cc
from tests.remote import _corpus
from tests.remote import _corpus_agnes_data as data
from tests.remote._client import brief, json_or_none
from tests.remote._config import get_config
from tests.remote.test_cli import AgnesCli

pytestmark = pytest.mark.remote

SIZES = [*data.STANDARD_SIZES, *(pytest.param(size, marks=pytest.mark.heavy) for size in data.HEAVY_SIZES)]
TABULAR = data.tabular_entries()
DENIED = (403, 404)
UNREGISTER_SIZE = "xs"
EXCEL_HINT = "excel"
COLLECTION_OWNED = "collection_owned_table"


@pytest.fixture(scope="module")
def sample_root(tmp_path_factory):
    return tmp_path_factory.mktemp("content_tables_sample")


def _sample(admin, seeder, remote_config, sample_root, size):
    return data.load_sample(admin, seeder, remote_config, sample_root, size)


@pytest.fixture(scope="module")
def tabular(admin, seeder, remote_config, personas):
    return data.load_tabular(admin, seeder, remote_config)


@pytest.fixture(scope="module")
def package_tables(admin, seeder, remote_config, personas, sample_root, tabular) -> dict[str, int]:
    sample = _sample(admin, seeder, remote_config, sample_root, "s")
    expected = {t.table_id: _corpus.expected_rows("s", logical) for logical, t in sample.indexed().items()}
    for entry in TABULAR:
        loaded = tabular.tables[data.tabular_logical(entry)]
        if loaded.status == "indexed" and loaded.table_id:
            expected[loaded.table_id] = int(entry["rows"])
    data.granted_package(admin, seeder, remote_config, sorted(expected))
    return expected


def _count(client, table_id):
    return data.query(client, f"SELECT COUNT(*) FROM {data.quote_ident(table_id)}")


@pytest.mark.parametrize("size", SIZES)
def test_sample_tables_load_with_expected_rows(size, admin, seeder, remote_config, personas, sample_root):
    loaded = _sample(admin, seeder, remote_config, sample_root, size)
    not_indexed = sorted(k for k, t in loaded.tables.items() if t.status != "indexed" or not t.table_id)
    assert not not_indexed, f"sample {size}: tables not indexed into a derived table: {not_indexed}"
    assert len(loaded.tables) == 9, f"sample {size}: expected 9 generated tables, got {len(loaded.tables)}"
    no_view = sorted(k for k, t in loaded.tables.items() if not t.view_ready)
    assert not no_view, (
        f"sample {size}: indexed tables whose query view never appeared within {get_config().view_wait_s:.0f}s "
        f"(NEW-TABLES-1): {no_view}"
    )
    mismatched = []
    for logical, table in loaded.tables.items():
        assert table.registry_name, f"sample {size}: {logical} has no registry row"
        response = _count(admin, table.table_id)
        assert response.status_code == 200, f"sample {size}: COUNT(*) on {logical}; {brief(response)}"
        expected = _corpus.expected_rows(size, logical)
        if data.first_value(response) != expected:
            mismatched.append((logical, data.first_value(response), expected))
    assert not mismatched, f"sample {size}: row counts differ (table, got, expected): {mismatched}"


@pytest.mark.parametrize("entry", TABULAR, ids=[e["path"] for e in TABULAR])
def test_tabular_file_loads_and_passes_checks(entry, tabular, admin):
    loaded = tabular.tables[data.tabular_logical(entry)]
    if loaded.status == "rejected" and EXCEL_HINT in str(loaded.detail).lower():
        pytest.skip(f"{entry['path']}: the instance has no DuckDB excel extension for xlsx ingest")
    assert loaded.status == "indexed", f"{entry['path']}: ingest ended {loaded.status!r}, not indexed"
    assert loaded.table_id, f"{entry['path']}: no derived_table_id"
    assert loaded.view_ready, (
        f"{entry['path']}: indexed but its query view never appeared within {get_config().view_wait_s:.0f}s (NEW-TABLES-1)"
    )
    sample = admin.get(f"/api/v2/sample/{loaded.table_id}", params={"n": 3})
    assert sample.status_code == 200, f"{entry['path']}: sample; {brief(sample)}"
    rows = (json_or_none(sample) or {}).get("rows") or []
    assert rows and set(rows[0]) == set(entry["columns"]), f"{entry['path']}: sampled columns differ from manifest"
    failed = []
    for check in entry["checks"]:
        sql = check["sql"].replace("{table}", data.quote_ident(loaded.table_id))
        response = data.query(admin, sql)
        assert response.status_code == 200, f"{entry['path']}: check {check['sql']!r}; {brief(response)}"
        value = data.first_value(response)
        if not data.same_value(value, str(check["expect"])):
            failed.append((check["sql"], value, check["expect"]))
    assert not failed, f"{entry['path']}: manifest checks failed (sql, got, expected): {failed}"


def test_granted_analyst_sees_package_tables_in_catalog(package_tables, persona_clients, remote_config):
    wanted = set(package_tables)
    listed = data.wait_for_catalog(
        persona_clients["analyst_a"],
        wanted,
        timeout_s=remote_config.catalog_wait_s,
        interval_s=remote_config.poll_interval_s,
    )
    assert listed == wanted, f"analyst_a catalog is missing {len(wanted - listed)} of {len(wanted)} granted tables"
    hidden = data.catalog_ids(persona_clients["analyst_b"])
    assert hidden is not None, "analyst_b catalog request failed"
    assert not (hidden & wanted), f"analyst_b catalog lists {len(hidden & wanted)} tables it was not granted"


def test_granted_analyst_samples_package_tables(package_tables, persona_clients):
    client = persona_clients["analyst_a"]
    failures = []
    for table_id in sorted(package_tables):
        response = client.get(f"/api/v2/sample/{table_id}", params={"n": 2})
        rows = (json_or_none(response) or {}).get("rows") or []
        if response.status_code != 200 or not rows:
            failures.append(brief(response))
    assert not failures, f"analyst_a could not sample {len(failures)} granted table(s): {failures[:3]}"


def test_granted_analyst_queries_package_tables(package_tables, persona_clients):
    client = persona_clients["analyst_a"]
    failures = []
    for table_id, expected in sorted(package_tables.items()):
        response = _count(client, table_id)
        if response.status_code != 200 or data.first_value(response) != expected:
            failures.append(brief(response))
    assert not failures, (
        f"analyst_a /api/query refused or miscounted {len(failures)} of {len(package_tables)} granted collection "
        f"tables (C2-F1): {failures[:3]}"
    )


def test_ungranted_analyst_cannot_read_package_tables(package_tables, persona_clients):
    client = persona_clients["analyst_b"]
    leaks = []
    for table_id in sorted(package_tables):
        for response in (_count(client, table_id), client.get(f"/api/v2/sample/{table_id}", params={"n": 1})):
            if response.status_code not in DENIED:
                leaks.append(brief(response))
    assert not leaks, f"analyst_b read tables it was not granted: {leaks[:3]}"


def test_analyst_pull_delivers_package_tables(package_tables, personas, remote_config, tmp_path):
    cli = AgnesCli(tmp_path, remote_config.base_url)
    token_file = cli.token_file(personas["analyst_a"].pat)
    workspace = cli.cwd / "ws"
    init = cli.run(
        "init",
        "--server-url",
        remote_config.base_url,
        "--token-file",
        str(token_file),
        "--workspace",
        str(workspace),
        "--no-shortcut",
        "--skip-materialize",
        "--no-trust-marketplace-host",
    )
    assert init.code == 0, f"CLI: init must succeed; {init.summary()}"
    pull = cli.run("pull", "--json", "--workspace", str(workspace), cwd=workspace)
    assert pull.code == 0, f"CLI: pull must succeed; {pull.summary()}"
    local = {p.stem: p for p in workspace.rglob("*.parquet")}
    missing = sorted(t for t in package_tables if t not in local)
    assert not missing, (
        f"agnes pull delivered {len(package_tables) - len(missing)} of {len(package_tables)} granted collection tables (C2-F1)"
    )
    miscounted = []
    with duckdb.connect() as conn:
        for table_id, expected in package_tables.items():
            got = conn.execute("SELECT COUNT(*) FROM read_parquet(?)", [str(local[table_id])]).fetchone()[0]
            if got != expected:
                miscounted.append((table_id, got, expected))
    assert not miscounted, f"pulled parquet row counts differ (table, got, expected): {miscounted}"


def test_unregister_refuses_collection_tables_and_file_delete_removes_them(
    admin, seeder, remote_config, personas, sample_root
):
    loaded = _sample(admin, seeder, remote_config, sample_root, UNREGISTER_SIZE)
    tables = sorted(loaded.indexed().values(), key=lambda t: str(t.table_id))
    table_ids = [str(t.table_id) for t in tables]
    assert table_ids, "nothing to unregister"
    for table_id in table_ids:
        response = admin.delete(f"/api/admin/registry/{table_id}")
        reason = ((json_or_none(response) or {}).get("detail") or {}).get("reason")
        assert response.status_code == 409 and reason == COLLECTION_OWNED, (
            f"unregistering collection table {table_id} must be refused with {COLLECTION_OWNED}; {brief(response)}"
        )
    kept = set(data.registry_by_id(admin)) & set(table_ids)
    assert kept == set(table_ids), f"{len(table_ids) - len(kept)} refused table(s) left the registry anyway"
    for table in tables:
        assert table.file_id, f"{table.logical}: the loaded table carries no collection file id"
        response = admin.delete(f"/api/collections/{loaded.collection_id}/files/{table.file_id}")
        assert response.status_code == 204, f"delete the file behind {table.table_id}; {brief(response)}"
    remaining = [t for t in table_ids if not cc.wait_table_gone(admin, t)]
    assert not remaining, f"{len(remaining)} table(s) are still in the registry after their files were deleted"
    alive = data.wait_for_views_gone(
        admin, table_ids, timeout_s=get_config().view_wait_s, interval_s=remote_config.poll_interval_s
    )
    assert not alive, (
        f"{len(alive)} table(s) still answer admin /api/query {get_config().view_wait_s:.0f}s after their files "
        "were deleted (NEW-TABLES-2)"
    )
