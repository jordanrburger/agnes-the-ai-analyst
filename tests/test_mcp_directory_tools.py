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
    assert list(tools["directory_unit"].input_schema["properties"]) == ["unit", "responsibilities"]
    assert tools["directory_unit"].input_schema["required"] == ["unit"]
    assert "email" in tools["directory_correction_report"].input_schema["properties"]
    assert "about_email" not in tools["directory_correction_report"].input_schema["properties"]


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


def test_the_main_source_is_read_and_previewed_over_mcp_but_never_set():
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES, PEOPLE_TOOL_NAMES

    tools = _tools()
    for name in (
        "admin_directory_main_source",
        "admin_directory_main_source_preview",
        "admin_directory_only_in_provider",
        "admin_directory_provider_notices",
    ):
        assert name in tools and name in FOUNDATION_TOOL_NAMES and name in PEOPLE_TOOL_NAMES
    assert not [n for n in tools if n.startswith("admin_directory_main_source_set")]
    assert "held_empty" in tools["admin_directory_source_update"].input_schema["properties"]
    assert {"included", "ignored", "left"} <= set(tools["admin_directory_person_set"].input_schema["properties"])
