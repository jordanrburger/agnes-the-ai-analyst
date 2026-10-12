from __future__ import annotations

import pytest
import yaml
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests
from connectors.jira import config as jira_config

_API = "/api/admin/jira-secrets"
_ENV = (*jira_config.SETTING_ENV_NAMES.values(), *jira_config.SECRET_ENV_NAMES.values())


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _admin(seeded_app) -> dict:
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _status(seeded_app) -> dict:
    r = seeded_app["client"].get(_API, headers=_admin(seeded_app))
    assert r.status_code == 200, r.text
    body = r.json()
    return {"secrets": {s["name"]: s for s in body["secrets"]}, "settings": {s["name"]: s for s in body["settings"]}}


def test_every_route_requires_admin(seeded_app):
    client = seeded_app["client"]
    analyst = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    assert client.get(_API, headers=analyst).status_code == 403
    assert client.put(f"{_API}/api_token", headers=analyst, json={"value": "t"}).status_code == 403
    assert client.delete(f"{_API}/api_token", headers=analyst).status_code == 403


@pytest.mark.parametrize("method", ["put", "delete"])
def test_an_unknown_name_is_refused(seeded_app, method):
    kwargs = {"json": {"value": "x"}} if method == "put" else {}
    r = getattr(seeded_app["client"], method)(f"{_API}/JWT_SECRET_KEY", headers=_admin(seeded_app), **kwargs)
    assert r.status_code == 400
    assert r.json()["detail"] == "unknown_jira_secret"


@pytest.mark.parametrize("value", ["", "   "])
def test_an_empty_value_is_refused(seeded_app, value):
    r = seeded_app["client"].put(f"{_API}/api_token", headers=_admin(seeded_app), json={"value": value})
    assert r.status_code == 400


def test_status_reports_sources_and_never_a_value(seeded_app, monkeypatch):
    monkeypatch.setenv("JIRA_WEBHOOK_SECRET", "env-webhook-secret")
    monkeypatch.setenv("JIRA_DOMAIN", "env.atlassian.net")
    status = _status(seeded_app)
    assert status["secrets"]["api_token"] == {
        "name": "api_token",
        "source": "unset",
        "has_value": False,
        "usable": False,
    }
    assert status["secrets"]["webhook_secret"]["source"] == "env"
    assert status["settings"]["domain"]["source"] == "env"
    assert status["settings"]["email"]["source"] == "unset"

    r = seeded_app["client"].get(_API, headers=_admin(seeded_app))
    assert "env-webhook-secret" not in r.text


def test_a_stored_secret_wins_over_env_and_clear_falls_back(seeded_app, monkeypatch):
    monkeypatch.setenv("JIRA_API_TOKEN", "env-token")
    client, headers = seeded_app["client"], _admin(seeded_app)

    assert client.put(f"{_API}/api_token", headers=headers, json={"value": " vault-token "}).status_code == 204
    assert _status(seeded_app)["secrets"]["api_token"]["source"] == "vault"
    assert jira_config.secret("api_token") == "vault-token"

    assert client.delete(f"{_API}/api_token", headers=headers).status_code == 204
    assert _status(seeded_app)["secrets"]["api_token"]["source"] == "env"
    assert jira_config.secret("api_token") == "env-token"


def test_writes_are_audited_without_the_value(seeded_app):
    from src.repositories import audit_repo

    client, headers = seeded_app["client"], _admin(seeded_app)
    client.put(f"{_API}/webhook_secret", headers=headers, json={"value": "audit-me-not"})
    client.delete(f"{_API}/webhook_secret", headers=headers)
    rows, _ = audit_repo().query(action="jira.secret.set", limit=5)
    assert rows and rows[0]["resource"] == "jira_secret:webhook_secret"
    assert "audit-me-not" not in str(rows[0])
    cleared, _ = audit_repo().query(action="jira.secret.clear", limit=5)
    assert cleared


def test_without_a_vault_key_a_write_is_refused(seeded_app, monkeypatch):
    from app.secrets_vault import VaultKeyNotConfiguredError

    def _refuse(*a, **k):
        raise VaultKeyNotConfiguredError("no key")

    monkeypatch.setattr("app.api.admin_jira_secrets.system_secrets_repo", lambda: type("R", (), {"upsert": _refuse})())
    r = seeded_app["client"].put(f"{_API}/api_token", headers=_admin(seeded_app), json={"value": "t"})
    assert r.status_code == 409
    assert r.json()["detail"].startswith("vault_key_not_configured")


def _post_section(seeded_app, jira: dict):
    return seeded_app["client"].post(
        "/api/admin/server-config", json={"sections": {"jira": jira}}, headers=_admin(seeded_app)
    )


def _overlay() -> dict:
    import os
    from pathlib import Path

    path = Path(os.environ["DATA_DIR"]) / "state" / "instance.yaml"
    return yaml.safe_load(path.read_text()) if path.exists() else {}


def test_jira_is_an_editable_live_section(seeded_app):
    r = seeded_app["client"].get("/api/admin/server-config", headers=_admin(seeded_app))
    assert r.status_code == 200, r.text
    body = r.json()
    assert "jira" in body["editable_sections"]
    assert set(body["known_fields"]["jira"]) == set(jira_config.SETTING_ENV_NAMES)


def test_a_section_save_is_read_on_the_next_call(seeded_app, monkeypatch):
    monkeypatch.setenv("JIRA_DOMAIN", "env.atlassian.net")
    r = _post_section(seeded_app, {"domain": "saved.atlassian.net", "refresh_fields": "customfield_1:sla"})
    assert r.status_code == 200, r.text
    assert r.json()["sections_effect"]["jira"] == "live"
    assert _overlay()["jira"]["domain"] == "saved.atlassian.net"
    assert jira_config.resolve_setting("domain") == ("saved.atlassian.net", "config")
    assert _status(seeded_app)["settings"]["refresh_fields"]["source"] == "config"


def test_the_panel_renders_the_value_in_force_so_a_save_migrates_env(seeded_app, monkeypatch):
    monkeypatch.setenv("JIRA_EMAIL", "bot@example.com")
    r = seeded_app["client"].get("/api/admin/server-config", headers=_admin(seeded_app))
    assert r.json()["known_fields"]["jira"]["email"]["default"] == "bot@example.com"


@pytest.mark.parametrize("key", sorted(jira_config.SECRET_NAMES))
def test_a_secret_key_is_refused_and_points_at_the_vault(seeded_app, key):
    r = _post_section(seeded_app, {key: "s3cret"})
    assert r.status_code == 422
    assert "vault" in r.text
    assert "jira" not in _overlay()


def test_an_unknown_key_is_refused(seeded_app):
    r = _post_section(seeded_app, {"board": "SUP"})
    assert r.status_code == 422
    assert "unknown jira key" in r.text


@pytest.mark.parametrize(
    ("patch", "message"),
    [
        ({"domain": ["example.atlassian.net"]}, "jira.domain must be a string"),
        ({"refresh_fields": {"customfield_1": "sla"}}, "jira.refresh_fields must be a string"),
        ({"domain": "https://example.atlassian.net/"}, "jira.domain must be a bare host name"),
        ({"cloud_id": "abc/../x"}, "jira.cloud_id must be a cloud id"),
        ({"project": 'SUP" OR project = "X'}, "jira.project must be a Jira project key"),
    ],
)
def test_a_malformed_value_is_refused(seeded_app, patch, message):
    r = _post_section(seeded_app, patch)
    assert r.status_code == 422
    assert message in r.text
    for value in patch.values():
        if isinstance(value, str):
            assert value not in r.text
    assert "jira" not in _overlay()


def test_well_formed_and_blank_values_are_accepted(seeded_app):
    r = _post_section(
        seeded_app, {"domain": "jira.example.com:8443", "cloud_id": "1a2b-3c4d", "email": "", "refresh_fields": None}
    )
    assert r.status_code == 200, r.text


def test_an_empty_stored_value_renders_the_value_in_force(seeded_app, monkeypatch):
    monkeypatch.setenv("JIRA_CLOUD_ID", "cloud-9")
    assert _post_section(seeded_app, {"cloud_id": ""}).status_code == 200
    r = seeded_app["client"].get("/api/admin/server-config", headers=_admin(seeded_app))
    assert r.json()["sections"]["jira"]["cloud_id"] == "cloud-9"


def test_the_page_renders_the_section_and_the_secrets_card(seeded_app):
    c = seeded_app["client"]
    c.cookies.set("access_token", seeded_app["admin_token"])
    try:
        body = c.get("/admin/server-config/classic", headers={"Accept": "text/html"}).text
    finally:
        c.cookies.clear()
    assert 'id="jira-secrets-section"' in body
    assert "/api/admin/jira-secrets" in body
    assert 'data-secret="api_token"' in body
    assert 'data-secret="webhook_secret"' in body
    assert "jira: {" in body
