from __future__ import annotations

import json

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from tests.db_pg._parity_sweep_util import build_seeded_client

pytestmark = pytest.mark.pg_only


def test_document_reader_setup_queue_refresh_rotation_and_removal(pg_engine, tmp_path, monkeypatch):
    from src.repositories import jobs_repo, system_secrets_repo

    client, admin_token = build_seeded_client("pg", tmp_path, monkeypatch, pg_engine)
    from app.auth.jwt import create_access_token
    from app.worker.kinds import register_all_kinds
    from app.worker.registry import JOB_KINDS
    from src.db_pg import get_engine
    from src.ingest.managed_document_sync import reader_secret_name

    register_all_kinds()
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    monkeypatch.setattr("src.ingest.managed_document_sync._documents", lambda *args: (item for item in ()))
    catalog = ["google_drive_documents"]
    monkeypatch.setattr("app.api.admin_source_connections.available_document_source_types", lambda: catalog)
    monkeypatch.setattr("src.ingest.managed_document_sync.available_document_source_types", lambda: catalog)
    headers = {"Authorization": "Bearer " + admin_token}
    with get_engine().begin() as con:
        con.execute(
            sa.text(
                "INSERT INTO file_corpora (id, slug, name, created_by) VALUES ('col_docs', 'docs', 'Docs', 'admin1')"
            )
        )
    invalid = client.post(
        "/api/admin/source-connections",
        json={"name": "Invalid Drive", "source_type": "google_drive_documents", "config": {}},
        headers=headers,
    )
    assert invalid.status_code == 400
    response = client.post(
        "/api/admin/source-connections",
        json={
            "name": "Drive",
            "source_type": "google_drive_documents",
            "config": {"collection_id": "col_docs", "client_id": "client", "root_id": "root"},
        },
        headers=headers,
    )
    assert response.status_code == 201, response.text
    conn_id = response.json()["id"]
    path = f"/api/admin/source-connections/{conn_id}/document-readers/analyst1"
    admin_path = f"/api/admin/source-connections/{conn_id}"
    roster = admin_path + "/document-readers"
    assert response.json()["config"] == {"collection_id": "col_docs", "client_id": "client", "root_id": "root"}
    shared_secret = client.put(admin_path + "/secret", json={"value": "placeholder"}, headers=headers)
    assert shared_secret.status_code == 422
    assert shared_secret.json()["detail"] == "document_source_requires_reader_credentials"
    assert client.get(roster, headers=headers).json() == {"items": [], "next_cursor": None}
    assert (
        client.get(
            roster, headers={"Authorization": "Bearer " + create_access_token("analyst1", "analyst@test.com")}
        ).status_code
        == 403
    )
    assert client.get(roster, params={"limit": 101}, headers=headers).status_code == 422
    missing = client.get(path, headers=headers).json()
    assert not missing["has_credential"] and missing["status"] == "unconfigured"
    assert (
        client.get(
            path, headers={"Authorization": "Bearer " + create_access_token("analyst1", "analyst@test.com")}
        ).status_code
        == 403
    )
    request = {"subject": "provider-1", "credential": {"client_secret": "secret-a", "refresh_token": "reader-token"}}
    for change in [
        {"credential": {"access_token": "never-echo"}},
        {"credential": {"client_secret": 42, "refresh_token": "never-echo"}},
    ]:
        rejected = client.put(path, json={**request, **change}, headers=headers)
        assert rejected.status_code == 422 and "never-echo" not in rejected.text
    assert client.put(path, json=request, headers=headers).status_code == 204
    status = client.get(path, headers=headers)
    assert status.json()["status"] == "awaiting_refresh"
    assert "provider-1" not in status.text and "secret-a" not in status.text
    assert client.put(roster + "/admin1", json=request, headers=headers).status_code == 204
    first = client.get(roster, params={"limit": 1}, headers=headers).json()
    assert [item["id"] for item in first["items"]] == ["admin1"]
    page = client.get(roster, params={"cursor": first["next_cursor"], "limit": 1}, headers=headers).json()
    assert page["next_cursor"] is None
    assert [(item["id"], item["status"]) for item in page["items"]] == [("analyst1", "awaiting_refresh")]
    assert set(page["items"][0]) == {"id", "name", "email", "active", "status", "verified_until"}
    assert client.delete(roster + "/admin1", headers=headers).status_code == 204
    key = reader_secret_name(conn_id, "analyst1")
    assert json.loads(system_secrets_repo().get(key))["subject"] == "provider-1"
    queued = client.post(path + "/verification-jobs", headers=headers)
    assert queued.status_code == 202, queued.text
    job_id = queued.json()["job_id"]
    assert client.post(path + "/verification-jobs", headers=headers).json()["job_id"] == job_id
    payload = jobs_repo().get(job_id)["payload_json"]
    assert payload == {"connection_id": conn_id, "user_id": "analyst1"}
    JOB_KINDS["document-reader-refresh"].handler(payload)
    assert client.get(path, headers=headers).json()["status"] == "ready"
    assert client.get(roster, headers=headers).json()["items"][0]["status"] == "ready"
    config = response.json()["config"]
    scheduled = {**config, "schedule": "every 2m", "preparation_profile": "docling-cpu"}
    assert client.put(admin_path, json={"config": scheduled}, headers=headers).status_code == 200
    assert client.get(path, headers=headers).json()["status"] == "expired"
    assert client.post(path + "/verification-jobs", headers=headers).status_code == 202
    JOB_KINDS["document-reader-refresh"].handler(payload)
    assert client.get(path, headers=headers).json()["status"] == "ready"
    assert client.get(roster, headers=headers).json()["items"][0]["status"] == "ready"
    assert client.put(admin_path, json={"config": {**config, "root_id": "changed"}}, headers=headers).status_code == 200
    assert client.post(path + "/verification-jobs", headers=headers).status_code == 409
    assert client.put(admin_path, json={"config": config}, headers=headers).status_code == 200
    assert client.get(path, headers=headers).json()["status"] != "ready"
    assert client.put(path, json={**request, "subject": "provider-2"}, headers=headers).status_code == 204
    assert json.loads(system_secrets_repo().get(key))["subject"] == "provider-2"
    with get_engine().begin() as con:
        con.execute(sa.text("UPDATE users SET active = false WHERE id = 'analyst1'"))
    inactive = client.get(roster, headers=headers).json()["items"][0]
    assert inactive["active"] is False and inactive["status"] == "unconfigured"
    catalog.clear()
    assert client.put(admin_path, json={"config": config}, headers=headers).status_code == 403
    assert client.post(path + "/verification-jobs", headers=headers).status_code == 403
    assert client.delete(path, headers=headers).status_code == 204
    assert not system_secrets_repo().has(key)
    assert client.get(path, headers=headers).json()["status"] == "unconfigured"
    assert client.get(roster, headers=headers).json()["items"] == []
