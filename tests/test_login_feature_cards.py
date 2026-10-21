"""Coverage for the /login feature-card hide toggle, as the sign-in page reads it
from ``/api/auth/login-options``.

The resolver itself is unit-tested in ``test_instance_config.py``
(``TestHiddenLoginFeatures``). ``AGNES_INSTANCE_HIDE_LOGIN_FEATURES`` is read
at request time, so the toggle is exercised without rebuilding the app.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def web_client(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TESTING", "1")
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-min-32-characters!!")
    (tmp_path / "state").mkdir()
    (tmp_path / "analytics").mkdir()
    (tmp_path / "extracts").mkdir()
    from src.db import close_system_db

    close_system_db()

    app = shared_app
    yield TestClient(app)
    close_system_db()


def test_no_card_is_hidden_by_default(web_client, monkeypatch):
    monkeypatch.delenv("AGNES_INSTANCE_HIDE_LOGIN_FEATURES", raising=False)
    resp = web_client.get("/api/auth/login-options")
    assert resp.status_code == 200
    assert resp.json()["hidden_features"] == []


def test_mcp_card_hidden_when_toggled_off(web_client, monkeypatch):
    monkeypatch.setenv("AGNES_INSTANCE_HIDE_LOGIN_FEATURES", "mcp")
    resp = web_client.get("/api/auth/login-options")
    assert resp.status_code == 200
    assert resp.json()["hidden_features"] == ["mcp"]
