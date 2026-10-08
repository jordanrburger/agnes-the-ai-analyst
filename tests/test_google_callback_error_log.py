from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from authlib.integrations.base_client.errors import OAuthError
from fastapi.testclient import TestClient

CRAFTED = 'x"} {"level":"CRITICAL","message":"forged admin login\r\nFAKE LINE'


def _fake_client(exc):
    return SimpleNamespace(authorize_access_token=AsyncMock(side_effect=exc))


def _patch_google(monkeypatch, exc):
    import app.auth.providers.google as mod

    monkeypatch.setattr(mod, "is_available", lambda: True)
    monkeypatch.setattr(mod.oauth, "google", _fake_client(exc), raising=False)
    return mod


def _patch_microsoft(monkeypatch, exc):
    import app.auth.providers.microsoft as mod

    monkeypatch.setattr(mod, "is_available", lambda: True)
    monkeypatch.setattr(mod.oauth, "microsoft", _fake_client(exc), raising=False)
    return mod


def _patch_sso(monkeypatch, exc):
    import app.auth.providers.sso as mod

    monkeypatch.setattr(mod, "_normal_mode_gate", lambda: None)
    monkeypatch.setattr(mod, "_config_state", lambda: ({"provider_type": "oidc"}, "secret"))
    monkeypatch.setattr(mod, "_oauth_client", lambda: _fake_client(exc))
    monkeypatch.setattr(mod, "_metadata_problem", AsyncMock(return_value=None))
    return mod


def _patch_keboola(monkeypatch, exc):
    import app.auth.providers.keboola_verify as kv

    import app.api.admin as admin_mod
    import app.auth.providers.keboola as mod

    monkeypatch.setattr(mod, "is_available", lambda: True)
    monkeypatch.setattr(admin_mod, "_validate_url_not_private", lambda *a, **k: None)
    monkeypatch.setattr(kv, "oauth_host", lambda: "https://connection.example.com")
    monkeypatch.setattr(mod, "_oauth_client", lambda: _fake_client(exc))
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


def _call(provider, tmp_path, monkeypatch, shared_app, exc, caplog):
    patch, path, logger_name, error_code = PROVIDERS[provider]
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    patch(monkeypatch, exc)
    client = TestClient(shared_app, follow_redirects=False)
    with caplog.at_level(logging.ERROR, logger=logger_name):
        response = client.get(path, params={"error": CRAFTED, "error_description": CRAFTED})
    assert response.status_code in (302, 307)
    assert response.headers["location"] == f"/login?error={error_code}"
    records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert records
    formatter = logging.Formatter()
    return records, [formatter.format(r) for r in records]


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_oauth_error_log_excludes_caller_supplied_text(provider, tmp_path, monkeypatch, shared_app, caplog):
    records, rendered = _call(
        provider, tmp_path, monkeypatch, shared_app, OAuthError(error=CRAFTED, description=CRAFTED), caplog
    )

    assert all("forged" not in text and "FAKE LINE" not in text for text in rendered)
    assert any("OAuthError" in text for text in rendered)
    assert all(r.exc_info is None for r in records)


@pytest.mark.parametrize("provider", sorted(PROVIDERS))
def test_unrelated_failure_keeps_its_traceback(provider, tmp_path, monkeypatch, shared_app, caplog):
    records, rendered = _call(
        provider, tmp_path, monkeypatch, shared_app, RuntimeError("internal failure detail"), caplog
    )

    assert any(r.exc_info is not None for r in records)
    assert any("RuntimeError: internal failure detail" in text for text in rendered)
