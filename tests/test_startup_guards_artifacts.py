"""``app.startup_guards.validate_artifacts`` — refuse to boot with
`artifacts.enabled` but no host, no bucket, no boto3 or a DuckDB
app-state backend (spec §17)."""

import pytest

from app import startup_guards as sg


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": False, "host": ""})
    sg.validate_artifacts()


def test_enabled_without_host_and_bucket_fails(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": ""})
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_artifacts()
    msg = str(exc.value)
    assert "artifacts_misconfigured" in msg and "artifacts.host" in msg and "bucket" in msg


def test_enabled_with_host_and_bucket_but_duckdb_backend_fails(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"bucket": "pubs", "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: False)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_artifacts()
    assert "Postgres" in str(exc.value)


def test_enabled_and_fully_configured_is_noop(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"bucket": "pubs", "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    sg.validate_artifacts()
