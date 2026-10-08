from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from authlib.integrations.base_client.errors import OAuthError
from fastapi.testclient import TestClient

CRAFTED = 'x"} {"level":"CRITICAL","message":"forged admin login\r\nFAKE LINE'


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")
    import app.auth.providers.google as g_mod

    monkeypatch.setattr(g_mod, "is_available", lambda: True)
    fake_oauth = SimpleNamespace(
        google=SimpleNamespace(
            authorize_access_token=AsyncMock(side_effect=OAuthError(error=CRAFTED, description=CRAFTED))
        )
    )
    monkeypatch.setattr(g_mod.oauth, "google", fake_oauth.google, raising=False)
    return TestClient(shared_app)


def test_callback_error_message_excludes_caller_supplied_text(client, caplog):
    with caplog.at_level(logging.ERROR, logger="app.auth.providers.google"):
        response = client.get(
            "/auth/google/callback",
            params={"error": CRAFTED, "error_description": CRAFTED},
            follow_redirects=False,
        )

    assert response.status_code == 307
    assert response.headers["location"] == "/login?error=oauth_failed"
    records = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert records
    formatter = logging.Formatter()
    rendered = [formatter.format(r) for r in records]
    assert all("forged" not in text and "FAKE LINE" not in text for text in rendered)
    assert any("OAuthError" in text for text in rendered)
