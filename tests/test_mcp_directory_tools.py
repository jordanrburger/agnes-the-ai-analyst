from __future__ import annotations

import asyncio

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")


def _tools():
    from app.api import mcp_http

    return {t.name: t for t in asyncio.run(mcp_http.mcp.list_tools())}


def test_directory_unit_takes_unit_and_the_correction_tool_takes_email():
    tools = _tools()
    assert list(tools["directory_unit"].input_schema["properties"]) == ["unit"]
    assert tools["directory_unit"].input_schema["required"] == ["unit"]
    assert "email" in tools["directory_correction_report"].input_schema["properties"]
    assert "about_email" not in tools["directory_correction_report"].input_schema["properties"]


def test_the_two_search_tools_say_when_to_use_which():
    tools = _tools()
    assert "find_capability" in tools["directory_search"].description
    assert "directory_search" in tools["find_capability"].description


def test_the_correction_queue_has_admin_tools():
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, FOUNDATION_TOOL_NAMES, PEOPLE_TOOL_NAMES

    names = {"admin_directory_corrections", "admin_directory_correction_decide", "admin_directory_orphans"}
    assert names <= set(FOUNDATION_TOOL_NAMES) & set(ADMIN_TOOL_NAMES) & set(PEOPLE_TOOL_NAMES)
    tools = _tools()
    assert tools["admin_directory_corrections"].annotations.read_only_hint is True
    assert tools["admin_directory_correction_decide"].annotations.read_only_hint is False


def test_a_refusal_with_an_error_code_reaches_the_model_as_the_servers_message():
    from app.api.mcp.foundation_tools import _raise_for_status_with_detail

    request = httpx.Request("POST", "http://server/api/directory/corrections")
    response = httpx.Response(
        409,
        json={"detail": {"error": "correction_name_from_account", "message": "The name comes from their account."}},
        request=request,
    )
    with pytest.raises(httpx.HTTPStatusError) as exc:
        _raise_for_status_with_detail(response)
    assert str(exc.value) == "409 Conflict — The name comes from their account. (correction_name_from_account)"
