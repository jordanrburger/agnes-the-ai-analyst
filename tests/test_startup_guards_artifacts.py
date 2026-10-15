"""``app.startup_guards.validate_artifacts`` — refuse to boot with
`artifacts.enabled` but no host, no bucket, no boto3 or a DuckDB
app-state backend (spec §17)."""

import pytest

from app import startup_guards as sg


def test_disabled_is_noop(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": False, "host": ""})
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    monkeypatch.setattr(sg, "_use_pg", lambda: False)
    assert sg.validate_artifacts() is None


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
    assert sg._artifacts_object_store_problems({"bucket": "pubs", "prefix": "agnes/artifacts"}) == []
    assert sg.validate_artifacts() is None


def test_local_backend_needs_no_bucket_and_no_boto3(monkeypatch, tmp_path):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"backend": "local", "root": str(tmp_path / "blobs"), "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr("src.object_store.boto3", None)
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    settings = {"backend": "local", "root": str(tmp_path / "blobs"), "prefix": "agnes/artifacts"}
    assert sg._artifacts_object_store_problems(settings) == []
    assert sg.validate_artifacts() is None


def test_local_backend_with_an_unusable_root_fails(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"backend": "local", "root": str(blocker), "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_artifacts()
    assert "artifacts.object_store.root" in str(exc.value)


def test_s3_backend_still_needs_boto3(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"backend": "s3", "bucket": "pubs", "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr("src.object_store.boto3", None)
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_artifacts()
    assert "boto3" in str(exc.value)


def test_unknown_backend_is_refused(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"backend": "ftp", "bucket": "pubs", "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_artifacts()
    msg = str(exc.value)
    assert "artifacts.object_store.backend" in msg and "'ftp'" in msg and "local" in msg and "s3" in msg


@pytest.mark.parametrize("var", ["AGNES_ARTIFACTS_OBJECT_STORE_BACKEND", "AGNES_ARTIFACTS_OBJECT_STORE_ROOT"])
def test_an_ignored_backend_or_root_env_var_is_warned_about(monkeypatch, caplog, var):
    monkeypatch.setenv(var, "local")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"bucket": "pubs", "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with caplog.at_level("WARNING", logger="app.startup_guards"):
        sg.validate_artifacts()
    assert var in caplog.text and "instance.yaml" in caplog.text


def test_an_ignored_backend_env_var_is_named_in_the_boot_failure(monkeypatch):
    monkeypatch.setenv("AGNES_ARTIFACTS_OBJECT_STORE_BACKEND", "local")
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr("app.instance_config.artifacts_object_store_config", lambda: None)
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with pytest.raises(sg.DeploymentConfigError) as exc:
        sg.validate_artifacts()
    assert "AGNES_ARTIFACTS_OBJECT_STORE_BACKEND" in str(exc.value)


def test_no_warning_without_the_env_vars(monkeypatch, caplog):
    monkeypatch.delenv("AGNES_ARTIFACTS_OBJECT_STORE_BACKEND", raising=False)
    monkeypatch.delenv("AGNES_ARTIFACTS_OBJECT_STORE_ROOT", raising=False)
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"enabled": True, "host": "hub.example.com"})
    monkeypatch.setattr(
        "app.instance_config.artifacts_object_store_config",
        lambda: {"bucket": "pubs", "prefix": "agnes/artifacts"},
    )
    monkeypatch.setattr(sg, "_use_pg", lambda: True)
    with caplog.at_level("WARNING", logger="app.startup_guards"):
        sg.validate_artifacts()
    assert "AGNES_ARTIFACTS_OBJECT_STORE" not in caplog.text
