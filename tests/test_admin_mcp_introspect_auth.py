"""Connect probes (introspect / classify / test) on /api/admin/mcp-sources.

Two behaviors guarded here:

1. ExceptionGroup unwrapping — the MCP SDK's streamable-http client wraps
   the real failure (e.g. an httpx 401) in an anyio TaskGroup, whose str()
   is just "unhandled errors in a TaskGroup (1 sub-exception)". The admin
   UI must see the leaf cause instead.
2. per_user-scoped sources: the probes prefer the calling admin's own
   connected secret when one exists, and otherwise stay on the caller-less
   shared-vault path (the pre-existing behavior for shared sources).
"""

from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.secrets_vault import _reset_ephemeral_key_for_tests
from connectors.mcp.client import exc_summary as _exc_summary
from src.db import get_system_db
from src.repositories import per_user_secrets_repo
from src.repositories.mcp_sources import MCPSourceRepository


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _seed_source(source_id: str = "src_probe", *, scope: str = "shared", auth_method: str = "bearer") -> None:
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id=source_id,
        name=f"probe-{source_id}",
        transport="http",
        url="https://upstream.example.com/mcp",
        auth_method=auth_method,
        scope=scope,
    )
    conn.close()


# ── _exc_summary unit tests ───────────────────────────────────────────────


def test_exc_summary_plain_exception():
    assert _exc_summary(ValueError("boom")) == "ValueError: boom"


def test_exc_summary_empty_message_falls_back_to_type():
    assert _exc_summary(RuntimeError()) == "RuntimeError"


def test_exc_summary_unwraps_nested_exception_groups():
    leaf = RuntimeError("Client error '401 Unauthorized' for url 'https://x/mcp/'")
    grouped = ExceptionGroup(
        "unhandled errors in a TaskGroup",
        [ExceptionGroup("unhandled errors in a TaskGroup", [leaf])],
    )
    out = _exc_summary(grouped)
    assert "401 Unauthorized" in out
    assert "TaskGroup" not in out


def test_exc_summary_keeps_first_line_and_dedupes():
    leaf = RuntimeError("401 Unauthorized\nFor more information check: https://mdn")
    grouped = ExceptionGroup("g", [leaf, RuntimeError("401 Unauthorized\nsecond line")])
    out = _exc_summary(grouped)
    assert out == "RuntimeError: 401 Unauthorized"


# ── endpoint error surfacing ──────────────────────────────────────────────


def _raise_grouped_401(source, *, caller_user_id=None):
    raise ExceptionGroup(
        "unhandled errors in a TaskGroup",
        [RuntimeError("Client error '401 Unauthorized' for url 'https://upstream.example.com/mcp'")],
    )


def test_introspect_surfaces_leaf_cause(seeded_app, monkeypatch):
    _seed_source()

    async def fake_list_tools(source, *, caller_user_id=None):
        _raise_grouped_401(source)

    monkeypatch.setattr("connectors.mcp.client.list_tools_async", fake_list_tools)
    r = seeded_app["client"].post(
        "/api/admin/mcp-sources/src_probe/introspect",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 502
    detail = r.json()["detail"]
    assert "401 Unauthorized" in detail
    assert "TaskGroup" not in detail


def test_test_endpoint_surfaces_leaf_cause(seeded_app, monkeypatch):
    _seed_source()

    async def fake_list_tools(source, *, caller_user_id=None):
        _raise_grouped_401(source)

    monkeypatch.setattr("connectors.mcp.client.list_tools_async", fake_list_tools)
    r = seeded_app["client"].post(
        "/api/admin/mcp-sources/src_probe/test",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False
    assert "401 Unauthorized" in body["error"]
    assert "TaskGroup" not in body["error"]


# ── per_user caller threading ─────────────────────────────────────────────


def _probe_caller_id(seeded_app, monkeypatch, source_id: str):
    captured = {}

    async def fake_list_tools(source, *, caller_user_id=None):
        captured["caller_user_id"] = caller_user_id
        return []

    monkeypatch.setattr("connectors.mcp.client.list_tools_async", fake_list_tools)
    r = seeded_app["client"].post(
        f"/api/admin/mcp-sources/{source_id}/introspect",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 200
    return captured["caller_user_id"]


def test_introspect_per_user_prefers_admins_own_secret(seeded_app, monkeypatch):
    _seed_source("src_pu", scope="per_user")
    per_user_secrets_repo().upsert("src_pu", "admin1", "admins-own-token")
    assert _probe_caller_id(seeded_app, monkeypatch, "src_pu") == "admin1"


def test_introspect_per_user_without_own_secret_stays_shared(seeded_app, monkeypatch):
    _seed_source("src_pu2", scope="per_user")
    assert _probe_caller_id(seeded_app, monkeypatch, "src_pu2") is None


def test_introspect_shared_scope_stays_callerless(seeded_app, monkeypatch):
    _seed_source("src_sh", scope="shared")
    per_user_secrets_repo().upsert("src_sh", "admin1", "irrelevant")
    assert _probe_caller_id(seeded_app, monkeypatch, "src_sh") is None


# ── classify carries the upstream readOnlyHint ────────────────────────────


def test_classify_proposals_carry_the_upstream_read_only_hint(seeded_app, monkeypatch):
    """`register-suggested` maps this onto `tool_registry.mutating`; without
    it every tool — writes included — was registered non-mutating."""
    from connectors.mcp.client import ToolInfo

    _seed_source()

    async def fake_list_tools(source, *, caller_user_id=None):
        schema = {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}
        return [
            ToolInfo(name="get_issue", description="Read", input_schema=schema, read_only=True),
            ToolInfo(name="save_comment", description="Comment", input_schema=schema, read_only=False),
            ToolInfo(name="search", description="Search", input_schema=schema),
        ]

    monkeypatch.setattr("connectors.mcp.client.list_tools_async", fake_list_tools)
    r = seeded_app["client"].post(
        "/api/admin/mcp-sources/src_probe/classify",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )
    assert r.status_code == 200, r.text
    by_name = {p["name"]: p["read_only"] for p in r.json()["proposals"]}
    assert by_name == {"get_issue": True, "save_comment": False, "search": None}


def test_oauth_source_never_proposes_or_accepts_materialize(seeded_app, monkeypatch):
    from connectors.mcp.client import ToolInfo

    _seed_source("src_oauth", scope="per_user", auth_method="oauth")

    async def fake_list_tools(source, *, caller_user_id=None):
        return [ToolInfo(name="list_recent_pages", description="Read", input_schema={"type": "object"})]

    monkeypatch.setattr("connectors.mcp.client.list_tools_async", fake_list_tools)
    headers = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
    r = seeded_app["client"].post("/api/admin/mcp-sources/src_oauth/classify", headers=headers)
    assert r.status_code == 200, r.text
    assert [p["suggested_mode"] for p in r.json()["proposals"]] == ["passthrough"]

    r = seeded_app["client"].post(
        "/api/admin/mcp-tools",
        headers=headers,
        json={
            "source_id": "src_oauth",
            "original_name": "list_recent_pages",
            "exposed_name": "notion_list_recent_pages",
            "mode": "materialize",
            "schedule": "0 */6 * * *",
        },
    )
    assert r.status_code == 400
    assert r.json()["detail"].startswith("materialize_needs_shared_credential")

    _seed_source("src_flip", scope="per_user")
    r = seeded_app["client"].post(
        "/api/admin/mcp-tools",
        headers=headers,
        json={
            "source_id": "src_flip",
            "original_name": "list_pages",
            "exposed_name": "flip_list_pages",
            "mode": "materialize",
            "schedule": "0 */6 * * *",
        },
    )
    assert r.status_code == 201, r.text
    r = seeded_app["client"].put("/api/admin/mcp-sources/src_flip", headers=headers, json={"auth_method": "oauth"})
    assert r.status_code == 409, r.text
    assert "flip_list_pages" in r.json()["detail"]
