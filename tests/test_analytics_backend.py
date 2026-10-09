"""Tests for the analytics backend seam — resolution matrix + DuckLake
config accessors.

Contract behavior of the DuckLake session/catalog itself is out of scope
here (later task); this file is only about wiring — which backend name
wins (env vs. yaml vs. default) and where the catalog/data paths resolve
to when nothing/something explicit is configured.
"""

from __future__ import annotations

import pytest

from src.analytics_backend import (
    ducklake_catalog_dsn,
    ducklake_snapshot_retention_days,
    reset_analytics_backend_cache,
    resolve_analytics_backend_name,
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for var in (
        "AGNES_ANALYTICS_BACKEND",
        "AGNES_DUCKLAKE_CATALOG_DSN",
        "AGNES_DUCKLAKE_DATA_PATH",
        "DATA_DIR",
    ):
        monkeypatch.delenv(var, raising=False)
    reset_analytics_backend_cache()
    yield
    reset_analytics_backend_cache()


# --- resolution matrix -------------------------------------------------


def test_invalid_token_raises(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: None)
    monkeypatch.setenv("AGNES_ANALYTICS_BACKEND", "bogus")
    with pytest.raises(ValueError, match="bogus"):
        resolve_analytics_backend_name()


# --- ducklake_catalog_dsn() ---------------------------------------------


def test_catalog_dsn_explicit_env_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: None)
    monkeypatch.setenv("AGNES_DUCKLAKE_CATALOG_DSN", "postgresql://user:pw@host:5432/agnes")
    assert ducklake_catalog_dsn() == "postgresql://user:pw@host:5432/agnes"


def test_catalog_dsn_explicit_yaml_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: (
            "postgresql://user:pw@host:5432/agnes" if keys == ("ducklake", "catalog_dsn") else default
        ),
    )
    assert ducklake_catalog_dsn() == "postgresql://user:pw@host:5432/agnes"


def test_catalog_dsn_env_wins_over_yaml(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: "postgresql://yaml-host/agnes" if keys == ("ducklake", "catalog_dsn") else default,
    )
    monkeypatch.setenv("AGNES_DUCKLAKE_CATALOG_DSN", "postgresql://env-host/agnes")
    assert ducklake_catalog_dsn() == "postgresql://env-host/agnes"


# --- ducklake_data_path() -----------------------------------------------


# --- ducklake_snapshot_retention_days() ----------------------------------


def test_retention_zero_is_a_valid_override(monkeypatch):
    """0 means 'no retention grace' — a deliberate operator choice, not a
    typo to fall back from."""
    monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: None)
    monkeypatch.setenv("AGNES_DUCKLAKE_SNAPSHOT_RETENTION_DAYS", "0")
    assert ducklake_snapshot_retention_days() == 0


def test_retention_negative_falls_back_to_default(monkeypatch):
    monkeypatch.setattr("app.instance_config.get_value", lambda *a, **k: None)
    monkeypatch.setenv("AGNES_DUCKLAKE_SNAPSHOT_RETENTION_DAYS", "-5")
    assert ducklake_snapshot_retention_days() == 7
