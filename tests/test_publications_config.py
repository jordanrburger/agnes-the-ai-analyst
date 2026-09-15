"""Config resolvers for the Publications feature (spec
docs/superpowers/specs/2026-09-15-publications-design.md, §16-17):
``publications_config``, ``publications_object_store_config`` and
``publications_limits``. Same env-overrides-yaml shape as every other
resolver in ``app/instance_config.py`` (see ``distribution_object_store_
config`` for the pattern this mirrors)."""

import pytest

from app import instance_config as ic


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for var in (
        "AGNES_PUBLICATIONS_ENABLED",
        "AGNES_PUBLICATIONS_HOST",
        "AGNES_PUBLICATIONS_EXTERNAL_ACCESS",
        "AGNES_PUBLICATIONS_OBJECT_STORE_BUCKET",
        "AGNES_PUBLICATIONS_OBJECT_STORE_PREFIX",
        "AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY_ENV",
        "AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY_ENV",
        "PUB_AK",
        "PUB_SK",
    ):
        monkeypatch.delenv(var, raising=False)


def test_publications_config_defaults(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    cfg = ic.publications_config()
    assert cfg == {
        "enabled": False,
        "host": "",
        "external_access": "allow",
        "default_visibility": "instance",
        "reader_menu_default": True,
        "upload_grace_seconds": 900,
        "invitation_ttl_days": 90,
    }


def test_publications_config_env_overrides_yaml(monkeypatch):
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *k, default=None: {"enabled": False, "host": "yaml.example.com"} if k == ("publications",) else default,
    )
    monkeypatch.setenv("AGNES_PUBLICATIONS_ENABLED", "1")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "hub.agnes.example.com")
    cfg = ic.publications_config()
    assert cfg["enabled"] is True and cfg["host"] == "hub.agnes.example.com"


def test_object_store_config_none_without_bucket(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    assert ic.publications_object_store_config() is None


def test_object_store_config_resolves_indirected_keys(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    monkeypatch.setenv("AGNES_PUBLICATIONS_OBJECT_STORE_BUCKET", "pubs")
    monkeypatch.setenv("AGNES_PUBLICATIONS_OBJECT_STORE_ACCESS_KEY_ENV", "PUB_AK")
    monkeypatch.setenv("AGNES_PUBLICATIONS_OBJECT_STORE_SECRET_KEY_ENV", "PUB_SK")
    monkeypatch.setenv("PUB_AK", "ak")
    monkeypatch.setenv("PUB_SK", "sk")
    cfg = ic.publications_object_store_config()
    assert cfg == {
        "bucket": "pubs",
        "endpoint_url": None,
        "prefix": "agnes/publications",
        "region": None,
        "access_key": "ak",
        "secret_key": "sk",
    }


def test_limits_defaults(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    lim = ic.publications_limits()
    assert lim["max_html_bytes"] == 31457280 and lim["max_versions_per_day"] == 200
    assert lim["max_comments_per_hour"] == 100 and lim["design_systems"]["max_components"] == 100
