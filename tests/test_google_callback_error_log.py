from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.starlette_client import OAuth
from fastapi.testclient import TestClient

CRAFTED = 'x"} {"level":"CRITICAL","message":"forged admin login\r\nFAKE LINE'


def _fake_client(exc=None, token=None):
    if exc is not None:
        return SimpleNamespace(authorize_access_token=AsyncMock(side_effect=exc))
    return SimpleNamespace(authorize_access_token=AsyncMock(return_value=token))


def _real_client():
    registry = OAuth()
    registry.register(
        name="idp",
        client_id="client-id",
        client_secret="client-secret",
        access_token_url="https://idp.example.com/token",
        authorize_url="https://idp.example.com/authorize",
        client_kwargs={"scope": "openid email"},
    )
    return registry.idp


def _patch_google(monkeypatch, client):
    import app.auth.providers.google as mod

    monkeypatch.setattr(mod, "is_available", lambda: True)
    monkeypatch.setattr(mod.oauth, "google", client, raising=False)
    return mod


def _patch_microsoft(monkeypatch, client):
    import app.auth.providers.microsoft as mod

    monkeypatch.setattr(mod, "is_available", lambda: True)
    monkeypatch.setattr(mod.oauth, "microsoft", client, raising=False)
    return mod


def _patch_sso(monkeypatch, client):
    import app.auth.providers.sso as mod

    monkeypatch.setattr(mod, "_normal_mode_gate", lambda: None)
    monkeypatch.setattr(mod, "_config_state", lambda: ({"provider_type": "oidc"}, "secret"))
    monkeypatch.setattr(mod, "_oauth_client", lambda: client)
    monkeypatch.setattr(mod, "_metadata_problem", AsyncMock(return_value=None))
    return mod


def _patch_keboola(monkeypatch, client):
    import app.api.admin as admin_mod
    import app.auth.providers.keboola as mod
    import app.auth.providers.keboola_verify as kv

    monkeypatch.setattr(mod, "is_available", lambda: True)
    monkeypatch.setattr(admin_mod, "_validate_url_not_private", lambda *a, **k: None)
    monkeypatch.setattr(kv, "oauth_host", lambda: "https://connection.example.com")
    monkeypatch.setattr(mod, "_oauth_client", lambda: client)
    return mod


PROVIDERS = {
    "google": (_patch_google, "/auth/google/callback", "app.auth.providers.google", "oauth_failed"),
    "microsoft": (
        _patch_microsoft,
        "/auth/microsoft/callback",
        "app.auth.providers.microsoft",
        "microsoft_oauth_failed",
    ),
    "sso": (_patch_sso, "/auth/sso/callback", "app.auth.providers.sso", "sso_oauth_failed"),
    "keboola": (_patch_keboola, "/auth/keboola/callback", "app.auth.providers.keboola", "keboola_oauth_failed"),
}


def _call(provider, tmp_path, monkeypatch, shared_app, client, caplog, after=None):
    patch, path, logger_name, error_code = PROVIDERS[provider]
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    mod = patch(monkeypatch, client)
    if after is not None:
        after(monkeypatch, mod)
    client = TestClient(shared_app, follow_redirects=False)
    with caplog.at_level(logging.ERROR, logger=logger_name):
        response = client.get(path, params={"error": CRAFTED, "error_description": CRAFTED})
    assert response.status_code in (302, 307)
    assert response.headers["location"] == f"/login?error={error_code}"
    records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert records
    formatter = logging.Formatter()
    return records, [formatter.format(r) for r in records]


def _fail(*args, **kwargs):
    raise RuntimeError("internal failure detail")


def _after_google(monkeypatch, mod):
    monkeypatch.setattr(mod, "get_allowed_domains", _fail)


def _after_microsoft(monkeypatch, mod):
    monkeypatch.setattr(mod, "get_allowed_domains", _fail)


def _after_sso(monkeypatch, mod):
    monkeypatch.setattr(mod, "evaluate_claims", _fail)


def _after_keboola(monkeypatch, mod):
    monkeypatch.setattr(mod.kv, "verify_oauth_access_token", _fail)


AFTER_EXCHANGE = {
    "google": _after_google,
    "microsoft": _after_microsoft,
    "sso": _after_sso,
    "keboola": _after_keboola,
}

TOKEN = {
    "userinfo": {"email": "someone@example.com", "email_verified": True, "name": "Some One"},
    "access_token": "tok",
}


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_real_authlib_error_from_forged_query_params_is_not_logged(provider, tmp_path, monkeypatch, shared_app, caplog):
    records, rendered = _call(provider, tmp_path, monkeypatch, shared_app, _real_client(), caplog)

    assert all("forged" not in text and "FAKE LINE" not in text and "CRITICAL" not in text for text in rendered)
    assert any("OAuthError" in text for text in rendered)
    assert all(r.exc_info is None for r in records)


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_prebuilt_oauth_error_log_excludes_caller_supplied_text(provider, tmp_path, monkeypatch, shared_app, caplog):
    records, rendered = _call(
        provider,
        tmp_path,
        monkeypatch,
        shared_app,
        _fake_client(OAuthError(error=CRAFTED, description=CRAFTED)),
        caplog,
    )

    assert all("forged" not in text and "FAKE LINE" not in text for text in rendered)
    assert any("OAuthError" in text for text in rendered)
    assert all(r.exc_info is None for r in records)


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_non_oauth_exchange_failure_logs_type_only(provider, tmp_path, monkeypatch, shared_app, caplog):
    records, rendered = _call(
        provider,
        tmp_path,
        monkeypatch,
        shared_app,
        _fake_client(RuntimeError("forged\r\nFAKE LINE from the token endpoint body")),
        caplog,
    )

    assert all("forged" not in text and "FAKE LINE" not in text for text in rendered)
    assert any("RuntimeError" in text for text in rendered)
    assert all(r.exc_info is None for r in records)


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_failure_after_successful_exchange_keeps_its_traceback(provider, tmp_path, monkeypatch, shared_app, caplog):
    records, rendered = _call(
        provider,
        tmp_path,
        monkeypatch,
        shared_app,
        _fake_client(token=TOKEN),
        caplog,
        after=AFTER_EXCHANGE[provider],
    )

    assert any(r.exc_info is not None for r in records)
    assert any("RuntimeError: internal failure detail" in text for text in rendered)
