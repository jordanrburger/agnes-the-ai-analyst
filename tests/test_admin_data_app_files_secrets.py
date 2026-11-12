from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests

_API = "/api/admin/data-app-files-secrets"
VALUE = "sensitive-object-store-key-0001"


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _admin(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _status(client, headers) -> dict:
    r = client.get(_API, headers=headers)
    assert r.status_code == 200, r.text
    return {s["name"]: s["has_value"] for s in r.json()["secrets"]}


def test_every_route_requires_admin(seeded_app):
    client = seeded_app["client"]
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.get(_API, headers=analyst).status_code == 403
    assert client.put(f"{_API}/access_key", headers=analyst, json={"value": VALUE}).status_code == 403
    assert client.delete(f"{_API}/access_key", headers=analyst).status_code == 403


@pytest.mark.parametrize("method", ["put", "delete"])
def test_an_unknown_name_is_refused(seeded_app, method):
    kwargs = {"json": {"value": VALUE}} if method == "put" else {}
    r = getattr(seeded_app["client"], method)(f"{_API}/AWS_SECRET", headers=_admin(seeded_app), **kwargs)
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown_data_app_files_secret"


def test_an_empty_value_is_refused(seeded_app):
    r = seeded_app["client"].put(f"{_API}/access_key", headers=_admin(seeded_app), json={"value": "   "})
    assert r.status_code == 400


def test_set_status_clear_round_trip_never_returns_the_value(seeded_app):
    client, headers = seeded_app["client"], _admin(seeded_app)
    assert _status(client, headers) == {"access_key": False, "secret_key": False}
    assert client.put(f"{_API}/access_key", headers=headers, json={"value": VALUE}).status_code == 204
    status = client.get(_API, headers=headers)
    assert VALUE not in status.text
    assert _status(client, headers) == {"access_key": True, "secret_key": False}
    assert client.delete(f"{_API}/access_key", headers=headers).status_code == 204
    assert _status(client, headers) == {"access_key": False, "secret_key": False}


def test_the_stored_value_is_what_the_files_store_reads(seeded_app):
    from src.data_apps import files_store
    from src.repositories import system_secrets_repo

    client, headers = seeded_app["client"], _admin(seeded_app)
    client.put(f"{_API}/secret_key", headers=headers, json={"value": f"  {VALUE}  "})
    assert system_secrets_repo().get(files_store.VAULT_SECRET_KEY) == VALUE


def test_status_reports_whether_a_bucket_is_configured(seeded_app, tmp_path, monkeypatch):
    import yaml

    from app import instance_config

    client, headers = seeded_app["client"], _admin(seeded_app)
    assert client.get(_API, headers=headers).json()["bucket_configured"] is False
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "state").mkdir(exist_ok=True)
    (tmp_path / "state" / "instance.yaml").write_text(yaml.dump({"data_apps": {"object_store": {"bucket": "b"}}}))
    instance_config._instance_config = None
    try:
        assert client.get(_API, headers=headers).json()["bucket_configured"] is True
    finally:
        instance_config._instance_config = None


def test_audit_rows_name_the_secret_and_never_the_value(seeded_app):
    from src.repositories import audit_repo

    client, headers = seeded_app["client"], _admin(seeded_app)
    client.put(f"{_API}/access_key", headers=headers, json={"value": VALUE})
    client.get(_API, headers=headers)
    client.delete(f"{_API}/access_key", headers=headers)
    for action in ("data_app_files.secret.set", "data_app_files.secret.clear", "data_app_files.secret.read"):
        rows, _ = audit_repo().query(action=action, limit=5)
        assert rows, action
        assert VALUE not in str(rows)
    set_rows, _ = audit_repo().query(action="data_app_files.secret.set", limit=5)
    assert set_rows[0]["resource"] == "data_app_files_secret:access_key"
