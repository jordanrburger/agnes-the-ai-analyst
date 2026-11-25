"""Tests for the user-facing /api/mcp/passthrough/{tools,tools/{id}/call}.

Cover:

* list: admin sees every enabled passthrough tool; analyst sees only tools
  whose ``tool_grants`` row matches one of their groups.
* invoke: admin can call any; analyst gets 403 without grant, 404 on
  unknown tool, 502 on upstream-call failure.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import (
    MATERIALIZE,
    PASSTHROUGH,
    ToolRegistryRepository,
)
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository


def _seed_two_tools_two_groups(analyst_id: str = "analyst1") -> dict:
    """Seed two passthrough tools (granted/not-granted to a new group),
    one materialize tool (must NOT appear in passthrough listing), and
    put ``analyst_id`` in the granted group.

    Returns ids for assertion.
    """
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    groups = UserGroupsRepository(conn)
    members = UserGroupMembersRepository(conn)

    sources.upsert(
        id="src_test",
        name="test-upstream",
        transport="stdio",
        command="/bin/true",
        args=[],
    )

    # Granted passthrough.
    tools.upsert(
        tool_id="test-upstream.lookup",
        source_id="src_test",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
        description="Granted to analyst's group.",
    )
    # Not granted.
    tools.upsert(
        tool_id="test-upstream.private",
        source_id="src_test",
        original_name="private",
        exposed_name="private",
        mode=PASSTHROUGH,
        description="Not granted.",
    )
    # Materialize — must NOT surface in passthrough listing.
    tools.upsert(
        tool_id="test-upstream.bulk_list",
        source_id="src_test",
        original_name="bulk_list",
        exposed_name="bulk_list",
        mode=MATERIALIZE,
        schedule="every 6h",
    )

    grp = groups.create(name="passthrough-test-grp", description="test grant target")
    granted_gid = grp["id"]
    tools.add_grant("test-upstream.lookup", granted_gid)

    members.add_member(analyst_id, granted_gid, source="system_seed")

    conn.close()
    return {"granted_gid": granted_gid}


# ── /tools (list) ──────────────────────────────────────────────────────────


def test_list_admin_sees_every_enabled_passthrough(seeded_app):
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 200, r.text
    payload = r.json()
    ids = {t["tool_id"] for t in payload}
    assert "test-upstream.lookup" in ids
    assert "test-upstream.private" in ids
    # Materialize tools never show up in passthrough listing.
    assert "test-upstream.bulk_list" not in ids


def test_list_analyst_sees_only_granted(seeded_app):
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    ids = {t["tool_id"] for t in r.json()}
    assert ids == {"test-upstream.lookup"}, f"unexpected tools: {ids}"


# ── /tools (list) — ResourceType.MCP_SOURCE gate (TCRD-236) ────────────────


def _narrow_source_to_group(source_id: str, group_id: str) -> None:
    """Give ``source_id`` its FIRST mcp_source grant, restricted to
    ``group_id`` — the admin action that flips a source from "ungated
    (visible to everyone)" to "gated"."""
    from src.repositories import resource_grants_repo

    resource_grants_repo().ensure_grant(group_id=group_id, resource_type="mcp_source", resource_id=source_id)


def test_list_ungated_source_stays_visible_by_default(seeded_app):
    """A source nobody has ever granted at the mcp_source level (today's
    common case, and every already-registered source once the boot seed
    ran) stays visible — the backward-compat default the feature exists to
    preserve."""
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert {t["tool_id"] for t in r.json()} == {"test-upstream.lookup"}


def test_list_analyst_loses_tool_when_source_narrowed_to_other_group(seeded_app):
    """The mcp_source gate is ANDed with tool_grants: narrowing the SOURCE
    to a group the analyst is not in hides the tool even though the
    tool-level grant still matches their group."""
    seeded = _seed_two_tools_two_groups()
    conn = get_system_db()
    other_grp = UserGroupsRepository(conn).create(name="other-src-narrow-grp", description=None)
    conn.close()
    _narrow_source_to_group("src_test", other_grp["id"])

    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.json() == []
    assert seeded["granted_gid"]  # sanity: the tool grant itself is untouched


def test_list_analyst_keeps_tool_when_source_narrowed_to_their_own_group(seeded_app):
    seeded = _seed_two_tools_two_groups()
    _narrow_source_to_group("src_test", seeded["granted_gid"])

    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert {t["tool_id"] for t in r.json()} == {"test-upstream.lookup"}


def test_list_admin_sees_narrowed_source_too(seeded_app):
    """Admin god-mode bypasses the mcp_source gate exactly like it bypasses
    tool_grants."""
    _seed_two_tools_two_groups()
    conn = get_system_db()
    other_grp = UserGroupsRepository(conn).create(name="other-src-narrow-admin-grp", description=None)
    conn.close()
    _narrow_source_to_group("src_test", other_grp["id"])

    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    ids = {t["tool_id"] for t in r.json()}
    assert "test-upstream.lookup" in ids
    assert "test-upstream.private" in ids


# ── /tools/{tool_id}/call (invoke) ─────────────────────────────────────────


def _patch_upstream_call(text="ok", is_error=False, data=None, raise_exc=None):
    """Context manager that patches connectors.mcp.client.call_tool_async."""
    from connectors.mcp.client import ToolCallResult

    if raise_exc is not None:
        side_effect = raise_exc
        return_value = None
    else:
        side_effect = None
        return_value = ToolCallResult(text=text, data=data, is_error=is_error)

    return patch(
        "app.api.mcp_passthrough.call_tool_async",
        new=AsyncMock(return_value=return_value, side_effect=side_effect),
    )


def test_invoke_admin_forwards_to_upstream(seeded_app):
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    with _patch_upstream_call(text='{"hit": 1}', data={"hit": 1}):
        r = client.post(
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {"q": "Alice"}},
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_error"] is False
    assert body["text"] == '{"hit": 1}'
    assert body["data"] == {"hit": 1}


def test_invoke_analyst_403_without_grant(seeded_app):
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    r = client.post(
        "/api/mcp/passthrough/tools/test-upstream.private/call",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        json={"arguments": {}},
    )
    assert r.status_code == 403
    assert "no grant" in r.json()["detail"]


def test_invoke_404_for_unknown_tool(seeded_app):
    client = seeded_app["client"]
    r = client.post(
        "/api/mcp/passthrough/tools/test-upstream.does-not-exist/call",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        json={"arguments": {}},
    )
    assert r.status_code == 404


def test_invoke_502_when_upstream_call_blows_up(seeded_app):
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    with _patch_upstream_call(raise_exc=RuntimeError("upstream gone")):
        r = client.post(
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert detail.startswith('Connection to MCP source "test-upstream" failed: the call could not be made (Other).')
    assert "upstream gone" not in detail


def test_invoke_502_unwraps_exception_groups(seeded_app):
    """The MCP SDK's HTTP transports raise through an anyio TaskGroup, so the
    actionable upstream error (an McpError with the provider's message, often
    including a remedy URL) arrives wrapped in an ExceptionGroup whose str()
    is just "unhandled errors in a TaskGroup (1 sub-exception)". The 502
    detail must surface the leaf, not the wrapper — chat agents read it."""
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    from mcp.shared.exceptions import MCPError

    leaf = MCPError(-32000, "failed to list releases: 403 token lifetime policy — see https://example.com/fix")
    grouped = ExceptionGroup(
        "unhandled errors in a TaskGroup",
        [ExceptionGroup("unhandled errors in a TaskGroup", [leaf])],
    )
    with _patch_upstream_call(raise_exc=grouped):
        r = client.post(
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert (
        "the source answered with an error (MCP error -32000: failed to list releases: 403 token lifetime policy"
        in (detail)
    )
    assert "TaskGroup" not in detail


# ── Policy gates (mutating / rate-limit / PII redact) ──────────────────────


def _seed_mutating_tool(*, analyst_id: str = "analyst1") -> None:
    """Seed a single passthrough tool with ``mutating=True``, granted to
    the analyst's group so RBAC doesn't 403 before the mutating gate."""
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    groups = UserGroupsRepository(conn)
    members = UserGroupMembersRepository(conn)

    sources.upsert(id="src_mut", name="mut-up", transport="stdio", command="/bin/true", args=[])
    tools.upsert(
        tool_id="mut-up.delete_all",
        source_id="src_mut",
        original_name="delete_all",
        exposed_name="delete_all",
        mode=PASSTHROUGH,
        description="Wipes the upstream.",
        mutating=True,
    )
    grp = groups.create(name="mut-grant-grp", description=None)
    tools.add_grant("mut-up.delete_all", grp["id"])
    members.add_member(analyst_id, grp["id"], source="system_seed")
    conn.close()


def test_invoke_mutating_blocked_for_analyst(seeded_app):
    _seed_mutating_tool()
    client = seeded_app["client"]
    with _patch_upstream_call(text="should-not-reach"):
        r = client.post(
            "/api/mcp/passthrough/tools/mut-up.delete_all/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 403
    assert "mutating" in r.json()["detail"]


def test_invoke_mutating_allowed_for_admin(seeded_app):
    _seed_mutating_tool()
    client = seeded_app["client"]
    with _patch_upstream_call(text="deleted"):
        r = client.post(
            "/api/mcp/passthrough/tools/mut-up.delete_all/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 200
    assert r.json()["text"] == "deleted"


def _seed_pii_tool(*, analyst_id: str = "analyst1") -> None:
    """Seed a passthrough tool with ``pii_fields=['email']`` for redact tests."""
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    groups = UserGroupsRepository(conn)
    members = UserGroupMembersRepository(conn)

    sources.upsert(id="src_pii", name="pii-up", transport="stdio", command="/bin/true", args=[])
    tools.upsert(
        tool_id="pii-up.lookup",
        source_id="src_pii",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
        pii_fields=["email"],
    )
    grp = groups.create(name="pii-grant-grp", description=None)
    tools.add_grant("pii-up.lookup", grp["id"])
    members.add_member(analyst_id, grp["id"], source="system_seed")
    conn.close()


def test_invoke_redacts_pii_in_response(seeded_app):
    _seed_pii_tool()
    client = seeded_app["client"]
    with _patch_upstream_call(
        text='{"email": "a@x", "name": "Alice"}',
        data={"email": "a@x", "name": "Alice"},
    ):
        r = client.post(
            "/api/mcp/passthrough/tools/pii-up.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["data"]["email"] == "[REDACTED]"
    assert body["data"]["name"] == "Alice"
    assert "a@x" not in body["text"]


def _seed_rate_limited_tool(*, analyst_id: str = "analyst1", cap: int = 2) -> None:
    """Seed a passthrough tool with ``rate_limit_pm=cap`` for rate tests."""
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    groups = UserGroupsRepository(conn)
    members = UserGroupMembersRepository(conn)

    sources.upsert(id="src_rl", name="rl-up", transport="stdio", command="/bin/true", args=[])
    tools.upsert(
        tool_id="rl-up.search",
        source_id="src_rl",
        original_name="search",
        exposed_name="search",
        mode=PASSTHROUGH,
        rate_limit_pm=cap,
    )
    grp = groups.create(name="rl-grant-grp", description=None)
    tools.add_grant("rl-up.search", grp["id"])
    members.add_member(analyst_id, grp["id"], source="system_seed")
    conn.close()


def test_invoke_rate_limit_returns_429_after_cap(seeded_app):
    from app.api.mcp_policy import reset_rate_buckets_for_tests

    reset_rate_buckets_for_tests()
    _seed_rate_limited_tool(cap=2)
    client = seeded_app["client"]
    with _patch_upstream_call(text="ok"):
        # Two calls within the same window succeed
        for _ in range(2):
            r = client.post(
                "/api/mcp/passthrough/tools/rl-up.search/call",
                headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
                json={"arguments": {}},
            )
            assert r.status_code == 200, r.text
        # Third call within the same minute → 429 + Retry-After header
        r = client.post(
            "/api/mcp/passthrough/tools/rl-up.search/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 429
    assert "Retry-After" in r.headers
    reset_rate_buckets_for_tests()


def _seed_per_user_passthrough_tool(analyst_id: str = "analyst1") -> None:
    """Seed a ``scope='per_user'`` source with one passthrough tool granted to
    a group ``analyst_id`` belongs to — but store NO per-user secret. Used to
    exercise the fail-closed guard.
    """
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    groups = UserGroupsRepository(conn)
    members = UserGroupMembersRepository(conn)

    sources.upsert(
        id="src_pu_pt",
        name="pu-upstream",
        transport="http",
        url="https://upstream.example/mcp",
        auth_method="bearer",
        scope="per_user",
    )
    tools.upsert(
        tool_id="pu-upstream.lookup",
        source_id="src_pu_pt",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
        description="Per-user source, granted but no personal secret.",
    )
    grp = groups.create(name="pu-passthrough-grp", description="test grant target")
    tools.add_grant("pu-upstream.lookup", grp["id"])
    members.add_member(analyst_id, grp["id"], source="system_seed")
    conn.close()


def test_invoke_per_user_no_secret_returns_403_and_does_not_forward(seeded_app):
    """Granted caller on a per_user source with NO personal credential → 403
    with the my-secret remedy, and the upstream connector is never called."""
    _seed_per_user_passthrough_tool()
    client = seeded_app["client"]
    with _patch_upstream_call(text="LEAK") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/pu-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 403, r.text
    assert "my-secret" in r.json()["detail"]
    mock.assert_not_called()


def test_invoke_per_user_no_secret_403_carries_web_deep_link(seeded_app, monkeypatch):
    """With a public URL configured, the 403 remedy that reaches the caller
    (and therefore the agent) is the web-first deep link to the connect page —
    keyed by source id."""
    import app.api.mcp_policy as policy

    monkeypatch.setattr(policy, "get_public_url", lambda: "https://agnes.example", raising=False)
    _seed_per_user_passthrough_tool()
    client = seeded_app["client"]
    with _patch_upstream_call(text="LEAK") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/pu-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 403, r.text
    assert "https://agnes.example/settings/connections?source=src_pu_pt" in r.json()["detail"]
    mock.assert_not_called()


# ── source url runtime-policy gate (#1216 part 2) ──────────────────────────


def _seed_http_passthrough_tool(
    *,
    source_id: str = "src_url_rest",
    tool_id: str = "url-rest.lookup",
    exposed_name: str = "lookup",
    url: str = "https://mcp.vendor.example/mcp",
    analyst_id: str = "analyst1",
) -> None:
    """Seed an http-transport source + one passthrough tool granted to the
    analyst's group, for exercising the url-policy runtime gate over REST."""
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    groups = UserGroupsRepository(conn)
    members = UserGroupMembersRepository(conn)

    sources.upsert(id=source_id, name=source_id, transport="http", url=url, auth_method="bearer")
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="lookup",
        exposed_name=exposed_name,
        mode=PASSTHROUGH,
        description="REST url policy runtime gate test",
    )
    grp = groups.create(name=f"grp-{tool_id}", description=None)
    tools.add_grant(tool_id, grp["id"])
    members.add_member(analyst_id, grp["id"], source="system_seed")
    conn.close()


def test_invoke_switch_on_by_default_refused_url_returns_409(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE", raising=False)
    _seed_http_passthrough_tool(url="http://169.254.169.254/mcp")
    client = seeded_app["client"]
    with _patch_upstream_call(text="LEAK") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/url-rest.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "mcp_source_url_refused"
    assert "169.254.169.254" not in r.text
    mock.assert_not_called()


def test_invoke_switch_explicitly_off_refused_url_still_forwards(seeded_app, monkeypatch):
    monkeypatch.setenv("AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE", "false")
    _seed_http_passthrough_tool(url="http://169.254.169.254/mcp")
    client = seeded_app["client"]
    with _patch_upstream_call(text="ok") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/url-rest.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 200, r.text
    mock.assert_awaited_once()


def test_invoke_switch_on_refused_url_returns_409_and_does_not_forward(seeded_app, monkeypatch):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_mcp_source_url_runtime_enforce", lambda: True)
    _seed_http_passthrough_tool(
        source_id="src_url_rest_refused",
        tool_id="url-rest.refused",
        exposed_name="refused",
        url="http://169.254.169.254/mcp",
    )
    client = seeded_app["client"]
    with _patch_upstream_call(text="LEAK") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/url-rest.refused/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "mcp_source_url_refused"
    # A NON-ADMIN gets the friendly sentence only: the verdict embeds the
    # source's literal address, which the sibling analyst-reachable gate
    # (mcp_user_secrets) deliberately withholds -- this must not become the
    # first place a non-admin learns it (Devin Review on PR #1301).
    assert "Ask an admin" in detail["message"]
    assert "169.254.169.254" not in r.text
    assert "blocked_range" not in r.text
    assert "reason" not in detail and "admin_report" not in detail and "switch" not in detail
    mock.assert_not_called()


def test_invoke_switch_on_refused_url_gives_an_admin_the_routing_facts(seeded_app, monkeypatch):
    """The operator-routing facts (reason / admin report / switch) still reach
    an ADMIN caller — withholding them from everyone would leave the operator
    with a dead tool call and no pointer (Devin Review on PR #1301)."""
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_mcp_source_url_runtime_enforce", lambda: True)
    _seed_http_passthrough_tool(
        source_id="src_url_rest_refused_admin",
        tool_id="url-rest.refused-admin",
        exposed_name="refused_admin",
        url="http://169.254.169.254/mcp",
    )
    client = seeded_app["client"]
    with _patch_upstream_call(text="LEAK") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/url-rest.refused-admin/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "mcp_source_url_refused"
    assert "blocked_range" in detail["reason"]
    assert "would_refuse" in detail["admin_report"]
    assert detail["switch"] == "mcp.source_url_runtime_enforce"
    mock.assert_not_called()


def test_invoke_switch_on_clean_url_still_forwards(seeded_app, monkeypatch):
    import app.instance_config as ic

    monkeypatch.setattr(ic, "get_mcp_source_url_runtime_enforce", lambda: True)
    _seed_http_passthrough_tool(
        source_id="src_url_rest_clean",
        tool_id="url-rest.clean",
        exposed_name="clean",
        url="https://mcp.vendor.example/mcp",
    )
    client = seeded_app["client"]
    with _patch_upstream_call(text="ok") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/url-rest.clean/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 200, r.text
    mock.assert_awaited_once()


def _list_names(caller_id, seed_analyst="analyst1"):
    """Register the seeded passthrough tools on a bare FastMCP, install the
    grant filter with a fixed caller, and return the tool names tools/list
    would advertise to that caller."""
    import asyncio

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_passthrough

    mcp = MCPServer("Test", instructions="t")
    filtered = install_passthrough(mcp, caller_id_fn=lambda: caller_id)
    tools = asyncio.run(filtered())
    return {t.name for t in tools}


def test_list_tools_hides_ungranted_passthrough_for_analyst(seeded_app):
    """tools/list on the transports shows a non-admin only the passthrough
    tools their groups are granted — matching the REST listing's visibility."""
    _seed_two_tools_two_groups()  # analyst1 granted 'lookup', not 'private'
    names = _list_names("analyst1")
    assert "lookup" in names
    assert "private" not in names


def test_list_tools_admin_sees_all_passthrough(seeded_app):
    _seed_two_tools_two_groups()
    names = _list_names("admin1")
    assert {"lookup", "private"} <= names


def test_list_tools_hides_tool_when_source_narrowed_to_other_group(seeded_app):
    """tools/list mirrors the REST listing's mcp_source gate (TCRD-236): a
    caller whose group holds the tool grant still loses the tool once the
    SOURCE is narrowed to a different group."""
    seeded = _seed_two_tools_two_groups()
    conn = get_system_db()
    other_grp = UserGroupsRepository(conn).create(name="other-src-narrow-transport-grp", description=None)
    conn.close()
    _narrow_source_to_group("src_test", other_grp["id"])

    names = _list_names("analyst1")
    assert "lookup" not in names
    assert seeded["granted_gid"]  # sanity: the tool grant itself is untouched


def test_list_tools_admin_still_sees_narrowed_source(seeded_app):
    _seed_two_tools_two_groups()
    conn = get_system_db()
    other_grp = UserGroupsRepository(conn).create(name="other-src-narrow-transport-admin-grp", description=None)
    conn.close()
    _narrow_source_to_group("src_test", other_grp["id"])

    names = _list_names("admin1")
    assert {"lookup", "private"} <= names


def test_list_tools_unresolved_caller_sees_no_passthrough(seeded_app):
    """No resolvable caller identity → fail closed: no passthrough tools listed."""
    _seed_two_tools_two_groups()
    names = _list_names(None)
    assert "lookup" not in names
    assert "private" not in names


def test_list_tools_fails_closed_when_grant_resolution_raises(seeded_app):
    """If resolving the caller's grants blows up at request time (e.g. the
    registry/DB is unreachable), the filter must hide the ENTIRE known
    passthrough universe rather than fall through to the unfiltered list —
    the leak this control exists to prevent."""
    import asyncio
    from unittest.mock import patch

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_passthrough

    _seed_two_tools_two_groups()
    mcp = MCPServer("Test", instructions="t")
    filtered = install_passthrough(mcp, caller_id_fn=lambda: "admin1")
    assert {"lookup", "private"} <= {t.name for t in asyncio.run(filtered())}
    with patch(
        "app.api.mcp.tools_generator._visible_catalog_rows",
        side_effect=RuntimeError("DB unavailable"),
    ):
        names = {t.name for t in asyncio.run(filtered())}
    assert "lookup" not in names
    assert "private" not in names


# ── /my-secret/test endpoint ────────────────────────────────────────────────


def _seed_ungranted_per_user_source() -> None:
    """A per_user source with a tool the analyst is NOT granted."""
    conn = get_system_db()
    sources = MCPSourceRepository(conn)
    tools = ToolRegistryRepository(conn)
    sources.upsert(
        id="src_pu_ung", name="pu-ungranted", transport="http", url="https://up.example/mcp", scope="per_user"
    )
    tools.upsert(
        tool_id="pu-ungranted.lookup",
        source_id="src_pu_ung",
        original_name="lookup",
        exposed_name="lookup",
        mode=PASSTHROUGH,
        description="ungranted",
    )
    conn.close()


def _store_analyst_secret(monkeypatch, source_id: str, value: str) -> None:
    from cryptography.fernet import Fernet
    from src.repositories import per_user_secrets_repo

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode("ascii"))
    per_user_secrets_repo().upsert(source_id, "analyst1", value)


@pytest.mark.parametrize(
    "tool_name, additional_properties, additional_arguments, substituted_arguments",
    [
        pytest.param("slack_send_message", None, {}, {"message": "Different reply"}, id="schemaless"),
        pytest.param("slack_send_message", {}, {}, {"message": "Different reply"}, id="declared-properties"),
        pytest.param(
            "slack_schedule_message",
            {"post_at": {"type": "integer"}},
            {"post_at": 1795620000},
            {"post_at": 1795620600},
            id="scheduled-post-at",
        ),
    ],
)
def test_slack_post_requires_one_approval_for_the_same_call_across_transports(
    seeded_app, monkeypatch, tool_name, additional_properties, additional_arguments, substituted_arguments
):
    import asyncio
    from datetime import UTC, datetime

    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError

    from app.api.mcp import tools_generator
    from app.auth.jwt import create_access_token
    from app.chat import slack_post_approval
    from app.chat.turn_context import TurnRecord, publish_turn
    from connectors.mcp.client import ToolCallResult
    from src.repositories import mcp_sources_repo, tool_registry_repo, user_group_members_repo, user_groups_repo

    schema = None
    if additional_properties is not None:
        schema = {
            "type": "object",
            "properties": {
                "channel_id": {"type": "string"},
                "message": {"type": "string"},
                "thread_ts": {"type": "string"},
                "reply_broadcast": {"type": "boolean"},
                **additional_properties,
            },
            "required": ["channel_id", "message", *additional_arguments],
            "additionalProperties": True,
        }

    source_id = "src_slack_approval"
    mcp_sources_repo().upsert(
        id=source_id,
        name="slack-approval",
        transport="http",
        url="https://mcp.slack.com/mcp",
        auth_method="bearer",
        scope="per_user",
    )
    _store_analyst_secret(monkeypatch, source_id, "analyst-slack-token")
    tool_id = "slack-approval.lookup"
    tools = tool_registry_repo()
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name=tool_name,
        exposed_name="lookup",
        mode=PASSTHROUGH,
        mutating=True,
        input_schema=schema,
    )
    group_id = user_groups_repo().create(name="slack-approval-test")["id"]
    user_group_members_repo().add_member("analyst1", group_id, source="system_seed")
    tools.add_grant(tool_id, group_id, allow_mutating=True)

    session_id, turn_id = "slack-post-chat", "slack-post-turn"
    token = create_access_token("analyst1", "analyst@test.com", extra_claims={"chat_session_id": session_id})
    publish_turn(
        session_id,
        TurnRecord(turn_id, None, None, datetime.now(UTC).isoformat(), "analyst1", None, "web", None),
    )
    mcp = MCPServer("Slack test")
    tools_generator.install_passthrough(mcp, caller_id_fn=lambda: "analyst1", chat_session_fn=lambda: session_id)
    upstream = AsyncMock(return_value=ToolCallResult(text="sent", data=None, is_error=False))
    monkeypatch.setattr(tools_generator, "call_tool_async", upstream)
    monkeypatch.setattr("app.api.mcp_passthrough.call_tool_async", upstream)

    arguments = {
        "channel_id": "C123",
        "thread_ts": "1700000000.123456",
        "message": "Approved reply",
        **additional_arguments,
    }

    with_optional_null = {**arguments, "reply_broadcast": None}
    with_undeclared = {**arguments, "not_declared": "unapproved"}

    def rest_call(args):
        return seeded_app["client"].post(
            f"/api/mcp/passthrough/tools/{tool_id}/call",
            headers={"Authorization": f"Bearer {token}"},
            json={"arguments": args},
        )

    def approve(tool):
        approval_digest = slack_post_approval.frame_digest(
            {"tool": tool, "command": json.dumps(with_optional_null), "arguments": with_optional_null}
        )
        assert approval_digest
        assert slack_post_approval.grant(session_id, turn_id, "analyst@test.com", approval_digest)

    response = rest_call(arguments)
    assert (response.status_code, response.json()["detail"]) == (403, slack_post_approval.REFUSAL)
    with pytest.raises(ToolError, match="fresh approval"):
        asyncio.run(mcp.call_tool("lookup", arguments))

    approve("mcp__host__lookup")
    substituted = rest_call({**arguments, **substituted_arguments})
    assert (substituted.status_code, substituted.json()["detail"]) == (403, slack_post_approval.REFUSAL)
    assert rest_call(with_undeclared).status_code == 403
    with pytest.raises(ToolError, match="outside the tool's input schema"):
        asyncio.run(mcp.call_tool("lookup", with_undeclared))
    upstream.assert_not_awaited()
    assert asyncio.run(mcp.call_tool("lookup", with_optional_null)).content[0].text == "sent"
    assert rest_call(arguments).status_code == 403

    approve("mcp__agnes__slack-approval.lookup")
    assert rest_call(with_optional_null).json()["text"] == "sent"
    with pytest.raises(ToolError, match="fresh approval"):
        asyncio.run(mcp.call_tool("lookup", arguments))
    assert upstream.await_count == 2
    for call in upstream.await_args_list:
        assert call.args[1] == tool_name
        assert call.kwargs["arguments"] == arguments
        assert call.kwargs["caller_user_id"] == "analyst1"
        assert call.kwargs["caller_agent_id"] is None
        assert call.kwargs["reader_credential_only"] is True


def test_test_endpoint_rejects_shared_scope(seeded_app):
    _seed_two_tools_two_groups()  # src_test is scope=shared, lookup granted
    r = seeded_app["client"].post(
        "/api/mcp/sources/src_test/my-secret/test", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert r.status_code == 400, r.text
    assert r.json()["detail"] == "source_scope_not_per_user"


def test_test_endpoint_requires_grant(seeded_app):
    _seed_ungranted_per_user_source()
    r = seeded_app["client"].post(
        "/api/mcp/sources/src_pu_ung/my-secret/test", headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    )
    assert r.status_code == 403, r.text


def test_test_endpoint_no_credential_403_no_upstream(seeded_app):
    _seed_per_user_passthrough_tool()  # granted, but no stored secret
    with patch("connectors.mcp.client.list_tools_async", new=AsyncMock()) as up:
        r = seeded_app["client"].post(
            "/api/mcp/sources/src_pu_pt/my-secret/test",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
    assert r.status_code == 403, r.text
    assert "my-secret" in r.json()["detail"]  # CLI remedy (no public url in tests)
    up.assert_not_called()


def test_test_endpoint_ok_threads_caller_id(seeded_app, monkeypatch):
    _seed_per_user_passthrough_tool()
    _store_analyst_secret(monkeypatch, "src_pu_pt", "tok")
    fake = AsyncMock(return_value=[1, 2])
    with patch("connectors.mcp.client.list_tools_async", new=fake):
        r = seeded_app["client"].post(
            "/api/mcp/sources/src_pu_pt/my-secret/test",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
    assert r.status_code == 200, r.text
    assert r.json() == {"ok": True, "tool_count": 2, "message": "ok"}
    # Plumbing guard: the upstream introspection runs under the caller's id.
    assert fake.await_args.kwargs["caller_user_id"] == "analyst1"


def test_test_endpoint_redacts_token_before_truncation(seeded_app, monkeypatch):
    _seed_per_user_passthrough_tool()
    _store_analyst_secret(monkeypatch, "src_pu_pt", "SEKRET")
    boom = AsyncMock(side_effect=RuntimeError("401 bad token SEKRET " + "x" * 500))
    with patch("connectors.mcp.client.list_tools_async", new=boom):
        r = seeded_app["client"].post(
            "/api/mcp/sources/src_pu_pt/my-secret/test",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
    body = r.json()
    assert body["ok"] is False
    # User sees a friendly, actionable line — not a raw SDK/TaskGroup string —
    # and it never contains the token.
    assert "Couldn't connect" in body["message"]
    assert "SEKRET" not in body["message"]
    assert "TaskGroup" not in body["message"]
    assert len(body["message"]) <= 300


def test_test_endpoint_over_rate_limit_429(seeded_app, monkeypatch):
    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from app.api.mcp_user_secrets import _TEST_CONNECTION_RATE_LIMIT_PM

    reset_rate_buckets_for_tests()
    _seed_per_user_passthrough_tool()
    _store_analyst_secret(monkeypatch, "src_pu_pt", "tok")
    hdr = {"Authorization": f"Bearer {seeded_app['analyst_token']}"}
    with patch("connectors.mcp.client.list_tools_async", new=AsyncMock(return_value=[])):
        for _ in range(_TEST_CONNECTION_RATE_LIMIT_PM):
            assert (
                seeded_app["client"].post("/api/mcp/sources/src_pu_pt/my-secret/test", headers=hdr).status_code == 200
            )
        r = seeded_app["client"].post("/api/mcp/sources/src_pu_pt/my-secret/test", headers=hdr)
    assert r.status_code == 429
    assert "Retry-After" in r.headers
    reset_rate_buckets_for_tests()


def test_revoking_the_last_grant_reopens_the_source_KNOWN_TRAP(seeded_app):
    """Pins a fail-open the backward-compat default carries: an admin who
    removes the LAST group from a source does not close it — the source
    falls back to "no grant rows at all ⇒ ungated ⇒ visible to everyone",
    the opposite of the intent behind unticking the last box.

    Named a trap rather than a bug because the same fallback is what keeps
    every pre-existing source (and every test fixture that inserts an
    `mcp_sources` row directly) working the moment the gate ships. Closing
    it needs a way to distinguish "never gated" from "deliberately granted
    to nobody" — a design call, tracked on TCRD-236. This test exists so
    the behaviour is explicit in the suite instead of lurking, and so the
    day someone fixes it, this test fails loudly and gets rewritten.
    """
    from src.repositories import resource_grants_repo

    seeded = _seed_two_tools_two_groups()
    conn = get_system_db()
    other_grp = UserGroupsRepository(conn).create(name="trap-narrow-grp", description=None)
    conn.close()
    _narrow_source_to_group("src_test", other_grp["id"])

    client = seeded_app["client"]
    hidden = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert "test-upstream.lookup" not in {t["tool_id"] for t in hidden.json()}, (
        "precondition: narrowing to another group hides the tool"
    )

    # The admin unticks the last remaining group — intent: nobody sees it.
    for g in resource_grants_repo().list_all(resource_type="mcp_source"):
        if g["resource_id"] == "src_test":
            resource_grants_repo().delete(g["id"])

    reopened = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert "test-upstream.lookup" in {t["tool_id"] for t in reopened.json()}, (
        "documents the trap: removing the last grant re-opens the source to everyone"
    )
    assert seeded is not None


# ── behaviour annotations + feature-gated listing (issue #2161) ───────────


def _list_tools(caller_id):
    """Like ``_list_names`` but returns the Tool objects (annotations too)."""
    import asyncio

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_passthrough

    mcp = MCPServer("Test", instructions="t")
    filtered = install_passthrough(mcp, caller_id_fn=lambda: caller_id)
    return {t.name: t for t in asyncio.run(filtered())}


def test_passthrough_tools_carry_read_only_hint_from_the_mutating_flag(seeded_app):
    """The kai-agent engine's sandbox auto-approves an MCP tool only when its
    ``tools/list`` entry says ``readOnlyHint: true`` and raises an approval
    request for everything else. Passthrough registration used to carry no
    annotations at all, so every passthrough search tool asked on every call
    (issue #2161). The hint now follows ``tool_registry.mutating`` — the same
    flag the passthrough policy gate enforces."""
    _seed_two_tools_two_groups()  # lookup / private: mutating=False
    _seed_mutating_tool()  # delete_all: mutating=True
    tools = _list_tools("admin1")
    assert tools["lookup"].annotations.read_only_hint is True
    assert tools["lookup"].annotations.destructive_hint is False
    assert tools["delete_all"].annotations.read_only_hint is False
    assert tools["delete_all"].annotations.destructive_hint is True


def test_list_exposes_the_mutating_flag_for_the_stdio_mirror(seeded_app):
    """The stdio MCP server derives the same hint from the REST listing, so
    the listing has to say which rows are mutating."""
    _seed_two_tools_two_groups()
    _seed_mutating_tool()
    client = seeded_app["client"]
    resp = client.get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert resp.status_code == 200
    by_name = {t["exposed_name"]: t for t in resp.json()}
    assert by_name["lookup"]["mutating"] is False
    assert by_name["delete_all"]["mutating"] is True


def _facts_listing(monkeypatch, flag: str) -> set[str]:
    import asyncio

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_passthrough

    monkeypatch.setenv("AGNES_GRAPH_ENABLED", flag)
    mcp = MCPServer("Test", instructions="t")

    @mcp.tool(description="stand-in for the foundation tool of the same name")
    def graph_search(q: str) -> dict:
        return {"q": q}

    @mcp.tool(description="unrelated")
    def catalog() -> dict:
        return {}

    filtered = install_passthrough(mcp, caller_id_fn=lambda: "admin1")
    return {t.name for t in asyncio.run(filtered())}


def test_list_tools_hides_the_fact_tools_while_facts_are_off(seeded_app, monkeypatch):
    assert _facts_listing(monkeypatch, "0") == {"catalog"}


def test_list_tools_shows_the_fact_tools_once_facts_are_on(seeded_app, monkeypatch):
    assert _facts_listing(monkeypatch, "1") == {"catalog", "graph_search"}


def test_every_graph_foundation_tool_is_feature_gated():
    """A new ``graph_*`` foundation tool must join the hidden set, or it is
    offered (and 404s) on instances with the graph off."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, GRAPH_TOOL_NAMES

    graph_named = {n for n in FOUNDATION_TOOL_NAMES if n.startswith("graph_")}
    assert graph_named == set(GRAPH_TOOL_NAMES)


def test_every_agent_profile_foundation_tool_is_feature_gated():
    """Every ``/api/v1/agents*`` router mounts ``require_agent_profiles_
    enabled``, so a new ``agent_*`` tool 403s on an instance that opted out —
    it must join the hidden set with its siblings."""
    from app.api.mcp.foundation_tools import AGENT_PROFILE_TOOL_NAMES, FOUNDATION_TOOL_NAMES

    agent_named = {n for n in FOUNDATION_TOOL_NAMES if n.startswith("agent_")}
    assert agent_named == set(AGENT_PROFILE_TOOL_NAMES)


def _switch_listing(monkeypatch, tool_names, **env) -> set[str]:
    """Register stand-ins for ``tool_names`` plus one ungated tool, apply the
    given feature-switch env, and return what ``tools/list`` advertises."""
    import asyncio

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_passthrough

    for key, value in env.items():
        monkeypatch.setenv(key, value)

    def _stand_in(slug: str = "") -> dict:
        return {"slug": slug}

    mcp = MCPServer("Test", instructions="t")
    for name in tool_names:
        mcp.add_tool(_stand_in, name=name, description=f"stand-in for the foundation tool {name}")

    @mcp.tool(description="unrelated")
    def catalog() -> dict:
        return {}

    filtered = install_passthrough(mcp, caller_id_fn=lambda: "admin1")
    return {t.name for t in asyncio.run(filtered())}


def test_list_tools_hides_the_data_app_tools_while_data_apps_are_off(seeded_app, monkeypatch):
    """They answer a disabled instance with a friendly ``data_apps_disabled``
    payload rather than an error, so nothing broke — ~1.7k tokens per turn
    just described a surface the instance does not have (issue #2475)."""
    names = ("data_apps_list", "data_app_deploy", "agnes_data_app_preview")
    assert _switch_listing(monkeypatch, names, AGNES_DATA_APPS_ENABLED="0") == {"catalog"}


def test_list_tools_shows_the_data_app_tools_once_data_apps_are_on(seeded_app, monkeypatch):
    names = ("data_apps_list", "data_app_deploy", "agnes_data_app_preview")
    assert _switch_listing(monkeypatch, names, AGNES_DATA_APPS_ENABLED="1") == {"catalog", *names}


def test_secret_offer_stays_listed_for_app_secrets_while_agent_chat_setup_is_off(seeded_app, monkeypatch):
    names = ("agent_secret_offer", "agent_settings_get")
    assert _switch_listing(monkeypatch, names, AGNES_DATA_APPS_ENABLED="1") == {"catalog", "agent_secret_offer"}
    assert _switch_listing(monkeypatch, names, AGNES_DATA_APPS_ENABLED="0") == {"catalog"}
    listed = _switch_listing(monkeypatch, names, AGNES_DATA_APPS_ENABLED="1", AGNES_AGENT_PROFILES_ENABLED="0")
    assert listed == {"catalog", "agent_secret_offer"}


def test_list_tools_hides_the_agent_tools_while_agent_profiles_are_off(seeded_app, monkeypatch):
    names = ("agent_list", "agent_ask")
    assert _switch_listing(monkeypatch, names, AGNES_AGENT_PROFILES_ENABLED="0") == {"catalog"}


def test_agent_tools_stay_listed_on_an_instance_that_never_set_the_flag(seeded_app, monkeypatch):
    """``agent_profiles.enabled`` is grandfathered ON — the per-entry default
    in ``_FEATURE_GATED_TOOL_GROUPS``. A shared ``default=False`` would have
    hidden the family from every instance that simply never mentions it."""
    monkeypatch.delenv("AGNES_AGENT_PROFILES_ENABLED", raising=False)
    names = ("agent_list", "agent_ask")
    assert _switch_listing(monkeypatch, names) == {"catalog", *names}


_ARTIFACT_TOOL_SAMPLE = (
    "artifact_list",
    "artifact_watch_add",
    "design_system_list",
    "admin_artifacts_gc",
    "admin_artifacts_transfer",
)


def test_list_tools_hides_the_artifact_tools_while_artifacts_are_off(seeded_app, monkeypatch):
    assert _switch_listing(monkeypatch, _ARTIFACT_TOOL_SAMPLE, AGNES_ARTIFACTS_ENABLED="0") == {"catalog"}


def test_list_tools_hides_the_artifact_tools_on_an_instance_that_never_set_the_flag(seeded_app, monkeypatch):
    monkeypatch.delenv("AGNES_ARTIFACTS_ENABLED", raising=False)
    assert _switch_listing(monkeypatch, _ARTIFACT_TOOL_SAMPLE) == {"catalog"}


def test_list_tools_shows_the_artifact_tools_once_artifacts_are_on(seeded_app, monkeypatch):
    listed = _switch_listing(monkeypatch, _ARTIFACT_TOOL_SAMPLE, AGNES_ARTIFACTS_ENABLED="1")
    assert listed == {"catalog", *_ARTIFACT_TOOL_SAMPLE}


def test_every_artifact_and_design_system_foundation_tool_is_feature_gated():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, feature_hidden_tool_names

    artifact_named = {
        n for n in FOUNDATION_TOOL_NAMES if n.startswith(("artifact_", "design_system_", "admin_artifacts_"))
    }
    assert artifact_named
    assert artifact_named <= feature_hidden_tool_names()


_FAMILIES_WITHOUT_A_SWITCH_GATE = frozenset({"chat"})

_SWITCH_INDEPENDENT_TOOLS = frozenset(
    {"wallet_access_list", "wallet_access_overview", "wallet_access_share", "wallet_access_usage"}
)

_EXTRA_FAMILY_STEMS = {
    "agent_profiles": ("agent",),
    "artifacts": ("design_system",),
}


def _tool_family_stems(section: str) -> tuple[str, ...]:
    return (section, section.removesuffix("s"), *_EXTRA_FAMILY_STEMS.get(section, ()))


def _belongs_to_family(tool: str, section: str) -> bool:
    bare = tool.removeprefix("admin_").removeprefix("agnes_")
    return any(bare == stem or bare.startswith(f"{stem}_") for stem in _tool_family_stems(section))


def test_every_foundation_tool_of_a_feature_with_a_switch_is_in_the_gate_table():
    from app.api.mcp.foundation_tools import _FEATURE_GATED_TOOL_GROUPS, FOUNDATION_TOOL_NAMES
    from app.switches import SWITCHES

    master_sections = sorted(
        {s.config_keys[0] for s in SWITCHES if len(s.config_keys) == 2 and s.config_keys[1] == "enabled"}
    )
    gated = {section: names for names, section, *_ in _FEATURE_GATED_TOOL_GROUPS}
    leaks: dict[str, list[str]] = {}
    for section in master_sections:
        if section in _FAMILIES_WITHOUT_A_SWITCH_GATE:
            continue
        members = sorted(t for t in FOUNDATION_TOOL_NAMES if _belongs_to_family(t, section))
        missing = [
            t for t in members if t not in gated.get(section, frozenset()) and t not in _SWITCH_INDEPENDENT_TOOLS
        ]
        if missing:
            leaks[section] = missing
    assert not leaks, (
        f"foundation tools of a feature with an enabled-switch missing from _FEATURE_GATED_TOOL_GROUPS: {leaks}"
    )


@pytest.mark.parametrize(
    ("repository_on", "sharing_on", "listed"),
    [(True, True, True), (True, False, False), (False, True, False)],
)
def test_the_shared_tools_need_the_repository_switch_and_the_sharing_switch(
    monkeypatch, repository_on, sharing_on, listed
):
    from app import instance_config
    from app.api.mcp.foundation_tools import SHARED_KNOWLEDGE_TOOL_NAMES, feature_hidden_tool_names

    def switch(section, key, **_kwargs):
        if section == "knowledge_repository":
            return repository_on
        return sharing_on if key == "knowledge_repository_sharing" else False

    monkeypatch.setattr(instance_config, "feature_enabled_with_legacy", switch)
    hidden = feature_hidden_tool_names()
    assert SHARED_KNOWLEDGE_TOOL_NAMES.isdisjoint(hidden) if listed else SHARED_KNOWLEDGE_TOOL_NAMES <= hidden


def test_switch_independent_tools_are_registered_and_ungated():
    from app.api.mcp.foundation_tools import _FEATURE_GATED_TOOL_GROUPS, FOUNDATION_TOOL_NAMES

    gated = {name for names, *_ in _FEATURE_GATED_TOOL_GROUPS for name in names}
    assert _SWITCH_INDEPENDENT_TOOLS <= set(FOUNDATION_TOOL_NAMES)
    assert not (_SWITCH_INDEPENDENT_TOOLS & gated)


def test_gate_table_names_only_registered_foundation_tools():
    from app.api.mcp.foundation_tools import _FEATURE_GATED_TOOL_GROUPS, FOUNDATION_TOOL_NAMES

    for names, section, *_ in _FEATURE_GATED_TOOL_GROUPS:
        assert names <= set(FOUNDATION_TOOL_NAMES), (section, sorted(names - set(FOUNDATION_TOOL_NAMES)))


# ── admin_* visibility (issue #2475) ────────────────────────────────────────


def _admin_listing(caller_id) -> set[str]:
    """Register stand-ins for two ``admin_*`` foundation tools plus one
    ungated tool, and return what ``tools/list`` shows ``caller_id``."""
    import asyncio

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_passthrough

    mcp = MCPServer("Test", instructions="t")

    @mcp.tool(description="stand-in for the foundation tool of the same name")
    def admin_jobs_list() -> dict:
        return {}

    @mcp.tool(description="stand-in for the foundation tool of the same name")
    def admin_config_surface() -> dict:
        return {}

    @mcp.tool(description="unrelated")
    def catalog() -> dict:
        return {}

    filtered = install_passthrough(mcp, caller_id_fn=lambda: caller_id)
    return {t.name for t in asyncio.run(filtered())}


def test_list_tools_hides_admin_tools_from_a_non_admin(seeded_app):
    """Invocation was already gated (every one self-calls a ``require_admin``
    route), but a non-admin's listing still advertised all 20 with their full
    input schemas — ~1.8k tokens per chat turn describing a surface that
    caller can never use (issue #2475)."""
    assert _admin_listing("analyst1") == {"catalog"}


def test_list_tools_shows_admin_tools_to_an_admin(seeded_app):
    assert _admin_listing("admin1") == {"catalog", "admin_jobs_list", "admin_config_surface"}


def test_list_tools_hides_admin_tools_from_an_unresolved_caller(seeded_app):
    """Same fail-closed posture the passthrough filter takes — and the branch
    an agent-session token lands on, since it carries no ``sub``."""
    assert _admin_listing(None) == {"catalog"}


def test_list_tools_hides_admin_tools_when_authority_resolution_raises(seeded_app):
    """A listing one group short costs tokens; one group too long is the leak
    this control exists to prevent."""
    from unittest.mock import patch

    with patch("app.auth.access.is_user_admin", side_effect=RuntimeError("DB unavailable")):
        assert _admin_listing("admin1") == {"catalog"}


def test_list_tools_hides_admin_tools_from_an_admin_who_paused_elevation(seeded_app):
    """The predicate mirrors ``require_admin`` — Admin membership AND the
    elevation consent gate — so a paused admin's listing matches what their
    calls would actually do (403 ``admin_elevation_paused``)."""
    from unittest.mock import patch

    with patch("app.auth.elevation.elevation_paused", return_value=True):
        assert _admin_listing("admin1") == {"catalog"}


def test_admin_tool_family_includes_prefix_and_admin_gated_tools():
    """The hide-set is derived from ``FOUNDATION_TOOL_NAMES``, not from the
    live listing — which is what keeps a passthrough tool an admin happens to
    expose as ``admin_something`` out of it."""
    from app.api.mcp.foundation_tools import ADMIN_GATED_TOOL_NAMES, ADMIN_TOOL_NAMES, FOUNDATION_TOOL_NAMES

    assert ADMIN_TOOL_NAMES == {n for n in FOUNDATION_TOOL_NAMES if n.startswith("admin_")} | set(
        ADMIN_GATED_TOOL_NAMES
    )


def test_every_admin_tool_documents_its_admin_gate():
    """The hide-set only contains tools that callers without admin access
    cannot use."""
    pytest.importorskip("mcp", reason="mcp package not installed")
    import asyncio

    from app.api import mcp_http
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, TOOL_DOCS

    tools = {t.name: t for t in asyncio.run(mcp_http.mcp.list_tools())}
    for name in sorted(ADMIN_TOOL_NAMES):
        doc = (TOOL_DOCS.get(name) or "") + (tools[name].description or "")
        assert "admin" in doc.lower(), f"{name} is named admin_* but never says it is admin-gated"


def test_get_source_matches_source_detail_payload_wire_shape(seeded_app):
    from app.api.mcp_passthrough import SourceDetailDTO, source_detail_payload

    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    user = {"id": "analyst1", "email": "analyst1@example.com"}
    raw = source_detail_payload("src_test", user)
    assert raw is not None

    r = client.get(
        "/api/mcp/passthrough/sources/src_test",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    typed = SourceDetailDTO(**raw)
    assert r.json() == typed.model_dump()
    assert r.json() == raw


def test_get_source_shared_source_has_no_auth_kind_or_state(seeded_app):
    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/sources/src_test",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scope"] == "shared"
    assert body["auth_kind"] is None
    assert body["state"] is None
    assert {t["name"] for t in body["tools"]} == {"lookup"}


def test_get_source_404_for_unknown_source(seeded_app):
    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/sources/does-not-exist",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "connection_not_found"


def test_get_source_404_for_source_the_caller_has_no_visible_tool_on(seeded_app):
    _seed_two_tools_two_groups(analyst_id="ungranted_analyst")
    client = seeded_app["client"]
    r = client.get(
        "/api/mcp/passthrough/sources/src_test",
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"] == "connection_not_found"


def test_list_omits_tool_with_malformed_input_schema_and_keeps_others(seeded_app):
    _seed_two_tools_two_groups()
    conn = get_system_db()
    ToolRegistryRepository(conn).upsert(
        tool_id="test-upstream.broken",
        source_id="src_test",
        original_name="broken",
        exposed_name="broken",
        mode=PASSTHROUGH,
        input_schema={"type": "object", "properties": {}, "required": 7},
    )
    conn.close()
    r = seeded_app["client"].get(
        "/api/mcp/passthrough/tools",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 200, r.text
    ids = {t["tool_id"] for t in r.json()}
    assert "test-upstream.broken" not in ids
    assert {"test-upstream.lookup", "test-upstream.private"} <= ids


def test_invoke_per_user_unreadable_credential_refuses_with_retryable_403(seeded_app, monkeypatch):
    from app.api.mcp_policy import credential_read_refusal
    from src import repositories

    class _Unreachable:
        def get(self, *_args, **_kwargs):
            raise ConnectionError("state database unreachable")

    _seed_per_user_passthrough_tool()
    monkeypatch.setattr(repositories, "per_user_secrets_repo", lambda: _Unreachable())
    client = seeded_app["client"]
    with _patch_upstream_call(text="LEAK") as mock:
        r = client.post(
            "/api/mcp/passthrough/tools/pu-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == credential_read_refusal({"id": "src_pu_pt", "name": "pu-upstream"})
    mock.assert_not_called()


def test_invoke_credential_unreadable_at_forward_time_is_a_403_not_a_502(seeded_app):
    from app.api.mcp_policy import credential_read_refusal
    from connectors.mcp.client import PerUserCredentialUnavailable

    _seed_two_tools_two_groups()
    client = seeded_app["client"]
    with _patch_upstream_call(raise_exc=PerUserCredentialUnavailable("src_x")):
        r = client.post(
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {"q": "Alice"}},
        )
    assert r.status_code == 403, r.text
    assert r.json()["detail"] == credential_read_refusal({"id": "src_test", "name": "test-upstream"})


@pytest.mark.parametrize("switched_on", [True, False])
def test_the_exact_answer_tool_follows_its_own_switch(monkeypatch, switched_on):
    from app import instance_config
    from app.api.mcp.foundation_tools import feature_hidden_tool_names

    real_get_value = instance_config.get_value

    def configured(*keys, default=None):
        return switched_on if keys == ("graph", "exact_answers") else real_get_value(*keys, default=default)

    monkeypatch.setattr(instance_config, "feature_enabled_with_legacy", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(instance_config, "get_value", configured)
    assert ("graph_aggregate" in feature_hidden_tool_names()) is not switched_on


def test_invoke_409_when_the_source_is_disabled(seeded_app):
    _seed_two_tools_two_groups()
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id="src_test", name="test-upstream", transport="stdio", command="/bin/true", args=[], enabled=False
    )
    conn.close()
    with _patch_upstream_call(text="LEAK") as mock:
        r = seeded_app["client"].post(
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 409, r.text
    assert "disabled or was removed" in r.json()["detail"]
    mock.assert_not_called()


def test_invoke_missing_reader_credential_at_forward_time_is_a_403(seeded_app):
    from connectors.mcp.client import ReaderCredentialRequired

    _seed_two_tools_two_groups()
    with _patch_upstream_call(raise_exc=ReaderCredentialRequired("src_test")):
        r = seeded_app["client"].post(
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 403, r.text
    assert "not connected to 'test-upstream'" in r.json()["detail"]


def test_invoke_tool_error_stays_a_200_with_is_error(seeded_app):
    _seed_two_tools_two_groups()
    with _patch_upstream_call(text="upstream said no", is_error=True):
        r = seeded_app["client"].post(
            "/api/mcp/passthrough/tools/test-upstream.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
            json={"arguments": {}, "for_model": True},
        )
    assert r.status_code == 200, r.text
    assert r.json() == {"is_error": True, "text": "upstream said no", "data": None, "images": []}


def test_invoke_429_names_the_wait_in_whole_seconds(seeded_app):
    from app.api.mcp_policy import reset_rate_buckets_for_tests

    reset_rate_buckets_for_tests()
    _seed_rate_limited_tool(cap=1)
    with _patch_upstream_call(text="ok"):
        for expected in (200, 429):
            r = seeded_app["client"].post(
                "/api/mcp/passthrough/tools/rl-up.search/call",
                headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
                json={"arguments": {}},
            )
            assert r.status_code == expected, r.text
    assert 1 <= int(r.headers["Retry-After"]) <= 61
    assert "rate limit exceeded" in r.json()["detail"]
    reset_rate_buckets_for_tests()


def test_invoke_tool_error_on_a_pii_tool_masks_personal_fields(seeded_app):
    from connectors.mcp.client import ToolCallResult

    _seed_pii_tool()
    document = '{"error": "denied", "email": "a@x.example"}'
    result = ToolCallResult(text=document, data=None, is_error=True, error_text=document, error_document=document)
    with patch("app.api.mcp_passthrough.call_tool_async", new=AsyncMock(return_value=result)) as upstream:
        r = seeded_app["client"].post(
            "/api/mcp/passthrough/tools/pii-up.lookup/call",
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
            json={"arguments": {}},
        )
    assert r.status_code == 200, r.text
    assert r.json()["is_error"] is True
    assert "a@x.example" not in r.text
    assert "denied" in r.json()["text"]
    assert "max_text_bytes" not in upstream.await_args.kwargs


def _images_switch(monkeypatch, state: dict) -> None:
    from app import switches

    real = switches.switch_value
    monkeypatch.setattr(
        switches,
        "switch_value",
        lambda name: state["on"] if name == "mcp_passthrough_images" else real(name),
    )


def _image_result(*, text="", data=None, is_error=False):
    from connectors.mcp.client import RawImage, ToolCallResult
    from tests.test_mcp_images import _encoded

    return ToolCallResult(
        text=text, data=data, is_error=is_error, images=(RawImage("image/png", _encoded(size=(8, 8))),)
    )


def _invoke(client, token, tool_id="test-upstream.lookup", for_model=True):
    return client.post(
        f"/api/mcp/passthrough/tools/{tool_id}/call",
        headers={"Authorization": f"Bearer {token}"},
        json={"arguments": {}, "for_model": for_model},
    )


def _upstream_returns(result):
    return patch("app.api.mcp_passthrough.call_tool_async", new=AsyncMock(return_value=result))


def test_invoke_delivers_an_image_with_a_summary_and_counts_it_in_the_audit(seeded_app, monkeypatch):
    from src.repositories import audit_repo

    _seed_two_tools_two_groups()
    _images_switch(monkeypatch, {"on": True})
    result = _image_result()
    image = result.images[0]
    with _upstream_returns(result):
        for_model = _invoke(seeded_app["client"], seeded_app["admin_token"])
        raw = _invoke(seeded_app["client"], seeded_app["admin_token"], for_model=False)
    assert for_model.status_code == 200, for_model.text
    body = for_model.json()
    assert body["images"] == [{"mime_type": "image/png", "data": image.data}]
    assert body["text"].startswith("The tool returned 1 image (image/png")
    assert raw.json()["images"] == body["images"]
    assert raw.json()["text"] == ""

    rows, _ = audit_repo().query(action="mcp.passthrough_call", limit=1)
    params = rows[0]["params"] if isinstance(rows[0]["params"], dict) else json.loads(rows[0]["params"])
    assert params["images_received"] == 1
    assert params["images_delivered"] == 1
    assert params["image_bytes_delivered"] > 0
    assert image.data not in json.dumps(params)


def test_invoke_with_images_off_answers_exactly_as_before(seeded_app, monkeypatch):
    _seed_two_tools_two_groups()
    _images_switch(monkeypatch, {"on": False})
    with _upstream_returns(_image_result(text='{"hit": 1}', data={"hit": 1})):
        r = _invoke(seeded_app["client"], seeded_app["admin_token"])
    assert r.status_code == 200, r.text
    assert r.json() == {"is_error": False, "text": '{"hit": 1}', "data": {"hit": 1}, "images": []}


def test_invoke_withholds_images_from_a_tool_with_personal_fields(seeded_app, monkeypatch):
    _seed_pii_tool()
    _images_switch(monkeypatch, {"on": True})
    with _upstream_returns(_image_result(text='{"email": "a@x"}', data={"email": "a@x"})):
        r = _invoke(seeded_app["client"], seeded_app["analyst_token"], tool_id="pii-up.lookup")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["images"] == []
    assert body["data"]["email"] == "[REDACTED]"
    assert "1 image withheld: this tool masks personal fields" in body["text"]


def test_invoke_withholds_images_from_an_error_result_and_keeps_it_an_error(seeded_app, monkeypatch):
    _seed_two_tools_two_groups()
    _images_switch(monkeypatch, {"on": True})
    with _upstream_returns(_image_result(text="view not found", is_error=True)):
        r = _invoke(seeded_app["client"], seeded_app["admin_token"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_error"] is True
    assert body["images"] == []
    assert body["text"] == "view not found"


def test_a_switch_change_during_a_call_applies_from_the_next_call(seeded_app, monkeypatch):
    _seed_two_tools_two_groups()
    state = {"on": True}
    _images_switch(monkeypatch, state)
    result = _image_result()

    async def _flip(*_args, **_kwargs):
        state["on"] = False
        return result

    with patch("app.api.mcp_passthrough.call_tool_async", new=AsyncMock(side_effect=_flip)):
        first = _invoke(seeded_app["client"], seeded_app["admin_token"])
        second = _invoke(seeded_app["client"], seeded_app["admin_token"])
    assert len(first.json()["images"]) == 1
    assert second.json()["images"] == []


def test_both_passthrough_paths_deliver_the_same_images_from_one_fixture(seeded_app, monkeypatch):
    import asyncio

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp import tools_generator as tg
    from cli.mcp._dynamic_passthrough import register_passthrough_tools

    _seed_two_tools_two_groups()
    _images_switch(monkeypatch, {"on": True})
    result = _image_result()
    with _upstream_returns(result):
        rest = _invoke(seeded_app["client"], seeded_app["admin_token"]).json()

    stdio = MCPServer("AgnesImages", instructions="t")
    listing = [
        {
            "tool_id": "test-upstream.lookup",
            "source_name": "test-upstream",
            "exposed_name": "lookup",
            "description": "Look up.",
            "input_schema": {"type": "object", "properties": {}},
        }
    ]
    with patch("cli.mcp._dynamic_passthrough.api_get_json", return_value=listing):
        with patch("cli.mcp._dynamic_passthrough.api_post_json", return_value=rest):
            register_passthrough_tools(stdio)
            path_a = stdio._tool_manager.get_tool("test-upstream.lookup").fn()

    async def _upstream(*_args, **_kwargs):
        return result

    monkeypatch.setattr(tg, "call_tool_async", _upstream)
    path_b = asyncio.run(
        tg._forward_with_gates(
            source={"id": "src1", "name": "fake"}, original_name="lookup", arguments={}, caller="admin1", tool_id=None
        )
    )
    assert [block.type for block in path_a.content] == ["text", "image"]
    assert path_a.content == path_b.content
    assert path_b.content[1].data == result.images[0].data


def test_invoke_withholds_images_from_an_error_shaped_result(seeded_app, monkeypatch):
    from src.repositories import audit_repo

    _seed_two_tools_two_groups()
    _images_switch(monkeypatch, {"on": True})
    with _upstream_returns(_image_result(text='{"error": "not found"}', data={"error": "not found"})):
        r = _invoke(seeded_app["client"], seeded_app["admin_token"])
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["images"] == []
    assert body["text"] == '{"error": "not found"}'
    rows, _ = audit_repo().query(action="mcp.passthrough_call", limit=1)
    params = rows[0]["params"] if isinstance(rows[0]["params"], dict) else json.loads(rows[0]["params"])
    assert params["image_withheld_reasons"] == ["error_result"]
