"""``app.startup_guards.validate_publications`` — refuse to boot with
`publications.enabled` but no host, no bucket, no boto3 or a DuckDB
app-state backend (spec §17)."""

import pytest

from app import startup_guards as sg


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": False, "host": ""})
    sg.validate_publications()


def test_enabled_without_host_and_bucket_fails(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": True, "host": ""})
    monkeypatch.setattr("app.instance_config.publications_object_store_config", lambda: None)
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_publications()
    msg = str(exc.value)
    assert "publications_misconfigured" in msg and "publications.host" in msg and "bucket" in msg


def test_enabled_with_host_and_bucket_but_duckdb_backend_fails(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.publications_object_store_config",
        lambda: {"bucket": "pubs", "prefix": "agnes/publications"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: False)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_publications()
    assert "Postgres" in str(exc.value)


def test_enabled_and_fully_configured_is_noop(monkeypatch):
    monkeypatch.setattr("app.instance_config.publications_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.publications_object_store_config",
        lambda: {"bucket": "pubs", "prefix": "agnes/publications"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    sg.validate_publications()
