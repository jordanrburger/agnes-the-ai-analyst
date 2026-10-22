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


def test_first_time_setup_renders_all_wizard_fields(client):
    """The first-time-setup wizard (`setup.html`, served at /first-time-setup)
    still renders every field end-to-end through the real Jinja/route stack
    after the base_login.html → base_ds.html migration (#586).

    The `client` fixture builds a fresh app rooted at tmp_path with no seeded
    users, so /first-time-setup serves the wizard rather than redirecting to
    /login. We assert all four steps, the four progress dots, the key inputs,
    and that the page rides the design-system narrow shell — proving no field
    was lost when the login-card wrapper divs were removed and that the page
    is genuinely on base_ds (footer copyright + nav header), not base_login.
    """
    resp = client.get("/_legacy/first-time-setup", follow_redirects=False)
    assert resp.status_code == 200
    text = resp.text
    # Every wizard field marker survives the wrapper-div removal.
    for marker in (
        'id="admin-email"',
        'id="admin-password"',
        'id="data-source"',
        'id="step-1"',
        'id="step-2"',
        'id="step-3"',
        'id="step-4"',
        'id="step-dot-1"',
        'id="step-dot-2"',
        'id="step-dot-3"',
        'id="step-dot-4"',
    ):
        assert marker in text, f"wizard field marker missing: {marker}"
    # Design-system shell marker — the page now opts into the narrow container.
    assert "container--narrow" in text
    # base_ds-only chrome the old base_login lacked: the shared page footer
    # confirms the page is genuinely on the design-system base, not just
    # textually edited. Was keyed on `&copy;` / a bare `<footer>`, both of
    # which the footer rewrite retired — the credit line is gone and the tag
    # now carries a class. `site-footer` is the stable marker.
    assert "site-footer" in text
    # The bespoke login-card chrome is gone.
    assert "max-width: 520px" not in text


def test_first_time_setup_has_no_csv_dead_end(client):
    """There is no CSV connector (see docs/DATA_SOURCES.md) — the wizard used
    to offer "Local / CSV" as a Step 2 data source, which dead-ended at "Start
    First Sync" with no upload UI. It is replaced by the same honest-guidance
    pattern already shipped on `/admin/data-sources`: files enter through the
    Library, not a connector."""
    resp = client.get("/_legacy/first-time-setup", follow_redirects=False)
    assert resp.status_code == 200
    text = resp.text
    # The dead-end tile is gone from both the native select and the custom
    # dropdown.
    assert "Local / CSV" not in text
    assert 'value="local"' not in text
    assert 'data-value="local"' not in text
    # Honest guidance pane in its place.
    assert "ds-wguide" in text
    assert "/library" in text


def test_first_time_setup_ignores_seeded_system_identities(client):
    from app.auth.system_users import (
        ensure_memory_check_runner_user,
        ensure_memory_curator_user,
    )

    ensure_memory_curator_user()
    ensure_memory_check_runner_user()
    resp = client.get("/_legacy/first-time-setup", follow_redirects=False)
    assert resp.status_code == 200
