from __future__ import annotations

import os
from pathlib import Path

import pytest
import yaml

from app import instance_config


@pytest.fixture(autouse=True)
def _reset_config():
    instance_config._instance_config = None
    yield
    instance_config._instance_config = None


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(seeded_app, data_apps: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"data_apps": data_apps}},
        headers=_auth(seeded_app["admin_token"]),
    )


def _overlay() -> dict:
    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return yaml.safe_load(path.read_text()) if path.exists() else {}


def test_the_section_is_editable_and_declares_the_object_store_and_limits(seeded_app):
    r = seeded_app["client"].get("/api/admin/server-config", headers=_auth(seeded_app["admin_token"]))
    body = r.json()
    assert "data_apps" in body["editable_sections"]
    fields = body["known_fields"]["data_apps"]
    assert set(fields["object_store"]["fields"]) == {"backend", "bucket", "prefix", "endpoint_url", "region", "root"}
    assert {"files_max_file_bytes", "files_max_files_per_app", "files_max_total_bytes_per_app"} <= set(fields)


def test_a_save_is_read_on_the_next_call_without_a_restart(seeded_app):
    assert instance_config.data_apps_files_object_store_config() is None
    r = _post(
        seeded_app,
        {
            "object_store": {
                "bucket": " apps-files ",
                "prefix": "p",
                "endpoint_url": "http://minio:9000",
                "region": "eu",
            }
        },
    )
    assert r.status_code == 200, r.text
    assert instance_config.data_apps_files_object_store_config() == {
        "backend": "s3",
        "bucket": "apps-files",
        "prefix": "p",
        "endpoint_url": "http://minio:9000",
        "region": "eu",
    }


def test_an_empty_bucket_turns_the_feature_off(seeded_app):
    _post(seeded_app, {"object_store": {"bucket": "b"}})
    assert instance_config.data_apps_files_object_store_config() is not None
    _post(seeded_app, {"object_store": {"bucket": ""}})
    assert instance_config.data_apps_files_object_store_config() is None


@pytest.mark.parametrize("key", ["enabled", "allow_same_origin", "subdomain_base", "runtime_image"])
def test_the_locked_and_unrelated_keys_are_refused(seeded_app, key):
    r = _post(seeded_app, {key: True})
    assert r.status_code == 422, r.text
    assert f"data_apps.{key}" in r.json()["detail"]


@pytest.mark.parametrize("key", ["access_key", "secret_key"])
def test_credentials_are_refused_and_point_at_the_vault(seeded_app, key):
    r = _post(seeded_app, {"object_store": {key: "AKIA"}})
    assert r.status_code == 422, r.text
    assert "data-app-files-secrets" in r.json()["detail"]
    assert "data_apps" not in _overlay()


@pytest.mark.parametrize("key", ["access_key_env", "secret_key_env"])
def test_environment_variable_indirection_is_refused(seeded_app, key):
    r = _post(seeded_app, {"object_store": {key: "AWS_SECRET_ACCESS_KEY"}})
    assert r.status_code == 422, r.text
    assert "data_apps" not in _overlay()


def test_a_non_http_endpoint_is_refused(seeded_app):
    r = _post(seeded_app, {"object_store": {"endpoint_url": "file:///etc/passwd"}})
    assert r.status_code == 422


@pytest.mark.parametrize(
    "endpoint_url",
    [
        "http://169.254.169.254",
        "http://169.254.169.254/latest/meta-data/",
        "http://[fe80::1]:8333",
        "http://metadata.google.internal",
        "http://metadata",
        "http://user:pass@s3.example.com",
    ],
)
def test_object_store_endpoint_refuses_metadata_and_link_local_targets(seeded_app, endpoint_url):
    r = _post(seeded_app, {"object_store": {"endpoint_url": endpoint_url}})
    assert r.status_code == 422, r.text
    assert "data_apps" not in _overlay()


@pytest.mark.parametrize("value", [0, -5, "10", True, 1.5, None])
def test_limits_must_be_positive_integers(seeded_app, value):
    r = _post(seeded_app, {"files_max_file_bytes": value})
    assert r.status_code == 422, r.text


def test_code_upload_file_count_stays_within_one_commit(seeded_app):
    assert _post(seeded_app, {"code_upload_max_files": 5001}).status_code == 422
    assert _post(seeded_app, {"code_upload_max_files": 5000}).status_code == 200


def test_limits_are_accepted_and_reach_the_runtime(seeded_app):
    r = _post(seeded_app, {"files_max_file_bytes": 2048, "files_max_files_per_app": 5})
    assert r.status_code == 200, r.text
    from app.api.data_apps import _effective_config
    from src.data_apps.files import FileLimits

    limits = FileLimits.from_config(_effective_config())
    assert (limits.max_file_bytes, limits.max_files_per_app) == (2048, 5)


def test_the_section_is_classified_live(seeded_app):
    r = _post(seeded_app, {"object_store": {"bucket": "b"}})
    assert r.status_code == 200, r.text
    assert r.json().get("restart_targets", []) == []
