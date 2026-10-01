import logging

import pytest

from app import instance_config as ic

ACCESS = ic.ARTIFACTS_STORE_ACCESS_KEY_VAULT_NAME
SECRET = ic.ARTIFACTS_STORE_SECRET_KEY_VAULT_NAME


class FakeVault:
    def __init__(self, rows=None, unreadable=()):
        self.rows = dict(rows or {})
        self.unreadable = set(unreadable)
        self.reads = 0

    def get(self, name):
        self.reads += 1
        if name in self.unreadable:
            return None
        return self.rows.get(name)

    def has(self, name):
        return name in self.rows or name in self.unreadable

    def get_many(self, names):
        self.reads += 1
        return {n: (None if n in self.unreadable else self.rows[n]) for n in names if self.has(n)}


@pytest.fixture
def vault(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LEGACY_AK", "env-ak")
    monkeypatch.setenv("LEGACY_SK", "env-sk")
    monkeypatch.setenv("AGNES_ARTIFACTS_OBJECT_STORE_ACCESS_KEY_ENV", "LEGACY_AK")
    monkeypatch.setenv("AGNES_ARTIFACTS_OBJECT_STORE_SECRET_KEY_ENV", "LEGACY_SK")
    fake = FakeVault()
    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: fake)
    ic.reset_artifacts_object_store_credentials_cache()
    yield fake
    ic.reset_artifacts_object_store_credentials_cache()


def test_undecryptable_vault_row_is_invalid_and_never_falls_back_to_env(vault, caplog):
    vault.rows[ACCESS] = "vault-ak"
    vault.unreadable.add(SECRET)

    with caplog.at_level(logging.WARNING, logger="app.instance_config"):
        creds = ic.artifacts_object_store_credentials()

    assert (creds.source, creds.access_key, creds.secret_key) == ("invalid", None, None)
    assert any(SECRET in r.getMessage() for r in caplog.records)


def test_both_rows_undecryptable_is_invalid(vault):
    vault.unreadable.update({ACCESS, SECRET})

    assert ic.artifacts_object_store_credentials().source == "invalid"


def test_resolved_pair_is_cached_between_calls(vault):
    vault.rows.update({ACCESS: "ak-1", SECRET: "sk-1"})

    first = ic.artifacts_object_store_credentials()
    reads_after_first = vault.reads
    second = ic.artifacts_object_store_credentials()

    assert first == second and first.access_key == "ak-1"
    assert vault.reads == reads_after_first


def test_rotation_is_seen_once_the_cache_ages_out(vault, monkeypatch):
    vault.rows.update({ACCESS: "ak-1", SECRET: "sk-1"})
    assert ic.artifacts_object_store_credentials().access_key == "ak-1"

    vault.rows.update({ACCESS: "ak-2", SECRET: "sk-2"})
    monkeypatch.setattr(ic, "ARTIFACTS_STORE_CREDENTIALS_CACHE_TTL_S", 0.0)

    assert ic.artifacts_object_store_credentials().access_key == "ak-2"


def test_reset_drops_the_cached_pair(vault):
    vault.rows.update({ACCESS: "ak-1", SECRET: "sk-1"})
    ic.artifacts_object_store_credentials()
    vault.rows.update({ACCESS: "ak-2", SECRET: "sk-2"})

    ic.reset_artifacts_object_store_credentials_cache()

    assert ic.artifacts_object_store_credentials().access_key == "ak-2"


def test_store_reset_also_drops_the_cached_pair(vault):
    from src.artifacts.store import reset_artifacts_object_store_cache

    vault.rows.update({ACCESS: "ak-1", SECRET: "sk-1"})
    ic.artifacts_object_store_credentials()
    vault.rows.update({ACCESS: "ak-2", SECRET: "sk-2"})

    reset_artifacts_object_store_cache()

    assert ic.artifacts_object_store_credentials().access_key == "ak-2"


def _configure(monkeypatch, backend, settings):
    monkeypatch.setattr(ic, "artifacts_object_store_backend", lambda: backend)
    monkeypatch.setattr(ic, "artifacts_object_store_config", lambda: settings)


@pytest.mark.parametrize(
    ("backend", "settings", "expected"),
    [
        ("gcs", {"backend": "gcs", "bucket": "pubs", "prefix": "p"}, "adc"),
        ("local", {"backend": "local", "root": "/srv/store", "prefix": "p"}, "none"),
        ("gcs", None, "adc"),
        ("azure", {"backend": "azure", "bucket": "pubs", "prefix": "p"}, "not_configured"),
        ("azure", None, "not_configured"),
    ],
)
def test_credential_source_follows_the_active_backend(vault, monkeypatch, backend, settings, expected):
    vault.rows.update({ACCESS: "ak", SECRET: "sk"})
    _configure(monkeypatch, backend, settings)

    assert ic.artifacts_object_store_credential_source() == expected


def test_credential_source_for_s3_is_the_key_chain(vault, monkeypatch):
    _configure(monkeypatch, "s3", {"backend": "s3", "bucket": "pubs", "prefix": "p"})

    assert ic.artifacts_object_store_credential_source() == "legacy_env"
    vault.rows.update({ACCESS: "ak", SECRET: "sk"})
    assert ic.artifacts_object_store_credential_source() == "vault"


def test_credential_source_for_s3_without_bucket_still_reports_the_key_chain(vault, monkeypatch):
    vault.rows.update({ACCESS: "ak", SECRET: "sk"})
    _configure(monkeypatch, "s3", None)

    assert ic.artifacts_object_store_credential_source() == "vault"
