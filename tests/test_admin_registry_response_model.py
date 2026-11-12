from __future__ import annotations

import json

from fastapi.encoders import jsonable_encoder

from app.api import sync as sync_module
from app.api.admin import _read_registry
from app.api.admin_registry_models import RegistryListResponse
from app.api.jobs import JobEnvelope, _serialize
from app.api.sync import SyncStatusResponse, TriggerSyncResponse

_POLICY_SQL = "SELECT * FROM typing_pin_table WHERE unit IN (SELECT unit FROM cost_centres)"


def test_registry_response_model_matches_untyped_dict(seeded_app):
    from src.repositories import sync_state_repo, table_registry_repo

    registry = table_registry_repo()
    registry.register(
        id="typing-pin-table",
        name="typing_pin_table",
        source_type="keboola",
        query_mode="local",
        sync_schedule="on_change",
        primary_key=["id", "event_date"],
        where_filters=[{"column": "unit", "op": "=", "value": "TeamA"}],
        description="typing pin fixture",
        registered_by="admin",
    )
    registry.update_docs(
        "typing-pin-table",
        sample_questions=["how many rows?"],
        things_to_know="handle with care",
        pairs_well_with=["orders"],
        grain="1 row per event",
        platforms=["web"],
        partition_col="event_date",
        history="Full",
        gotchas=[{"key": True, "body": "watch the timezone"}],
    )
    registry.register(id="typing-pin-mapping", name="cost_centres", source_type="keboola", query_mode="local")
    upload_id = "collection_col_typingpin_quarterly_sales_ab12cd34"
    registry.register(
        id=upload_id,
        name=upload_id,
        source_type="collection",
        bucket="col_typingpin",
        source_table=upload_id,
        query_mode="local",
        description="Uploaded file quarterly_sales in collection col_typingpin",
    )
    registry.set_policy_mapping("typing-pin-mapping", True)
    registry.set_access_policy("typing-pin-table", sql=_POLICY_SQL, note="unit filter", updated_by="admin")

    sync_state_repo().update_sync(table_id="typing-pin-table", rows=42, file_size_bytes=4096, hash="deadbeef")

    raw = _read_registry()
    policied = next(t for t in raw["tables"] if t["id"] == "typing-pin-table")
    assert policied["policy_mapping_status"], "fixture must exercise the policy_mapping branch"
    unpolicied = next(t for t in raw["tables"] if t["id"] == "typing-pin-mapping")
    assert "policy_mapping_status" not in unpolicied

    typed = RegistryListResponse.model_validate(raw)
    dumped = json.loads(typed.model_dump_json(exclude_unset=True))

    assert dumped == jsonable_encoder(raw)

    dumped_unpolicied = next(t for t in dumped["tables"] if t["id"] == "typing-pin-mapping")
    assert "policy_mapping_status" not in dumped_unpolicied

    client = seeded_app["client"]
    response = client.get("/api/admin/registry", headers={"Authorization": f"Bearer {seeded_app['admin_token']}"})
    assert response.status_code == 200
    body = response.json()
    assert body == dumped
    http_policied = next(t for t in body["tables"] if t["id"] == "typing-pin-table")
    assert http_policied["access_policy_updated_at"].endswith("+00:00")
    http_unpolicied = next(t for t in body["tables"] if t["id"] == "typing-pin-mapping")
    assert "policy_mapping_status" not in http_unpolicied
    http_upload = next(t for t in body["tables"] if t["id"] == upload_id)
    assert http_upload["name"] == upload_id
    assert http_upload["display_name"] == "quarterly_sales"


def _admin_headers(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def test_sync_status_response_model_matches_untyped_dict(seeded_app, monkeypatch):
    monkeypatch.setattr(sync_module, "_recent_trigger_at", 0.0)

    raw = sync_module.sync_status()
    dumped = json.loads(SyncStatusResponse.model_validate(raw).model_dump_json())

    assert dumped == jsonable_encoder(raw)

    response = seeded_app["client"].get("/api/sync/status")
    assert response.status_code == 200
    assert response.json() == dumped


def test_trigger_sync_response_model_matches_untyped_dict(seeded_app, monkeypatch):
    monkeypatch.setattr(sync_module, "_recent_trigger_at", 0.0)

    raw = sync_module.trigger_sync(body=["orders", "customers"], source="keboola", user={"id": "admin"})
    assert isinstance(raw["tables"], list)
    dumped = json.loads(TriggerSyncResponse.model_validate(raw).model_dump_json())

    assert dumped == jsonable_encoder(raw)


def test_trigger_sync_all_tables_response_matches_model(seeded_app, monkeypatch):
    monkeypatch.setattr(sync_module, "_recent_trigger_at", 0.0)

    response = seeded_app["client"].post("/api/sync/trigger", headers=_admin_headers(seeded_app))
    assert response.status_code == 200
    body = response.json()
    assert body["tables"] == "all"
    assert body["source"] == "all"
    assert json.loads(TriggerSyncResponse.model_validate(body).model_dump_json()) == body


def test_job_response_model_matches_untyped_dict(seeded_app):
    from src.repositories import jobs_repo

    repo = jobs_repo()
    enqueued = repo.enqueue("typing-pin-kind", {"tables": ["orders"]}, idempotency_key="typing-pin-job")

    raw = {"job": _serialize(repo.get(enqueued["id"]))}
    assert raw["job"]["created_at"] is not None
    dumped = json.loads(JobEnvelope.model_validate(raw).model_dump_json())

    assert dumped == jsonable_encoder(raw)

    response = seeded_app["client"].get(f"/api/jobs/{enqueued['id']}", headers=_admin_headers(seeded_app))
    assert response.status_code == 200
    assert response.json() == dumped
