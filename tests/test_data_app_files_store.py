from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests
from src import object_store as object_store_module
from src.data_apps import files_store


class _RecordingS3:
    def __init__(self, **kwargs):
        self.kwargs = kwargs


@pytest.fixture(autouse=True)
def _env(monkeypatch, duckdb_backend_pinned):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    monkeypatch.setattr(files_store, "S3ObjectStore", _RecordingS3)
    monkeypatch.setattr(object_store_module, "boto3", object())
    files_store.reset_files_object_store_cache()
    yield
    files_store.reset_files_object_store_cache()
    _reset_ephemeral_key_for_tests()


@pytest.fixture
def configure(tmp_path, monkeypatch, seeded_app):
    import yaml

    from app import instance_config

    def _apply(**object_store):
        state_dir = tmp_path / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "instance.yaml").write_text(yaml.dump({"data_apps": {"object_store": object_store}}))
        instance_config._instance_config = None

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    yield _apply
    instance_config._instance_config = None


def _vault():
    from src.repositories import system_secrets_repo

    return system_secrets_repo()


def test_no_bucket_means_unavailable(configure):
    configure()
    with pytest.raises(files_store.FilesStoreUnavailable) as exc:
        files_store.files_object_store()
    assert exc.value.reason == "object_store_not_configured"


def test_it_does_not_fall_back_to_the_artifacts_or_distribution_bucket(configure, tmp_path):
    import yaml

    from app import instance_config

    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "instance.yaml").write_text(
        yaml.dump(
            {
                "artifacts": {"object_store": {"bucket": "artifacts-bucket"}},
                "distribution": {"object_store": {"bucket": "dist-bucket"}},
            }
        )
    )
    instance_config._instance_config = None
    with pytest.raises(files_store.FilesStoreUnavailable) as exc:
        files_store.files_object_store()
    assert exc.value.reason == "object_store_not_configured"


def test_builds_from_config_and_vault_credentials(configure):
    configure(bucket="apps-files", prefix="p", endpoint_url="http://minio:9000", region="eu-1")
    _vault().upsert(files_store.VAULT_ACCESS_KEY, "AK")
    _vault().upsert(files_store.VAULT_SECRET_KEY, "SK")
    store = files_store.files_object_store()
    assert isinstance(store, _RecordingS3)
    assert store.kwargs == {
        "bucket": "apps-files",
        "prefix": "p",
        "endpoint_url": "http://minio:9000",
        "region": "eu-1",
        "access_key": "AK",
        "secret_key": "SK",
    }


def test_the_store_is_cached_until_config_or_credentials_change(configure):
    configure(bucket="b1")
    first = files_store.files_object_store()
    assert files_store.files_object_store() is first
    configure(bucket="b2")
    second = files_store.files_object_store()
    assert second is not first
    assert second.kwargs["bucket"] == "b2"
    _vault().upsert(files_store.VAULT_ACCESS_KEY, "AK")
    _vault().upsert(files_store.VAULT_SECRET_KEY, "SK")
    third = files_store.files_object_store()
    assert third is not second
    assert third.kwargs["access_key"] == "AK"
    _vault().upsert(files_store.VAULT_SECRET_KEY, "SK2")
    assert files_store.files_object_store().kwargs["secret_key"] == "SK2"


def test_no_vault_credentials_uses_the_ambient_chain(configure):
    configure(bucket="b1")
    store = files_store.files_object_store()
    assert store.kwargs["access_key"] is None
    assert store.kwargs["secret_key"] is None


def test_half_a_credential_pair_is_unavailable(configure):
    configure(bucket="b1")
    _vault().upsert(files_store.VAULT_ACCESS_KEY, "AK")
    with pytest.raises(files_store.FilesStoreUnavailable) as exc:
        files_store.files_object_store()
    assert exc.value.reason == "credentials_incomplete"


def test_an_undecryptable_credential_is_unavailable_not_ambient(configure, monkeypatch):
    configure(bucket="b1")
    _vault().upsert(files_store.VAULT_ACCESS_KEY, "AK")
    _vault().upsert(files_store.VAULT_SECRET_KEY, "SK")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    with pytest.raises(files_store.FilesStoreUnavailable) as exc:
        files_store.files_object_store()
    assert exc.value.reason == "credentials_unreadable"


def test_missing_boto3_is_unavailable(configure, monkeypatch):
    configure(bucket="b1")
    monkeypatch.setattr(object_store_module, "boto3", None)
    with pytest.raises(files_store.FilesStoreUnavailable) as exc:
        files_store.files_object_store()
    assert exc.value.reason == "boto3_not_installed"


def test_a_constructor_failure_is_unavailable_not_a_500(configure, monkeypatch):
    configure(bucket="b1")

    def _boom(**kwargs):
        raise ValueError("bad endpoint")

    monkeypatch.setattr(files_store, "S3ObjectStore", _boom)
    with pytest.raises(files_store.FilesStoreUnavailable) as exc:
        files_store.files_object_store()
    assert exc.value.reason == "object_store_invalid"
