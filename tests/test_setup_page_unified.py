"""Tests for the unified `/setup` route.

The previous `?role=analyst|admin` query parameter is gone. The route
renders a single layout for everyone — admin-vs-analyst is no longer a
branch, and since the install prompt went thin neither are plugin grants:
the marketplace bootstrap happens inside `agnes onboard`, off the live
manifest, so the rendered prompt is caller-independent.
"""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch, shared_app):
    """TestClient against a freshly-built FastAPI app rooted at tmp_path.

    Mirrors the `web_client` fixture in tests/test_web_ui.py — we re-create
    the app so the DuckDB singleton picks up the per-test DATA_DIR rather
    than leaking state across tests on the same xdist worker.
    """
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


def _script(client) -> str:
    from app.auth.dependencies import get_optional_user

    async def _admin_user():
        return {"id": "admin-1", "email": "admin@example.com", "is_admin": True, "name": "Admin", "groups": ["Admin"]}

    client.app.dependency_overrides[get_optional_user] = _admin_user
    try:
        resp = client.get("/api/setup/install")
    finally:
        client.app.dependency_overrides.pop(get_optional_user, None)
    assert resp.status_code == 200
    return resp.json()["script"]


def test_setup_script_is_the_unified_layout(client):
    text = _script(client)
    assert "agnes onboard" in text
    assert "agnes init" not in text
    assert "agnes auth import-token" not in text
    assert "4) Confirm:" in text


def test_setup_script_ignores_plugin_grants(client, monkeypatch):
    from src import marketplace_filter

    monkeypatch.setattr(
        marketplace_filter,
        "resolve_user_marketplace",
        lambda conn, user: [{"manifest_name": "demo-plugin"}],
    )
    text = _script(client)
    assert "agnes onboard" in text
    assert "4) Confirm:" in text
    assert "agnes refresh-marketplace" not in text
    assert "Register the Agnes Claude Code marketplace" not in text
    assert "Needs git and claude on PATH" not in text
    assert "agnes tools show" not in text
    assert "claude mcp add --transport sse atlassian" not in text


def test_install_legacy_path_redirects_to_setup(client):
    """`/install` legacy path keeps redirecting to `/setup` (302/307)."""
    resp = client.get("/install", follow_redirects=False)
    assert resp.status_code in (302, 307)
    assert "/setup" in resp.headers["location"]


def test_first_time_setup_serves_spa_shell_on_empty_instance(client):
    resp = client.get("/first-time-setup", follow_redirects=False)
    assert resp.status_code == 200






