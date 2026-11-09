"""``get_home_route`` and the ``/`` redirect chain.

Resolution order is env > yaml > default ``/dashboard``. The env path is
the Terraform-overrideable knob — operators set ``AGNES_HOME_ROUTE`` on
the VM without forking instance.yaml. Bad values fall through to the
default rather than producing an external-host redirect.
"""

from __future__ import annotations

import tempfile
import uuid

import pytest


@pytest.fixture
def fresh_db(monkeypatch):
    with tempfile.TemporaryDirectory() as tmp:
        monkeypatch.setenv("DATA_DIR", tmp)
        monkeypatch.setenv("TESTING", "1")
        monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-minimum-32-chars!!")
        # Ensure the env-var override is unset between tests.
        monkeypatch.delenv("AGNES_HOME_ROUTE", raising=False)
        yield tmp


def _make_user_and_session(conn, email="u@example.com"):
    from app.auth.jwt import create_access_token
    from src.repositories.users import UserRepository

    uid = str(uuid.uuid4())
    UserRepository(conn).create(id=uid, email=email, name=email.split("@")[0])
    return uid, create_access_token(user_id=uid, email=email)


def _client():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, follow_redirects=False)


def test_env_rejects_external_redirect(fresh_db, monkeypatch):
    """An attacker controlling the env var (or a typo) must not pivot
    the root redirect to ``//evil.com`` or ``https://evil.com``."""
    monkeypatch.setenv("AGNES_HOME_ROUTE", "//evil.com/path")
    from app.instance_config import get_home_route

    assert get_home_route() == "/dashboard"

    monkeypatch.setenv("AGNES_HOME_ROUTE", "https://evil.com")
    assert get_home_route() == "/dashboard"


def test_retired_ask_route_coerced_to_dashboard(fresh_db, monkeypatch):
    """`/ask` is retired (#896) and 302s to `/`. An instance that had pinned
    `home_route: /ask` would loop `/` -> `/ask` -> `/`; get_home_route must
    coerce it to the default so such configs keep working (on rail the
    dashboard itself forwards to chat / My Stack)."""
    monkeypatch.setenv("AGNES_HOME_ROUTE", "/ask")
    from app.instance_config import get_home_route

    assert get_home_route() == "/dashboard"


def test_root_redirect_authed_user_uses_home_route(fresh_db, monkeypatch):
    """``GET /`` for an authenticated, ALREADY-ONBOARDED user redirects to
    the configured home route, not the hard-coded ``/dashboard``.

    A fresh user has never onboarded, so ``resolve_post_login_redirect``
    sends them to the agent picker (``/home#connect``) regardless
    of ``AGNES_HOME_ROUTE`` — the configured route only takes over once
    onboarding is marked done.
    """
    monkeypatch.setenv("AGNES_HOME_ROUTE", "/home")

    from src.db import close_system_db, get_system_db
    from src.repositories.users import UserRepository

    conn = get_system_db()
    try:
        uid, sess = _make_user_and_session(conn)
        UserRepository(conn).update(uid, onboarded=True)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/", cookies={"access_token": sess})
    assert resp.status_code == 302
    assert resp.headers["location"] == "/home"


def test_root_redirect_sends_to_setup_only_until_seen(fresh_db, monkeypatch):
    monkeypatch.setenv("AGNES_HOME_ROUTE", "/home")

    from src.db import close_system_db, get_system_db

    conn = get_system_db()
    try:
        _uid, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    first = c.get("/", cookies={"access_token": sess})
    assert first.headers["location"] == "/home#connect"

    seen = c.post("/api/me/journey/use-anywhere", cookies={"access_token": sess})
    assert seen.status_code == 200

    again = c.get("/", cookies={"access_token": sess})
    assert again.status_code == 302
    assert again.headers["location"] == "/home"


def test_root_redirect_unauthed_goes_to_login(fresh_db):
    c = _client()
    resp = c.get("/")
    assert resp.status_code == 302
    assert resp.headers["location"] == "/login"


def test_gws_oauth_project_id_derived_from_client_id(fresh_db, monkeypatch):
    """Numeric project_id is the prefix of the client_id before the first '-'.
    Required by the gws CLI's client_secret.json schema (non-Option in Rust)."""
    monkeypatch.setenv("AGNES_GWS_CLIENT_ID", "123456789012-abcd5678efgh.apps.googleusercontent.com")
    monkeypatch.setenv("AGNES_GWS_CLIENT_SECRET", "GOCSPX-x")
    monkeypatch.delenv("AGNES_GWS_PROJECT_ID", raising=False)
    from app.instance_config import get_gws_oauth_credentials

    assert get_gws_oauth_credentials()["project_id"] == "123456789012"


def test_gws_oauth_project_id_explicit_override(fresh_db, monkeypatch):
    """Explicit AGNES_GWS_PROJECT_ID wins over the derived value — covers
    edge cases where the client_id doesn't contain a numeric prefix."""
    monkeypatch.setenv("AGNES_GWS_CLIENT_ID", "abc-x.apps.googleusercontent.com")
    monkeypatch.setenv("AGNES_GWS_CLIENT_SECRET", "GOCSPX-x")
    monkeypatch.setenv("AGNES_GWS_PROJECT_ID", "explicit-id")
    from app.instance_config import get_gws_oauth_credentials

    assert get_gws_oauth_credentials()["project_id"] == "explicit-id"


def test_gws_oauth_half_configured_falls_back(fresh_db, monkeypatch):
    """Only client_id, no secret → not configured. Half-configuration must
    not engage the shortcut branch."""
    monkeypatch.setenv("AGNES_GWS_CLIENT_ID", "abc.apps.googleusercontent.com")
    monkeypatch.delenv("AGNES_GWS_CLIENT_SECRET", raising=False)
    from app.instance_config import get_gws_oauth_credentials

    assert get_gws_oauth_credentials()["configured"] is False


def test_gws_body_describes_both_branches(fresh_db, monkeypatch):
    """The GWS SKILL.md body always describes BOTH branches
    (operator-OAuth-app and manual GCP walkthrough) — the skill checks
    `~/.claude/agnes/.env` at install time to pick the right one. The
    /home install prompt neither inlines connector bodies nor references
    them (they are fetched via the connectors CLI / GET
    /api/connectors/{slug}/prompt when the user asks for one), so the
    landmarks are pinned on the body loader the endpoint uses.

    Behaviour unchanged from A1.2 either way: literal client_id /
    client_secret values never render into HTML; they flow through
    `agnes init` into `<workspace>/.claude/agnes/.env`.
    """
    monkeypatch.setenv("AGNES_GWS_CLIENT_ID", "123456789012-abcd5678efgh.apps.googleusercontent.com")
    monkeypatch.setenv("AGNES_GWS_CLIENT_SECRET", "GOCSPX-secret-xyz")

    from src.connectors_manifest import load_connector_body

    loaded = load_connector_body("connector-gws")
    assert loaded is not None
    body, _source = loaded
    # Operator-OAuth-app branch landmark — the inlined client_secret.json
    # schema block references the per-tenant .env file.
    assert "~/.config/gws/client_secret.json" in body
    assert "AGNES_GWS_CLIENT_ID" in body
    # Full read+write scopes — no --readonly flag.
    assert "gws auth login --readonly" not in body
    # Manual branch present too.
    assert "offer the operator path" in body
    assert "run `gws auth setup` for me" in body
    # No leaked client_id placeholder.
    assert "GOOGLE_WORKSPACE_CLI_CLIENT_ID=" not in body
    # And the /home page itself must NOT inline the body (that was 76 %
    # of the install prompt before it went thin) nor leak any secret
    # value. Since the thin rewrite the page does not reference the
    # connector at all — `agnes onboard` reports what is available and
    # the user asks for it afterwards.
    import html as _html

    from src.db import close_system_db, get_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/home", cookies={"access_token": sess})
    assert resp.status_code == 200
    page = _html.unescape(resp.text)
    assert "GOCSPX-secret-xyz" not in page
    assert "~/.config/gws/client_secret.json" not in page
    assert "agnes tools show connector-gws" not in page


def test_dashboard_is_a_redirect_not_a_page(fresh_db, monkeypatch):
    """/dashboard stopped being a rendered surface in Wave 0 (2026-08).

    Kept as an explicit assertion because the old test above asserted a 200
    here; without this, deleting that premise would leave the redirect
    itself unguarded.
    """
    monkeypatch.setenv("AGNES_HOME_ROUTE", "/dashboard")

    from src.db import close_system_db, get_system_db

    conn = get_system_db()
    try:
        _, sess = _make_user_and_session(conn)
    finally:
        conn.close()
        close_system_db()

    c = _client()
    resp = c.get("/dashboard", cookies={"access_token": sess}, follow_redirects=False)
    assert resp.status_code == 302
    # No chat grant in this fixture -> the Library landing.
    assert resp.headers["location"] == "/library"


# ---------------------------------------------------------------------------
# Atlassian base URL — operator-provisioned site root, Terraform-overrideable
# via AGNES_ATLASSIAN_BASE_URL.
# ---------------------------------------------------------------------------
