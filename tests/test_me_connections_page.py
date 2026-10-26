from __future__ import annotations

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository


def _seed(analyst_id: str = "analyst1") -> None:
    """Granted per_user source (shows), ungranted per_user (hidden), granted
    shared (hidden — nothing personal to connect)."""
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    groups = UserGroupsRepository(conn)
    members = UserGroupMembersRepository(conn)

    grp = groups.create(name="conn-grp", description=None)
    members.add_member(analyst_id, grp["id"], source="system_seed")

    # Granted per_user — must appear.
    sources.upsert(
        id="src_conn_pu",
        name="ConnGrantedPU",
        transport="http",
        url="https://up.example/mcp",
        scope="per_user",
        connect_hint="Generate a token in Settings.",
    )
    tools.upsert(
        tool_id="src_conn_pu.lookup",
        source_id="src_conn_pu",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
    )
    tools.add_grant("src_conn_pu.lookup", grp["id"])

    # Ungranted per_user — must NOT appear.
    sources.upsert(
        id="src_conn_ung", name="ConnUngrantedPU", transport="http", url="https://up.example/mcp", scope="per_user"
    )
    tools.upsert(
        tool_id="src_conn_ung.lookup",
        source_id="src_conn_ung",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
    )

    # Granted shared — must NOT appear (no personal credential to manage).
    sources.upsert(
        id="src_conn_shared", name="ConnSharedSrc", transport="stdio", command="/bin/true", args=[], scope="shared"
    )
    tools.upsert(
        tool_id="src_conn_shared.lookup",
        source_id="src_conn_shared",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
    )
    tools.add_grant("src_conn_shared.lookup", grp["id"])

    for source_id, name, url, tool_names in (
        ("src_conn_gmail", "google_gmail", "https://gmailmcp.googleapis.com/mcp/v1", ("search",)),
        ("src_conn_wiki", "team_wiki", "https://example.com/mcp", ("lookup",)),
        ("src_conn_pop_a", "pop_a", "https://a.example/mcp", ("lookup",)),
        ("src_conn_pop_b", "pop_b", "https://b.example/mcp", ("lookup",)),
        ("src_conn_writes", "writes", "https://writes.example/mcp", ("lookup", "update")),
    ):
        sources.upsert(id=source_id, name=name, transport="http", url=url, scope="per_user")
        for tool_name in tool_names:
            tools.upsert(
                tool_id=f"{source_id}.{tool_name}",
                source_id=source_id,
                original_name=tool_name,
                exposed_name=f"{name}_{tool_name}",
                mode=PASSTHROUGH,
                mutating=tool_name == "update",
            )
            tools.add_grant(f"{source_id}.{tool_name}", grp["id"])
    conn.close()


def _get(seeded_app):
    return seeded_app["client"].get(
        "/api/me/connections",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )


def test_connections_are_grant_filtered(seeded_app):
    _seed()
    r = _get(seeded_app)
    assert r.status_code == 200, r.text
    names = {s["name"] for s in r.json()["sources"]}
    assert "ConnGrantedPU" in names
    assert "ConnUngrantedPU" not in names
    assert "ConnSharedSrc" not in names


def test_connect_hint_is_returned_raw_for_the_page_to_sanitize(seeded_app):
    _seed()
    r = _get(seeded_app)
    card = next(s for s in r.json()["sources"] if s["id"] == "src_conn_pu")
    assert card["connect_hint"] == "Generate a token in Settings."
    assert "hint_html" not in card


def test_connections_carry_catalog_copy_and_access_level(seeded_app):
    from src.mcp_catalog import catalog_entry_by_slug, readable_source_name

    _seed()
    cards = {s["id"]: s for s in _get(seeded_app).json()["sources"]}
    entry = catalog_entry_by_slug("gmail")
    gmail = cards["src_conn_gmail"]
    assert gmail["catalog_slug"] == "gmail"
    assert (gmail["display_name"], gmail["category"]) == (entry["name"], entry["category"])
    assert gmail["access_level"] == "view"
    assert gmail["can_do"] == entry["can_do_read"]
    wiki = cards["src_conn_wiki"]
    assert wiki["catalog_slug"] is None
    assert wiki["display_name"] == readable_source_name("team_wiki")


def test_popularity_hidden_below_three_users(seeded_app, monkeypatch):
    from cryptography.fernet import Fernet

    from src.repositories import per_user_secrets_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _seed()
    for user_id in ("pop-u1", "pop-u2", "pop-u3"):
        per_user_secrets_repo().upsert("src_conn_pop_a", user_id, "tok")
    for user_id in ("pop-u1", "pop-u2"):
        per_user_secrets_repo().upsert("src_conn_pop_b", user_id, "tok")
    r = _get(seeded_app)
    cards = {s["id"]: s for s in r.json()["sources"]}
    assert cards["src_conn_pop_a"]["user_count"] == 3
    assert cards["src_conn_pop_b"]["user_count"] is None
    assert '"user_count":2' not in r.text


def test_write_tools_withheld_reads_as_view_only(seeded_app):
    _seed()
    card = next(s for s in _get(seeded_app).json()["sources"] if s["id"] == "src_conn_writes")
    assert card["has_tools"] is True
    assert card["access_level"] == "view"


def test_partial_grant_lists_only_the_callable_tools(seeded_app):
    from src.mcp_catalog import catalog_entry_by_slug, readable_source_name

    _seed()
    conn = get_system_db()
    tools = ToolRegistryRepository(conn)
    group = UserGroupsRepository(conn).get_by_name("conn-grp")
    assert group is not None
    MCPSourceRepository(conn).upsert(
        id="src_conn_partial",
        name="gmail_partial",
        transport="http",
        url="https://gmailmcp.googleapis.com/mcp/v1",
        scope="per_user",
    )
    for tool_name in ("search_threads", "create_draft"):
        tools.upsert(
            tool_id=f"src_conn_partial.{tool_name}",
            source_id="src_conn_partial",
            original_name=tool_name,
            exposed_name=f"gmail_partial_{tool_name}",
            mode=PASSTHROUGH,
        )
    tools.add_grant("src_conn_partial.search_threads", group["id"])
    conn.close()
    card = next(s for s in _get(seeded_app).json()["sources"] if s["id"] == "src_conn_partial")
    assert card["can_do"] == [readable_source_name("search_threads")]
    assert card["can_do"] != catalog_entry_by_slug("gmail")["can_do_read"]
    assert card["cannot_do"] == ""
