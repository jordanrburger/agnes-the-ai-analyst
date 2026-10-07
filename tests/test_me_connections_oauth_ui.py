"""``/api/me/connections`` and the admin inline "Your connection" panel —
oauth-source UI (2026-07-30 outbound MCP OAuth sources spec §3).

The admin detail template is checked for its Connect/Disconnect markup; the
caller's card state and banner are checked through the API the React page reads.
"""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from datetime import UTC

from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    """Token upserts in these tests encrypt through the vault — same
    autouse key fixture as tests/test_mcp_user_secrets.py."""
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


TPL = Path("app/web/templates")


def _read(name: str) -> str:
    return (TPL / name).read_text()


# ---------------------------------------------------------------------------
# Template content
# ---------------------------------------------------------------------------


def test_admin_detail_has_oauth_connect_and_disconnect_controls():
    html = _read("admin_mcp_source_detail.html")
    assert 'id="myconn-oauth-controls"' in html
    assert 'id="myconn-oauth-connect-link"' in html
    assert "myconn-oauth-disconnect-btn" in html
    assert "myconn-oauth-test-btn" in html
    assert "oauth/authorize" in html
    assert "oauth/connection" in html


def test_admin_detail_has_oauth_client_registration_controls():
    """The register-vs-connect gate: an admin must be able to register an
    OAuth client (DCR or manual) from this page, not only via the CLI/API."""
    html = _read("admin_mcp_source_detail.html")
    assert 'id="oauth-client-card"' in html
    # The register/manual controls are `ds.button(...)` macro calls (rendered
    # HTML has `id="…"`, the raw template source these tests read has
    # `id='…'`) — check the id substring, same convention the sibling test
    # above uses for the my-connection card's own macro-rendered buttons.
    assert "oauthclient-register-btn" in html
    assert "oauthclient-reregister-btn" in html
    assert "oauthclient-manual-toggle" in html
    assert 'id="oauthclient-manual-client-id"' in html
    assert 'id="oauthclient-manual-authz"' in html
    assert 'id="oauthclient-manual-token"' in html
    assert "oauthclient-manual-save-btn" in html
    assert "oauth/register" in html
    assert "oauth/client" in html
    # The "Connect your account" control must not be presented as usable
    # before a client is registered.
    assert 'id="myconn-oauth-noclient"' in html


def _seed_oauth_source(source_id: str = "src_oauth_ui", grant_to: str = "analyst1") -> None:
    from src.db import get_system_db
    from src.repositories.mcp_sources import MCPSourceRepository
    from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id=source_id,
        name=source_id,
        transport="http",
        url="https://upstream.example/mcp",
        auth_method="oauth",
        scope="per_user",
    )
    tools = ToolRegistryRepository(conn)
    tools.upsert(
        tool_id=f"{source_id}.lookup",
        source_id=source_id,
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
        description="grant target",
    )
    grp = UserGroupsRepository(conn).create(name=f"grant-{source_id}", description=None)
    tools.add_grant(f"{source_id}.lookup", grp["id"])
    UserGroupMembersRepository(conn).add_member(grant_to, grp["id"], source="system_seed")
    conn.close()


def _api(seeded_app, token_key: str = "analyst_token", **params):
    return seeded_app["client"].get(
        "/api/me/connections",
        params=params,
        headers={"Authorization": f"Bearer {seeded_app[token_key]}"},
    )


def test_api_lists_the_card_state_and_raw_hint(seeded_app):
    _seed_oauth_source()
    r = _api(seeded_app)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_admin"] is False
    card = next(s for s in body["sources"] if s["id"] == "src_oauth_ui")
    assert card["auth_kind"] == "oauth"
    assert card["has_secret"] is False and card["stored"] is False
    assert card["can_act"] is True and card["has_tools"] is True
    assert "hint_html" not in card
    assert body["banner"] == {
        "connected_source": "",
        "connected_name": "",
        "connect_error": "",
        "connect_error_admin_fix_source": "",
        "retry_source": "",
    }


def test_api_connected_banner_needs_a_stored_connection(seeded_app):
    from src.repositories import mcp_user_oauth_tokens_repo

    _seed_oauth_source()
    assert _api(seeded_app, connected="src_oauth_ui").json()["banner"]["connected_source"] == ""
    mcp_user_oauth_tokens_repo().upsert("src_oauth_ui", "analyst1", "atok")
    banner = _api(seeded_app, connected="src_oauth_ui").json()["banner"]
    assert banner["connected_source"] == "src_oauth_ui"
    assert banner["connected_name"] == "src_oauth_ui"


def test_api_connect_error_is_fixed_text_and_retry_is_validated(seeded_app):
    _seed_oauth_source()
    banner = _api(seeded_app, connect_error="<script>x</script>", retry="src_oauth_ui").json()["banner"]
    assert "<script>" not in banner["connect_error"] and banner["connect_error"]
    assert banner["retry_source"] == "src_oauth_ui"
    assert _api(seeded_app, connect_error="x", retry="src_unknown").json()["banner"]["retry_source"] == ""
    assert _api(seeded_app, retry="src_oauth_ui").json()["banner"]["retry_source"] == ""


def test_api_registration_missing_links_the_admin_fix_not_a_retry(seeded_app):
    _seed_oauth_source(grant_to="admin1")
    admin = _api(seeded_app, "admin_token", connect_error="client_registration_missing", retry="src_oauth_ui")
    assert admin.json()["banner"]["connect_error_admin_fix_source"] == "src_oauth_ui"
    assert admin.json()["banner"]["retry_source"] == ""


def _upsert_oauth_source(source_id: str, name: str | None = None) -> None:
    from src.db import get_system_db
    from src.repositories.mcp_sources import MCPSourceRepository

    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id=source_id,
        name=name or source_id,
        transport="http",
        url="https://upstream.example/mcp",
        auth_method="oauth",
        scope="per_user",
    )
    conn.close()


def _card(body: dict, source_id: str) -> dict | None:
    return next((s for s in body["sources"] if s["id"] == source_id), None)


def test_api_renders_oauth_source_for_a_granted_analyst(seeded_app):
    _seed_oauth_source(source_id="src_oauth_rail")
    card = _card(_api(seeded_app).json(), "src_oauth_rail")
    assert card is not None
    assert card["auth_kind"] == "oauth"
    assert card["can_act"] is True


def test_api_admin_sees_ungranted_source_with_no_tools(seeded_app):
    _upsert_oauth_source("src_oauth_boot")
    card = _card(_api(seeded_app, "admin_token").json(), "src_oauth_boot")
    assert card is not None
    assert card["has_tools"] is False and card["source_has_tools"] is False
    assert card["can_act"] is True


def test_api_analyst_sees_own_connection_even_without_grants(seeded_app):
    from src.repositories import mcp_user_oauth_tokens_repo

    _upsert_oauth_source("src_oauth_mine")
    mcp_user_oauth_tokens_repo().upsert("src_oauth_mine", "analyst1", "atok")
    card = _card(_api(seeded_app).json(), "src_oauth_mine")
    assert card is not None
    assert card["stored"] is True and card["has_tools"] is False


def test_api_analyst_does_not_see_ungranted_unconnected_source(seeded_app):
    _upsert_oauth_source("src_oauth_hidden")
    assert _card(_api(seeded_app).json(), "src_oauth_hidden") is None


def test_disconnect_works_without_a_live_grant(seeded_app):
    from src.repositories import mcp_user_oauth_tokens_repo

    _upsert_oauth_source("src_oauth_revoked")
    mcp_user_oauth_tokens_repo().upsert("src_oauth_revoked", "analyst1", "atok")
    hdr = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    r = seeded_app["client"].delete("/api/mcp/sources/src_oauth_revoked/oauth/connection", headers=hdr)
    assert r.status_code == 204, r.text
    assert mcp_user_oauth_tokens_repo().get("src_oauth_revoked", "analyst1") is None
    r2 = seeded_app["client"].delete("/api/mcp/sources/src_oauth_revoked/oauth/connection", headers=hdr)
    assert r2.status_code == 403


def test_api_revoked_card_cannot_act_but_stays_stored(seeded_app):
    from src.db import get_system_db
    from src.repositories import mcp_user_oauth_tokens_repo
    from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
    from src.repositories.user_groups import UserGroupsRepository

    _upsert_oauth_source("src_oauth_lost")
    conn = get_system_db()
    tools = ToolRegistryRepository(conn)
    tools.upsert(
        tool_id="src_oauth_lost.lookup",
        source_id="src_oauth_lost",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
        description="enabled, but granted to a group the analyst is not in",
    )
    grp = UserGroupsRepository(conn).create(name="grant-src_oauth_lost", description=None)
    tools.add_grant("src_oauth_lost.lookup", grp["id"])
    conn.close()
    mcp_user_oauth_tokens_repo().upsert("src_oauth_lost", "analyst1", "atok")

    card = _card(_api(seeded_app).json(), "src_oauth_lost")
    assert card["can_act"] is False
    assert card["has_tools"] is False
    assert card["source_has_tools"] is True
    assert card["stored"] is True


def test_api_lapsed_connection_is_stored_but_not_usable(seeded_app):
    from datetime import datetime, timedelta

    from src.repositories import mcp_user_oauth_tokens_repo

    _seed_oauth_source(source_id="src_oauth_lapsed")
    mcp_user_oauth_tokens_repo().upsert(
        "src_oauth_lapsed",
        "analyst1",
        "atok",
        refresh_token=None,
        expires_at=datetime.now(UTC) - timedelta(hours=1),
    )
    card = _card(_api(seeded_app).json(), "src_oauth_lapsed")
    assert card["stored"] is True
    assert card["has_secret"] is False
    assert card["expires_at"]


def test_api_connected_banner_uses_source_name(seeded_app):
    from src.repositories import mcp_user_oauth_tokens_repo

    source_id = "11111111-2222-3333-4444-555555555555"
    _upsert_oauth_source(source_id, name="Keboola (EU)")
    mcp_user_oauth_tokens_repo().upsert(source_id, "analyst1", "atok")
    banner = _api(seeded_app, connected=source_id).json()["banner"]
    assert banner["connected_source"] == source_id
    assert banner["connected_name"] == "Keboola (EU)"


def test_api_connected_banner_shows_for_source_without_tools(seeded_app):
    from src.repositories import mcp_user_oauth_tokens_repo

    _upsert_oauth_source("src_oauth_fresh")
    mcp_user_oauth_tokens_repo().upsert("src_oauth_fresh", "analyst1", "atok")
    banner = _api(seeded_app, connected="src_oauth_fresh").json()["banner"]
    assert banner["connected_source"] == "src_oauth_fresh"


def test_api_connected_banner_only_names_connected_sources(seeded_app):
    banner = _api(seeded_app, connected="definitely-not-a-source").json()["banner"]
    assert banner["connected_source"] == ""
    assert banner["connected_name"] == ""


def test_api_connect_error_uses_the_fixed_message_map(seeded_app):
    from app.api.mcp_oauth_connect import CONNECT_ERROR_FALLBACK, CONNECT_ERROR_MESSAGES

    known = _api(seeded_app, connect_error="token_exchange_failed").json()["banner"]
    assert known["connect_error"] == CONNECT_ERROR_MESSAGES["token_exchange_failed"]
    crafted = "your account was suspended, call +1-555-0100"
    banner = _api(seeded_app, connect_error=crafted).json()["banner"]
    assert banner["connect_error"] == CONNECT_ERROR_FALLBACK
    assert "suspended" not in banner["connect_error"]


def test_api_retry_is_withheld_when_the_caller_cannot_act(seeded_app):
    from src.repositories import mcp_user_oauth_tokens_repo

    _upsert_oauth_source("src_oauth_retry_denied")
    mcp_user_oauth_tokens_repo().upsert("src_oauth_retry_denied", "analyst1", "atok")
    banner = _api(seeded_app, connect_error="not_granted", retry="src_oauth_retry_denied").json()["banner"]
    assert banner["connect_error"]
    assert banner["retry_source"] == ""


def test_api_analyst_gets_no_admin_fix_for_client_registration_missing(seeded_app):
    _seed_oauth_source(source_id="src_oauth_noclient2")
    banner = _api(
        seeded_app, connect_error="client_registration_missing", retry="src_oauth_noclient2"
    ).json()["banner"]
    assert banner["connect_error"]
    assert banner["connect_error_admin_fix_source"] == ""
    assert banner["retry_source"] == ""


def test_me_connections_canonical_path_serves_the_spa_shell(seeded_app):
    h = {"Authorization": f"Bearer {seeded_app['analyst_token']}", "Accept": "text/html"}
    resp = seeded_app["client"].get("/me/connections", headers=h)
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text and 'id="agnes-bootstrap"' in resp.text


def test_me_connections_redirects_when_unauthenticated(seeded_app):
    resp = seeded_app["client"].get("/me/connections", headers={"Accept": "text/html"}, follow_redirects=False)
    assert resp.status_code in (302, 303, 307)
