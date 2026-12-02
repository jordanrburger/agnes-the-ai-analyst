import json
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from src.ingest import document_reader_scheduling as dispatch
from src.ingest.managed_document_sync import connection_binding, reader_secret_name

pytestmark = pytest.mark.pg_only


@pytest.fixture
def source(seeded_app_both, monkeypatch):
    from src import repositories as factory

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr(dispatch, "available_document_source_types", lambda: ["google_drive_documents"])
    collection = factory.file_corpora_repo().create(name="Pilot", slug="pilot", description=None, created_by="admin1")
    config = {"collection_id": collection, "client_id": "client", "root_id": "folder", "schedule": "every 1h"}
    connections = factory.source_connections_repo()
    connections.create(id="fixture", name="Source", source_type="google_drive_documents", config=config)
    access = factory.document_reader_access_repo()
    assert access.reserve_collection("fixture", collection)
    assert access.bind("fixture", "admin1", collection, "subject")

    def reset(schedule, *, bound=True, scope=None):
        config["schedule"] = schedule
        if scope:
            config["collection_id"] = scope
        connections.update("fixture", config=config)
        value = json.dumps(
            {
                "binding": connection_binding("google_drive_documents", config) if bound else "old",
                "subject": "subject",
                "credential": {"refresh_token": "fixture", "client_secret": "fixture"},
            }
        )
        factory.system_secrets_repo().upsert(reader_secret_name("fixture", "admin1"), value)

    return access, reset


def test_scheduler_obeys_opt_in_scope_binding_and_vault_then_deduplicates(source, monkeypatch, seeded_app_both):
    access, reset = source
    zero = {"enqueued": 0, "already_queued": 0, "failed": 0}
    assert dispatch.run_due_document_readers() == zero
    for cadence in ("", "manual"):
        reset(cadence)
        assert dispatch.run_due_document_readers() == zero
    reset("every 1h", bound=False)
    assert dispatch.run_due_document_readers() == zero
    reset("every 1h")
    monkeypatch.setattr(dispatch, "available_document_source_types", lambda: [])
    assert dispatch.run_due_document_readers() == zero
    monkeypatch.setattr(dispatch, "available_document_source_types", lambda: ["google_drive_documents"])
    client = seeded_app_both["client"]
    route = "/api/admin/document-reader-schedules/run-due"
    denied = client.post(route, headers={"Authorization": f"Bearer {seeded_app_both['analyst_token']}"})
    assert denied.status_code == 403
    response = client.post(route, headers={"Authorization": f"Bearer {seeded_app_both['admin_token']}"})
    assert response.status_code == 200 and response.json() == {**zero, "enqueued": 1}
    assert dispatch.run_due_document_readers() == {**zero, "already_queued": 1}
    access.note_refresh_attempt("fixture", "admin1")
    assert dispatch.run_due_document_readers(datetime.now(UTC) + timedelta(minutes=5)) == zero
    assert dispatch.run_due_document_readers(datetime.now(UTC) + timedelta(minutes=61)) == {**zero, "already_queued": 1}
    reset("every 1m", scope="somewhere-else")
    assert dispatch.run_due_document_readers(datetime.now(UTC) + timedelta(hours=2)) == zero


def test_sidecar_enables_clock_only_for_an_enabled_document_provider_on_postgres(monkeypatch):
    from services.scheduler import __main__ as sidecar

    monkeypatch.setattr("src.ingest.document_source_config.available_document_source_types", lambda: ["confluence"])
    monkeypatch.setattr("src.repositories.use_pg", lambda: False)
    assert sidecar._document_reader_schedule() is None
    monkeypatch.setattr("src.repositories.use_pg", lambda: True)
    assert sidecar._document_reader_schedule() == "every 1m"
    monkeypatch.setattr("src.ingest.document_source_config.available_document_source_types", lambda: [])
    assert sidecar._document_reader_schedule() is None
