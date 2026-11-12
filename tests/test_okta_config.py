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

    values = {
        "enabled": True,
        "domain": "ACME.okta.com ",
        "client_id": " 0oa1 ",
        "group_prefix": "agnes-",
        "admin_group": " 00gADM ",
    }
    monkeypatch.setattr(
        "app.instance_config.get_value",
        lambda *keys, default=None: values.get(keys[-1], default) if keys[:2] == ("group_sources", "okta") else default,
    )
    cfg = okta_config.load()
    assert (cfg.enabled, cfg.domain, cfg.client_id, cfg.group_prefix) == (True, "acme.okta.com", "0oa1", "agnes-")
    assert cfg.complete is True
    assert cfg.admin_group == "00gADM"
    values["enabled"] = False
    assert okta_config.load().enabled is False
    values["admin_group"] = ""
    assert okta_config.load().admin_group == ""


def test_admin_group_is_one_group_id_or_nothing():
    from app.auth.group_sources.okta_config import admin_group_error

    for accepted in ("", "00g27txmvahEr5b0B1d8", "grp-admin_1"):
        assert admin_group_error(accepted) is None
    for refused in ("Okta Admins", "00gA,00gB", "00gA 00gB", "00g/x", "g" * 65):
        assert admin_group_error(refused) is not None


def test_a_truthy_string_does_not_enable(monkeypatch):
    from app.auth.group_sources import okta_config

    monkeypatch.setattr(
        "app.instance_config.get_value", lambda *keys, default=None: "true" if keys[-1] == "enabled" else default
    )
    assert okta_config.load().enabled is False
