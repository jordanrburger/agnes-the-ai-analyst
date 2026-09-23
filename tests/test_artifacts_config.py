"""Config resolvers for the Artifacts feature (spec
docs/superpowers/specs/2026-09-15-publications-design.md, §16-17;
renamed from Publications 2026-09-22): ``publications_config``,
``publications_object_store_config`` and ``publications_limits``. Same
env-overrides-yaml shape as every other resolver in
``app/instance_config.py`` (see ``distribution_object_store_config`` for
the pattern this mirrors), plus the `artifacts:`/`publications:` alias
resolution at the bottom of the file."""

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
        "summaries_llm_enabled": False,
        "summaries_suggest_per_minute": 10,
        "summaries_suggest_timeout_seconds": 60,
    }


def test_summary_suggest_limits_read_yaml_and_refuse_nonsense(monkeypatch):
    """The "Generate with AI" bounds: set values are honoured, a zero/negative
    or non-numeric one falls back to the default rather than disabling."""
    block = {"summaries": {"suggest_per_minute": 3, "suggest_timeout_seconds": "0"}}
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: block if k == ("artifacts",) else default)
    cfg = ic.publications_config()
    assert cfg["summaries_suggest_per_minute"] == 3
    assert cfg["summaries_suggest_timeout_seconds"] == 60


def test_summaries_llm_switch_reads_yaml_and_env(monkeypatch):
    """Wave 3: `artifacts.summaries.llm_enabled`, off by default, overridable
    by `AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED` in either direction."""
    monkeypatch.setattr(
        ic,
        "get_value",
        lambda *k, default=None: {"summaries": {"llm_enabled": True}} if k == ("artifacts",) else default,
    )
    monkeypatch.delenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", raising=False)
    monkeypatch.delenv("AGNES_PUBLICATIONS_SUMMARIES_LLM_ENABLED", raising=False)
    assert ic.publications_config()["summaries_llm_enabled"] is True
    monkeypatch.setenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", "0")
    assert ic.publications_config()["summaries_llm_enabled"] is False


def test_summaries_llm_switch_tolerates_a_malformed_block(monkeypatch):
    monkeypatch.setattr(
        ic, "get_value", lambda *k, default=None: {"summaries": "yes"} if k == ("artifacts",) else default
    )
    monkeypatch.delenv("AGNES_ARTIFACTS_SUMMARIES_LLM_ENABLED", raising=False)
    monkeypatch.delenv("AGNES_PUBLICATIONS_SUMMARIES_LLM_ENABLED", raising=False)
    assert ic.publications_config()["summaries_llm_enabled"] is False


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


# ── artifacts/publications rename alias (2026-09-22) ────────────────────────


def test_artifacts_env_var_is_read_as_primary_name(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    monkeypatch.setenv("AGNES_ARTIFACTS_ENABLED", "1")
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "hub.example.com")
    cfg = ic.publications_config()
    assert cfg["enabled"] is True
    assert cfg["host"] == "hub.example.com"


def test_publications_env_var_still_works_as_alias(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    monkeypatch.setenv("AGNES_PUBLICATIONS_ENABLED", "1")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "hub.example.com")
    cfg = ic.publications_config()
    assert cfg["enabled"] is True
    assert cfg["host"] == "hub.example.com"


def test_artifacts_env_var_wins_over_publications_alias(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    monkeypatch.setenv("AGNES_ARTIFACTS_HOST", "new.example.com")
    monkeypatch.setenv("AGNES_PUBLICATIONS_HOST", "old.example.com")
    cfg = ic.publications_config()
    assert cfg["host"] == "new.example.com"


def test_yaml_publications_block_still_works_as_alias(monkeypatch):
    def fake_get_value(*keys, default=None):
        if keys == ("artifacts",):
            return None
        if keys == ("publications",):
            return {"enabled": True, "host": "hub.example.com"}
        return default

    monkeypatch.setattr(ic, "get_value", fake_get_value)
    cfg = ic.publications_config()
    assert cfg["enabled"] is True
    assert cfg["host"] == "hub.example.com"


def test_warn_publications_config_alias_fires_on_old_yaml(monkeypatch):
    def fake_get_value(*keys, default=None):
        if keys == ("artifacts",):
            return None
        if keys == ("publications",):
            return {"enabled": True}
        return default

    monkeypatch.setattr(ic, "get_value", fake_get_value)
    assert ic.warn_publications_config_alias() is True


def test_warn_publications_config_alias_silent_on_new_names(monkeypatch):
    def fake_get_value(*keys, default=None):
        if keys == ("artifacts",):
            return {"enabled": True}
        return default

    monkeypatch.setattr(ic, "get_value", fake_get_value)
    assert ic.warn_publications_config_alias() is False


def test_warn_publications_config_alias_silent_when_nothing_configured(monkeypatch):
    monkeypatch.setattr(ic, "get_value", lambda *k, default=None: default)
    assert ic.warn_publications_config_alias() is False
