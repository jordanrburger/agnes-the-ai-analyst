import pytest
from cryptography.fernet import Fernet

from app import instance_config
from connectors.jira import config as jira_config

_ALL_ENV = (*jira_config.SETTING_ENV_NAMES.values(), *jira_config.SECRET_ENV_NAMES.values())


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    for name in _ALL_ENV:
        monkeypatch.delenv(name, raising=False)
    _reset_ephemeral_key_for_tests()
    jira_config._warned.clear()
    yield
    _reset_ephemeral_key_for_tests()


@pytest.fixture
def instance_yaml(monkeypatch):
    sections: dict = {}
    monkeypatch.setattr(instance_config, "load_instance_config", lambda: sections)
    return sections


def _store(name: str, value: str) -> None:
    from src.repositories import system_secrets_repo

    system_secrets_repo().upsert(jira_config.VAULT_KEYS[name], value)


def test_unset_everywhere(instance_yaml):
    assert jira_config.resolve_setting("domain") == ("", "unset")
    assert jira_config.resolve_secret("api_token") == ("", "unset")
    settings = jira_config.load_settings()
    assert not settings.is_configured()
    assert settings.missing() == ["jira.domain", "jira.email", "jira/api_token"]


def test_setting_falls_back_to_env(instance_yaml, monkeypatch):
    monkeypatch.setenv("JIRA_DOMAIN", " env.atlassian.net ")
    assert jira_config.resolve_setting("domain") == ("env.atlassian.net", "env")


def test_instance_yaml_wins_over_env(instance_yaml, monkeypatch):
    monkeypatch.setenv("JIRA_DOMAIN", "env.atlassian.net")
    instance_yaml["jira"] = {"domain": "yaml.atlassian.net"}
    assert jira_config.resolve_setting("domain") == ("yaml.atlassian.net", "config")


def test_blank_instance_yaml_value_falls_through_to_env(instance_yaml, monkeypatch):
    monkeypatch.setenv("JIRA_EMAIL", "bot@example.com")
    instance_yaml["jira"] = {"email": "   "}
    assert jira_config.resolve_setting("email") == ("bot@example.com", "env")


def test_secret_falls_back_to_env(instance_yaml, monkeypatch):
    monkeypatch.setenv("JIRA_API_TOKEN", "env-token")
    assert jira_config.resolve_secret("api_token") == ("env-token", "env")
    assert jira_config.secret_status("api_token") == ("env", True)


def test_vault_wins_over_env(instance_yaml, monkeypatch):
    monkeypatch.setenv("JIRA_WEBHOOK_SECRET", "env-secret")
    _store("webhook_secret", "vault-secret")
    assert jira_config.resolve_secret("webhook_secret") == ("vault-secret", "vault")
    assert jira_config.webhook_secret() == "vault-secret"


def test_secret_is_never_read_from_instance_yaml(instance_yaml):
    instance_yaml["jira"] = {"api_token": "yaml-token", "webhook_secret": "yaml-secret"}
    assert jira_config.secret("api_token") == ""
    assert jira_config.secret("webhook_secret") == ""


def test_vault_write_takes_effect_on_next_call(instance_yaml):
    assert jira_config.secret("api_token") == ""
    _store("api_token", "rotated")
    assert jira_config.secret("api_token") == "rotated"


def test_undecryptable_vault_row_reports_vault_unusable(instance_yaml, monkeypatch):
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    _store("api_token", "stored-under-old-key")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    assert jira_config.secret("api_token") == ""
    assert jira_config.secret_status("api_token") == ("vault", False)


def test_undecryptable_vault_row_never_falls_back_to_env(instance_yaml, monkeypatch):
    from app.secrets_vault import _reset_ephemeral_key_for_tests

    monkeypatch.setenv("JIRA_WEBHOOK_SECRET", "retired-env-secret")
    _store("webhook_secret", "rotated-vault-secret")
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    assert jira_config.resolve_secret("webhook_secret") == ("", "vault")
    assert jira_config.webhook_secret() == ""


def test_failed_vault_lookup_never_falls_back_to_env(instance_yaml, monkeypatch):
    import src.repositories as repositories

    def _unreachable():
        raise RuntimeError("database unreachable")

    monkeypatch.setenv("JIRA_WEBHOOK_SECRET", "retired-env-secret")
    monkeypatch.setattr(repositories, "system_secrets_repo", _unreachable)
    assert jira_config.resolve_secret("webhook_secret") == ("", "vault")
    assert jira_config.secret_status("webhook_secret") == ("vault", False)


def test_env_secret_is_used_byte_for_byte(instance_yaml, monkeypatch):
    monkeypatch.setenv("JIRA_WEBHOOK_SECRET", " secret-with-spaces ")
    assert jira_config.webhook_secret() == " secret-with-spaces "


def test_load_settings_combines_sources(instance_yaml, monkeypatch):
    instance_yaml["jira"] = {"domain": "yaml.atlassian.net", "cloud_id": "cloud-1"}
    monkeypatch.setenv("JIRA_EMAIL", "bot@example.com")
    _store("api_token", "vault-token")
    settings = jira_config.load_settings()
    assert settings == jira_config.JiraSettings(
        domain="yaml.atlassian.net", email="bot@example.com", api_token="vault-token", cloud_id="cloud-1"
    )
    assert settings.is_configured()


def test_unknown_names_are_refused():
    with pytest.raises(ValueError):
        jira_config.setting("api_token")
    with pytest.raises(ValueError):
        jira_config.secret("domain")


def test_service_is_rebuilt_when_settings_change(instance_yaml, monkeypatch):
    from connectors.jira import service as svc

    monkeypatch.setattr(svc, "_jira_service", None)
    instance_yaml["jira"] = {"domain": "one.atlassian.net", "email": "bot@example.com"}
    _store("api_token", "token-1")
    first = svc.get_jira_service()
    assert first.is_configured()
    assert svc.get_jira_service() is first

    _store("api_token", "token-2")
    second = svc.get_jira_service()
    assert second is not first
    assert second.api_token == "token-2"

    instance_yaml["jira"]["cloud_id"] = "cloud-1"
    assert svc.get_jira_service().cloud_id == "cloud-1"


def test_refresh_fields_read_from_instance_yaml(instance_yaml, monkeypatch):
    from connectors.jira.service import organization_detail_fields, refresh_fields

    monkeypatch.setenv("JIRA_REFRESH_FIELDS", "customfield_1:from_env")
    instance_yaml["jira"] = {"refresh_fields": "customfield_2:first_response", "org_detail_fields": "38:tier"}
    assert refresh_fields() == [("customfield_2", "first_response")]
    assert organization_detail_fields() == [("38", "tier")]


def test_scripts_load_config_from_instance_yaml_and_vault(instance_yaml):
    from connectors.jira.scripts import backfill_sla, consistency_check

    instance_yaml["jira"] = {"domain": "yaml.atlassian.net", "email": "bot@example.com", "cloud_id": "cloud-9"}
    _store("api_token", "vault-token")
    loaded = backfill_sla.load_config()
    assert loaded["email"] == "bot@example.com"
    assert loaded["api_token"] == "vault-token"
    assert loaded["base_url"] == "https://api.atlassian.com/ex/jira/cloud-9/rest/api/3"
    checker = consistency_check.Config.from_env()
    assert (checker.jira_domain, checker.jira_api_token) == ("yaml.atlassian.net", "vault-token")


def test_scripts_refuse_when_unconfigured(instance_yaml):
    from connectors.jira.scripts import backfill_sla

    with pytest.raises(ValueError, match="jira.domain, jira.email, jira/api_token"):
        backfill_sla.load_config()


def test_parquet_dir_defaults_to_the_served_extract_layout(monkeypatch, tmp_path):
    monkeypatch.delenv("JIRA_PARQUET_DIR", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert jira_config.parquet_dir() == tmp_path / "extracts" / "jira" / "data"


def test_parquet_dir_keeps_an_explicit_override(monkeypatch, tmp_path):
    monkeypatch.setenv("JIRA_PARQUET_DIR", str(tmp_path / "legacy"))
    assert jira_config.parquet_dir() == tmp_path / "legacy"


def test_project_reads_instance_yaml_before_env(instance_yaml, monkeypatch):
    monkeypatch.setenv("JIRA_PROJECT", "ENVPROJ")
    assert jira_config.resolve_setting("project") == ("ENVPROJ", "env")
    instance_yaml["jira"] = {"project": "SUPPORT"}
    assert jira_config.resolve_setting("project") == ("SUPPORT", "config")


@pytest.mark.parametrize("source", ["yaml", "env"])
def test_a_malformed_project_key_is_refused_from_any_source(instance_yaml, monkeypatch, source):
    injected = 'SUP" OR project = "X'
    if source == "yaml":
        instance_yaml["jira"] = {"project": injected}
    else:
        monkeypatch.setenv("JIRA_PROJECT", injected)
    with pytest.raises(ValueError, match="not a Jira project key"):
        jira_config.project_key()


def test_consistency_config_refuses_a_malformed_project(instance_yaml):
    from connectors.jira.scripts import consistency_check

    instance_yaml["jira"] = {"domain": "x.atlassian.net", "email": "bot@example.com", "project": "a b"}
    _store("api_token", "vault-token")
    with pytest.raises(ValueError, match="not a Jira project key"):
        consistency_check.Config.from_env()


def test_parquet_dir_follows_the_orchestrators_data_dir_and_is_absolute(monkeypatch, tmp_path):
    from app.utils import get_data_dir

    monkeypatch.delenv("JIRA_PARQUET_DIR", raising=False)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    resolved = jira_config.parquet_dir()
    assert resolved.is_absolute()
    assert resolved == (get_data_dir() / "extracts" / "jira" / "data").resolve()
    monkeypatch.setenv("JIRA_PARQUET_DIR", "relative/parquet")
    assert jira_config.parquet_dir() == tmp_path / "relative" / "parquet"


def test_webhook_writer_and_poll_share_the_data_dir_default(monkeypatch):
    import importlib

    from connectors.jira import incremental_transform

    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.delenv("JIRA_PARQUET_DIR", raising=False)
    reloaded = importlib.reload(incremental_transform)
    try:
        assert reloaded.DEFAULT_OUTPUT_DIR.resolve() == jira_config.parquet_dir()
    finally:
        monkeypatch.undo()
        importlib.reload(incremental_transform)
