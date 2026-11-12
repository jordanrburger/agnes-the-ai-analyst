from __future__ import annotations

import asyncio
import logging

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository

METADATA_URL = "http://169.254.169.254/mcp"


class _HeadersReached(Exception):
    pass


class _StdioReached(Exception):
    pass


@pytest.fixture
def enforce_default(monkeypatch):
    monkeypatch.delenv("AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE", raising=False)


@pytest.fixture
def headers_must_not_run(monkeypatch):
    from connectors.mcp import client

    async def _fail(*_a, **_k):
        pytest.fail("credentials were resolved for a refused url")

    monkeypatch.setattr(client, "_resolve_http_headers_async", _fail)


@pytest.fixture
def headers_sentinel(monkeypatch):
    from connectors.mcp import client

    async def _reached(*_a, **_k):
        raise _HeadersReached()

    monkeypatch.setattr(client, "_resolve_http_headers_async", _reached)


def _http_source(url: str, transport: str = "http") -> dict:
    return {"id": "src_dial", "name": "Dial Source", "transport": transport, "url": url, "auth_method": "bearer"}


def test_getter_defaults_on(enforce_default):
    from app.instance_config import get_mcp_source_url_runtime_enforce

    assert get_mcp_source_url_runtime_enforce() is True


def test_switch_default_and_admin_field_default_are_on():
    from app.api.admin import _KNOWN_FIELDS
    from app.switches import SWITCHES

    switch = next(s for s in SWITCHES if s.name == "mcp_source_url_runtime_enforce")
    assert switch.default is True
    assert _KNOWN_FIELDS["mcp"]["source_url_runtime_enforce"]["default"] is True


@pytest.mark.parametrize("transport", ["http", "sse"])
def test_call_tool_refuses_metadata_url_before_credentials(enforce_default, headers_must_not_run, transport):
    from app.api.mcp_policy import SourceUrlRefused
    from connectors.mcp.client import call_tool_async

    with pytest.raises(SourceUrlRefused):
        asyncio.run(call_tool_async(_http_source(METADATA_URL, transport), "lookup"))


def test_list_tools_refuses_metadata_url_before_credentials(enforce_default, headers_must_not_run):
    from app.api.mcp_policy import SourceUrlRefused
    from connectors.mcp.client import list_tools_async

    with pytest.raises(SourceUrlRefused):
        asyncio.run(list_tools_async(_http_source(METADATA_URL)))


def test_scheduled_materialize_refuses_metadata_url(enforce_default, headers_must_not_run, tmp_path):
    from app.api.mcp_policy import SourceUrlRefused
    from connectors.mcp.extractor import _materialize_one_tool_async

    tool = {"original_name": "lookup", "exposed_name": "lookup"}
    with pytest.raises(SourceUrlRefused):
        asyncio.run(_materialize_one_tool_async(source=_http_source(METADATA_URL), tool=tool, output_path=tmp_path))


def test_admin_introspect_refuses_metadata_url(enforce_default, headers_must_not_run):
    from app.api.mcp_policy import SourceUrlRefused
    from connectors.mcp.extractor import introspect_source_async

    with pytest.raises(SourceUrlRefused):
        asyncio.run(introspect_source_async(_http_source(METADATA_URL)))


def test_refusal_on_client_path_names_the_switch(enforce_default, headers_must_not_run):
    from app.api.mcp_policy import SourceUrlRefused
    from connectors.mcp.client import call_tool_async

    with pytest.raises(SourceUrlRefused) as excinfo:
        asyncio.run(call_tool_async(_http_source("http://8.8.8.8/mcp"), "lookup"))
    assert excinfo.value.switch == "mcp.source_url_runtime_enforce"


@pytest.mark.parametrize(
    "url",
    [
        "http://10.0.0.5:8080/mcp",
        "http://localhost:3000/mcp",
        "http://mcp.internal:8080/mcp",
        "https://mcp.vendor.example/mcp",
    ],
)
def test_private_loopback_and_hostname_sources_still_dial(enforce_default, headers_sentinel, url):
    from connectors.mcp.client import call_tool_async

    with pytest.raises(_HeadersReached):
        asyncio.run(call_tool_async(_http_source(url), "lookup"))


def test_stdio_source_is_never_judged(enforce_default, monkeypatch):
    from connectors.mcp import client, session_pool

    def _stdio(*_a, **_k):
        raise _StdioReached()

    monkeypatch.setattr(session_pool, "pool_enabled", lambda: False)
    monkeypatch.setattr(client, "stdio_client", _stdio)
    source = {"id": "s", "name": "s", "transport": "stdio", "command": "true", "url": METADATA_URL}
    with pytest.raises(_StdioReached):
        asyncio.run(client.call_tool_async(source, "lookup"))


def test_switch_explicitly_off_restores_the_unenforced_dial(monkeypatch, headers_sentinel):
    from connectors.mcp.client import call_tool_async

    monkeypatch.setenv("AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE", "false")
    with pytest.raises(_HeadersReached):
        asyncio.run(call_tool_async(_http_source(METADATA_URL), "lookup"))


def _seed(source_id: str, **over) -> None:
    row = {"id": source_id, "name": f"name-{source_id}", "transport": "http", "url": "https://mcp.vendor.example/mcp"}
    row.update(over)
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(**row)
    conn.close()


def _snapshot() -> list[dict]:
    from src.repositories import mcp_sources_repo

    return sorted(mcp_sources_repo().list_all(), key=lambda r: r["id"])


def test_startup_report_warns_once_per_refused_row_and_never_mutates(seeded_app, enforce_default, caplog):
    from app.api.mcp_policy import report_refused_mcp_source_urls

    _seed("src_refused", url=METADATA_URL, enabled=True)
    _seed("src_ok", url="https://mcp.vendor.example/mcp", enabled=True)
    _seed("src_stdio", transport="stdio", command="true", url=METADATA_URL, enabled=True)
    _seed("src_disabled", url=METADATA_URL, enabled=False)
    before = _snapshot()

    with caplog.at_level(logging.INFO, logger="app.api.mcp_policy"):
        report_refused_mcp_source_urls()

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING and r.name == "app.api.mcp_policy"]
    assert len(warnings) == 1
    message = warnings[0].getMessage()
    assert "src_refused" in message
    assert "name-src_refused" in message
    assert "blocked_range" in message
    assert "mcp.source_url_runtime_enforce" in message
    infos = [r for r in caplog.records if r.levelno == logging.INFO and r.name == "app.api.mcp_policy"]
    assert len(infos) == 1
    assert _snapshot() == before


def test_startup_report_never_raises(monkeypatch, caplog):
    import src.repositories as repos
    from app.api.mcp_policy import report_refused_mcp_source_urls

    def _boom():
        raise RuntimeError("repository unavailable")

    monkeypatch.setattr(repos, "mcp_sources_repo", _boom)
    with caplog.at_level(logging.ERROR, logger="app.api.mcp_policy"):
        assert report_refused_mcp_source_urls() == 0

    errors = [r for r in caplog.records if r.levelno == logging.ERROR and r.name == "app.api.mcp_policy"]
    assert len(errors) == 1
    assert errors[0].exc_info[0] is RuntimeError


def _seed_granted_http_tool(source_id: str, tool_id: str, exposed_name: str, url: str) -> None:
    from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    MCPSourceRepository(conn).upsert(id=source_id, name=source_id, transport="http", url=url, auth_method="bearer")
    tools = ToolRegistryRepository(conn)
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="lookup",
        exposed_name=exposed_name,
        mode=PASSTHROUGH,
        description="dial floor race test",
    )
    grp = UserGroupsRepository(conn).create(name=f"grp-{tool_id}", description=None)
    tools.add_grant(tool_id, grp["id"])
    UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="system_seed")
    conn.close()


def _refused_at_dial(source_id: str) -> Exception:
    from app.api.mcp_policy import SourceUrlRefused

    return SourceUrlRefused({"id": source_id, "name": source_id}, "address_in_blocked_range: 169.254.169.254")


@pytest.mark.parametrize(("token_key", "admin"), [("analyst_token", False), ("admin_token", True)])
def test_rest_refusal_raised_at_the_dial_gets_the_seam_response(seeded_app, token_key, admin):
    from unittest.mock import AsyncMock, patch

    _seed_granted_http_tool("src_race_rest", "race.rest", "race_rest", "https://mcp.vendor.example/mcp")
    with patch("app.api.mcp_passthrough.call_tool_async", new=AsyncMock(side_effect=_refused_at_dial("src_race_rest"))):
        r = seeded_app["client"].post(
            "/api/mcp/passthrough/tools/race.rest/call",
            headers={"Authorization": f"Bearer {seeded_app[token_key]}"},
            json={"arguments": {}},
        )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["error"] == "mcp_source_url_refused"
    assert ("169.254.169.254" in r.text) is admin


def test_transport_refusal_raised_at_the_dial_gets_the_seam_message(seeded_app):
    from unittest.mock import AsyncMock, patch

    from app.api.mcp.tools_generator import _forward_with_gates

    _seed_granted_http_tool("src_race_mcp", "race.mcp", "race_mcp", "https://mcp.vendor.example/mcp")
    with (
        patch(
            "app.api.mcp.tools_generator.call_tool_async",
            new=AsyncMock(side_effect=_refused_at_dial("src_race_mcp")),
        ),
        pytest.raises(RuntimeError, match="Ask an admin") as excinfo,
    ):
        asyncio.run(
            _forward_with_gates(
                source={"id": "src_race_mcp"},
                original_name="lookup",
                arguments={},
                caller="analyst1",
                tool_id="race.mcp",
            )
        )
    assert "169.254.169.254" not in str(excinfo.value)
