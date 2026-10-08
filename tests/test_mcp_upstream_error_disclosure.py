from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from mcp.server.mcpserver import MCPServer

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository
from src.repositories.tool_registry import PASSTHROUGH, ToolRegistryRepository
from src.repositories.user_group_members import UserGroupMembersRepository
from src.repositories.user_groups import UserGroupsRepository

INTERNAL_URL = "http://mcp.internal.example:8080/mcp"
SOURCE_NAME = "CRM Tools"


def _http_401(url: str = INTERNAL_URL) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", url)
    return httpx.HTTPStatusError(
        f"Client error '401 Unauthorized' for url '{url}'\nFor more information check: https://developer.mozilla.org",
        request=request,
        response=httpx.Response(401, request=request),
    )


def _grouped(exc: BaseException) -> BaseExceptionGroup:
    return BaseExceptionGroup("unhandled errors in a TaskGroup", [exc])


def _seed(
    *,
    source_id: str = "src_err",
    tool_id: str = "err.lookup",
    exposed_name: str = "err_lookup",
    url: str = INTERNAL_URL,
    name: str | None = SOURCE_NAME,
) -> None:
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(id=source_id, name=name, transport="http", url=url, auth_method="bearer")
    tools = ToolRegistryRepository(conn)
    tools.upsert(
        tool_id=tool_id,
        source_id=source_id,
        original_name="lookup",
        exposed_name=exposed_name,
        mode=PASSTHROUGH,
        description="upstream error disclosure test",
    )
    grp = UserGroupsRepository(conn).create(name=f"grp-{tool_id}", description=None)
    tools.add_grant(tool_id, grp["id"])
    UserGroupMembersRepository(conn).add_member("analyst1", grp["id"], source="system_seed")
    conn.close()


def _rest_call(seeded_app, token_key: str, tool_id: str, raise_exc: BaseException):
    with patch("app.api.mcp_passthrough.call_tool_async", new=AsyncMock(side_effect=raise_exc)):
        return seeded_app["client"].post(
            f"/api/mcp/passthrough/tools/{tool_id}/call",
            headers={"Authorization": f"Bearer {seeded_app[token_key]}"},
            json={"arguments": {}},
        )


def _closure(exposed_name: str, caller_id_fn):
    from app.api.mcp.tools_generator import install_passthrough
    from mcp.server.mcpserver.exceptions import ToolError

    mcp = MCPServer("Test", instructions="t")
    install_passthrough(mcp, caller_id_fn=caller_id_fn)

    async def call(arguments=None):
        try:
            result = await mcp.call_tool(exposed_name, arguments or {})
        except ToolError as exc:
            raise RuntimeError(str(exc)) from exc
        return result.content[0].text

    return call


def _transport_error(fn, raise_exc: BaseException) -> str:
    with (
        patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(side_effect=raise_exc)),
        pytest.raises(RuntimeError) as excinfo,
    ):
        asyncio.run(fn())
    return str(excinfo.value)


def test_helper_withholds_url_origin_and_host_from_a_non_admin():
    from app.api.mcp_policy import caller_safe_upstream_error

    source = {"id": "src_err", "name": SOURCE_NAME, "url": INTERNAL_URL}
    message = caller_safe_upstream_error(
        RuntimeError(
            "boom at HTTP://MCP.INTERNAL.EXAMPLE:8080/mcp, origin http://mcp.internal.example:8080, "
            "host mcp.internal.example:8080, bare mcp.internal.example"
        ),
        source,
        is_admin=False,
    )
    assert "mcp.internal.example" not in message.lower()
    assert "8080" not in message
    assert message.startswith(f"upstream call to {SOURCE_NAME} failed: RuntimeError: boom at {SOURCE_NAME}")


def test_helper_keeps_the_leaf_type_and_message_for_a_non_admin():
    from app.api.mcp_policy import caller_safe_upstream_error

    source = {"id": "src_err", "name": SOURCE_NAME, "url": INTERNAL_URL}
    message = caller_safe_upstream_error(_grouped(_http_401()), source, is_admin=False)
    assert message == (
        f"upstream call to {SOURCE_NAME} failed: HTTPStatusError: Client error '401 Unauthorized' for url '{SOURCE_NAME}'"
    )


def test_helper_gives_an_admin_the_current_detail_unchanged():
    from app.api.mcp_policy import caller_safe_upstream_error
    from connectors.mcp.client import exc_summary

    exc = _grouped(_http_401())
    source = {"id": "src_err", "name": SOURCE_NAME, "url": INTERNAL_URL}
    assert caller_safe_upstream_error(exc, source, is_admin=True) == f"upstream call failed: {exc_summary(exc)}"


def test_helper_falls_back_to_the_source_id_without_a_name():
    from app.api.mcp_policy import caller_safe_upstream_error

    message = caller_safe_upstream_error(_http_401(), {"id": "src_err", "url": INTERNAL_URL}, is_admin=False)
    assert "mcp.internal.example" not in message
    assert message.startswith("upstream call to src_err failed:")
    assert "for url 'src_err'" in message


def test_helper_passes_an_error_without_the_url_through_unchanged():
    from app.api.mcp_policy import caller_safe_upstream_error

    message = caller_safe_upstream_error(
        RuntimeError("McpError: tool 'lookup' needs argument 'id'"),
        {"id": "src_err", "name": SOURCE_NAME, "url": "http://mcp:8080/mcp"},
        is_admin=False,
    )
    assert (
        message == f"upstream call to {SOURCE_NAME} failed: RuntimeError: McpError: tool 'lookup' needs argument 'id'"
    )


def test_helper_withholds_the_idna_form_of_an_internationalized_host():
    from app.api.mcp_policy import caller_safe_upstream_error

    source = {"id": "src_idn", "name": SOURCE_NAME, "url": "https://bücher.internal:8443/mcp"}
    message = caller_safe_upstream_error(
        _grouped(_http_401("https://xn--bcher-kva.internal:8443/mcp")), source, is_admin=False
    )
    assert "xn--bcher-kva" not in message
    assert "bücher" not in message
    assert "8443" not in message


@pytest.mark.parametrize(
    ("url", "netloc", "host"),
    [
        ("http://[fd00::5]:8080/mcp", "[fd00::5]:8080", "fd00::5"),
        ("http://10.0.0.5:8080/mcp", "10.0.0.5:8080", "10.0.0.5"),
        ("http://mcp.internal.example/mcp", "mcp.internal.example", "mcp.internal.example"),
    ],
)
def test_helper_withholds_ipv6_ipv4_and_portless_hosts(url, netloc, host):
    from app.api.mcp_policy import caller_safe_upstream_error

    source = {"id": "src_any", "name": SOURCE_NAME, "url": url}
    message = caller_safe_upstream_error(
        RuntimeError(f"connect to {netloc} failed; host {host}; url {url}"), source, is_admin=False
    )
    assert host not in message


def test_helper_leaves_words_matching_a_single_label_host_alone():
    from app.api.mcp_policy import caller_safe_upstream_error

    source = {"id": "src_short", "name": SOURCE_NAME, "url": "http://mcp:8080/mcp"}
    message = caller_safe_upstream_error(
        RuntimeError("McpError: tool 'mcp' needs argument 'mcp' (http://mcp:8080/mcp, mcp:8080)"),
        source,
        is_admin=False,
    )
    assert message == (
        f"upstream call to {SOURCE_NAME} failed: RuntimeError: McpError: tool 'mcp' needs argument 'mcp' "
        f"({SOURCE_NAME}, {SOURCE_NAME})"
    )


def test_rest_502_hides_the_upstream_address_from_a_granted_non_admin(seeded_app):
    _seed()
    r = _rest_call(seeded_app, "analyst_token", "err.lookup", _grouped(_http_401()))
    assert r.status_code == 502, r.text
    detail = r.json()["detail"]
    assert "mcp.internal.example" not in r.text
    assert SOURCE_NAME in detail
    assert "401 Unauthorized" in detail


def test_rest_502_hides_a_bare_httpx_error_too(seeded_app):
    _seed()
    r = _rest_call(seeded_app, "analyst_token", "err.lookup", _http_401())
    assert r.status_code == 502, r.text
    assert "mcp.internal.example" not in r.text
    assert "401 Unauthorized" in r.json()["detail"]


def test_rest_502_keeps_the_upstream_address_for_an_admin(seeded_app):
    _seed()
    r = _rest_call(seeded_app, "admin_token", "err.lookup", _grouped(_http_401()))
    assert r.status_code == 502, r.text
    assert INTERNAL_URL in r.json()["detail"]


def test_transport_tool_error_hides_the_upstream_address_from_a_granted_non_admin(seeded_app):
    _seed()
    message = _transport_error(_closure("err_lookup", lambda: "analyst1"), _grouped(_http_401()))
    assert "mcp.internal.example" not in message
    assert SOURCE_NAME in message
    assert "401 Unauthorized" in message


def test_transport_tool_error_keeps_the_upstream_address_for_an_admin(seeded_app):
    _seed()
    message = _transport_error(_closure("err_lookup", lambda: "admin1"), _grouped(_http_401()))
    assert INTERNAL_URL in message


def test_transport_tool_error_hides_the_upstream_address_from_an_agent_session(seeded_app):
    from app.api.mcp.tools_generator import _forward_with_gates
    from src.repositories import agents_repo

    _seed()
    agents_repo().create(
        id="agent-err",
        owner_user_id="analyst1",
        name="err agent",
        slug="agent-err",
        connections_mode="all",
    )
    with (
        patch("app.api.mcp.tools_generator.call_tool_async", new=AsyncMock(side_effect=_grouped(_http_401()))),
        pytest.raises(RuntimeError) as excinfo,
    ):
        asyncio.run(
            _forward_with_gates(
                source={"id": "src_err"},
                original_name="lookup",
                arguments={},
                caller="analyst1",
                tool_id="err.lookup",
                caller_agent_id="agent-err",
            )
        )
    assert "mcp.internal.example" not in str(excinfo.value)
    assert "401 Unauthorized" in str(excinfo.value)


def test_source_address_reaches_an_admin_and_never_a_non_admin_on_refusal_and_upstream_failure(seeded_app, monkeypatch):
    refused_url = "http://169.254.169.254/mcp"
    _seed(source_id="src_both", tool_id="both.lookup", exposed_name="both_lookup", url=refused_url)
    failure = _grouped(_http_401(refused_url))

    monkeypatch.setenv("AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE", "true")
    refused_analyst = _rest_call(seeded_app, "analyst_token", "both.lookup", failure)
    refused_admin = _rest_call(seeded_app, "admin_token", "both.lookup", failure)
    assert refused_analyst.status_code == refused_admin.status_code == 409
    assert "169.254.169.254" not in refused_analyst.text
    assert "169.254.169.254" in refused_admin.text

    monkeypatch.setenv("AGNES_MCP_SOURCE_URL_RUNTIME_ENFORCE", "false")
    upstream_analyst = _rest_call(seeded_app, "analyst_token", "both.lookup", failure)
    upstream_admin = _rest_call(seeded_app, "admin_token", "both.lookup", failure)
    assert upstream_analyst.status_code == upstream_admin.status_code == 502
    assert "169.254.169.254" not in upstream_analyst.text
    assert "169.254.169.254" in upstream_admin.text
