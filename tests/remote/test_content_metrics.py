from __future__ import annotations

import pytest

from tests.remote import _corpus_agnes_data as data
from tests.remote._client import brief, json_or_none

pytestmark = pytest.mark.remote

METRICS = data.agnes_entries("metric")
SIZE = data.METRIC_SIZE
DENIED = (403, 404)
YAML_IMPORT_SOURCE = "yaml_import"
VISIBILITY_METRIC = "revenue/net_revenue"


@pytest.fixture(scope="module")
def sample_s(admin, seeder, remote_config, personas, tmp_path_factory):
    loaded = data.load_sample(admin, seeder, remote_config, tmp_path_factory.mktemp("content_metrics_sample"), SIZE)
    data.repair_views(admin, remote_config, loaded)
    return loaded


def _import(admin, seeder, entry, prefix, loaded):
    payload = data.render_metric_yaml(
        entry, prefix=prefix, views=loaded.table_ids(), registry_names=loaded.registry_names()
    )
    metric_id = data.metric_id(entry, prefix)
    seeder.register_cleanup(f"metric {metric_id}", data.delete_action(admin, f"/api/admin/metrics/{metric_id}"))
    response = admin.post(
        "/api/admin/metrics/import", files={"file": (f"{entry['name']}.yml", payload, "application/x-yaml")}
    )
    return metric_id, response


@pytest.mark.parametrize("entry", METRICS, ids=[e["id"] for e in METRICS])
def test_metric_import_read_back_and_value(entry, admin, seeder, remote_config, sample_s):
    missing = data.missing_tables(sample_s, entry["tables"])
    assert not missing, f"{entry['id']}: sample {SIZE} tables not loaded: {missing}"
    prefix = data.name_prefix(remote_config)
    rendered = data.render_metric(
        entry, prefix=prefix, views=sample_s.table_ids(), registry_names=sample_s.registry_names()
    )
    metric_id, response = _import(admin, seeder, entry, prefix, sample_s)
    try:
        assert response.status_code == 200, f"{entry['id']}: import; {brief(response)}"
        assert (json_or_none(response) or {}).get("count") == 1, f"{entry['id']}: import must report one metric"
        read = admin.get(f"/api/metrics/{metric_id}")
        assert read.status_code == 200, f"{entry['id']}: read back; {brief(read)}"
        stored = json_or_none(read) or {}
        assert stored.get("id") == metric_id, f"{entry['id']}: stored id differs"
        assert stored.get("category") == entry["category"], f"{entry['id']}: category differs"
        assert stored.get("source") == "web_upload", f"{entry['id']}: REST import must stamp web_upload"
        assert stored.get("table_name") == rendered["table"], f"{entry['id']}: table_name must be the registry name"
        assert (stored.get("tables") or None) == (rendered.get("tables") or None), f"{entry['id']}: tables differ"
        assert stored.get("sql", "").strip() == rendered["sql"].strip(), f"{entry['id']}: stored sql differs"
        variants = stored.get("sql_variants") or {}
        assert sorted(variants) == sorted(entry["variants"]), f"{entry['id']}: sql variants differ"
        value = data.query(admin, stored["sql"])
        assert value.status_code == 200, f"{entry['id']}: metric sql; {brief(value)}"
        got = data.first_value(value)
        expected = data.metric_expect(entry, SIZE)
        assert data.same_value(got, expected), f"{entry['id']}: value {got!r} != manifest {expected!r} (size {SIZE})"
        for name, sql in variants.items():
            answer = data.query(admin, sql)
            rows = (json_or_none(answer) or {}).get("rows") or []
            assert answer.status_code == 200 and rows, f"{entry['id']}: variant {name}; {brief(answer)}"
    finally:
        deleted = admin.delete(f"/api/admin/metrics/{metric_id}")
    assert deleted.status_code == 204, f"{entry['id']}: delete; {brief(deleted)}"
    gone = admin.get(f"/api/metrics/{metric_id}")
    assert gone.status_code == 404, f"{entry['id']}: deleted metric must 404; {brief(gone)}"


def test_metric_visible_to_granted_analyst_only(admin, seeder, remote_config, sample_s, persona_clients):
    entry = next(e for e in METRICS if e["id"] == VISIBILITY_METRIC)
    missing = data.missing_tables(sample_s, entry["tables"])
    assert not missing, f"{VISIBILITY_METRIC}: sample {SIZE} tables not loaded: {missing}"
    tables = [sample_s.table_ids()[t] for t in entry["tables"]]
    data.granted_package(admin, seeder, remote_config, tables)
    metric_id, response = _import(admin, seeder, entry, data.name_prefix(remote_config), sample_s)
    try:
        assert response.status_code == 200, f"import; {brief(response)}"
        granted = persona_clients["analyst_a"].get(f"/api/metrics/{metric_id}")
        assert granted.status_code == 200, f"analyst_a must read a metric over a granted table; {brief(granted)}"
        listed = persona_clients["analyst_a"].get("/api/metrics", params={"category": entry["category"]})
        ids = {m.get("id") for m in (json_or_none(listed) or {}).get("metrics") or []}
        assert metric_id in ids, "analyst_a metric list must include the metric over a granted table"
        denied = persona_clients["analyst_b"].get(f"/api/metrics/{metric_id}")
        assert denied.status_code in DENIED, f"analyst_b must not read the metric; {brief(denied)}"
        hidden = persona_clients["analyst_b"].get("/api/metrics", params={"category": entry["category"]})
        hidden_ids = {m.get("id") for m in (json_or_none(hidden) or {}).get("metrics") or []}
        assert metric_id not in hidden_ids, "analyst_b metric list must omit the metric"
    finally:
        admin.delete(f"/api/admin/metrics/{metric_id}")


def test_rest_metric_create_cannot_stamp_yaml_import_source(admin, seeder, remote_config):
    metric_id = f"revenue/{data.name_prefix(remote_config)}_n05_probe"
    seeder.register_cleanup(f"metric {metric_id}", data.delete_action(admin, f"/api/admin/metrics/{metric_id}"))
    response = admin.post(
        "/api/admin/metrics",
        json={
            "id": metric_id,
            "name": metric_id.split("/", 1)[1],
            "display_name": "RC N05 probe",
            "category": "revenue",
            "sql": "SELECT 1",
            "source": YAML_IMPORT_SOURCE,
        },
    )
    try:
        if response.status_code in (400, 403, 422):
            return
        assert response.status_code == 201, f"N05: create; {brief(response)}"
        stored = json_or_none(admin.get(f"/api/metrics/{metric_id}")) or {}
        assert stored.get("source") != YAML_IMPORT_SOURCE, (
            "N05: POST /api/admin/metrics stored source='yaml_import' from the request body, "
            "putting a REST-created metric into the scope of `agnes admin metrics import --prune`"
        )
    finally:
        admin.delete(f"/api/admin/metrics/{metric_id}")
