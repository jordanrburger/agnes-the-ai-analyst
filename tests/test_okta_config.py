from __future__ import annotations

import pytest


@pytest.mark.parametrize("domain", ["acme.okta.com", "acme.oktapreview.com", "login.acme-corp.example"])
def test_valid_domains(domain):
    from app.auth.group_sources.okta_config import domain_error

    assert domain_error(domain) is None


@pytest.mark.parametrize(
    "domain",
    [
        "",
        "https://acme.okta.com",
        "acme.okta.com/path",
        "acme.okta.com:8443",
        "user@acme.okta.com",
        "Acme.Okta.com",
        " acme.okta.com",
        "localhost",
        "10.0.0.5",
        "169.254.169.254",
        "acme..okta.com",
        "-acme.okta.com",
    ],
)
def test_invalid_domains(domain):
    from app.auth.group_sources.okta_config import domain_error

    assert domain_error(domain) is not None


def test_load_reads_settings_on_every_call(monkeypatch):
    from app.auth.group_sources import okta_config

    values = {"enabled": True, "domain": "ACME.okta.com ", "client_id": " 0oa1 ", "group_prefix": "agnes-"}
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: values.get(keys[-1], default) if keys[:2] == ("group_sources", "okta") else default,
    )
    cfg = okta_config.load()
    assert (cfg.enabled, cfg.domain, cfg.client_id, cfg.group_prefix) == (True, "acme.okta.com", "0oa1", "agnes-")
    assert cfg.complete is True
    values["enabled"] = False
    assert okta_config.load().enabled is False


def test_defaults_are_off_and_incomplete(monkeypatch):
    from app.auth.group_sources import okta_config

    monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
    cfg = okta_config.load()
    assert (cfg.enabled, cfg.domain, cfg.client_id, cfg.group_prefix, cfg.complete) == (False, "", "", "", False)


def test_a_truthy_string_does_not_enable(monkeypatch):
    from app.auth.group_sources import okta_config

    monkeypatch.setattr(
        "app.instance_config.get_value", lambda *keys, default=None: "true" if keys[-1] == "enabled" else default
    )
    assert okta_config.load().enabled is False
