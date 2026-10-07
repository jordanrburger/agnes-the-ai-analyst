"""The self-service per-user credential listing behind /me/connections."""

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
