import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

ADMIN_GATED_TOOL_NAMES = {
    "activity",
    "content_system_import_examples",
    "contribute_skill",
    "delete_contributed_skill",
    "list_contributed_skills",
    "design_system_import_examples",
    "issue_queue_list",
    "issue_resolve",
    "issue_unlink_external",
    "semantic_model_coverage",
    "semantic_layer_health",
    "semantic_model_coverage_tag",
    "semantic_model_coverage_untag",
    "mute_semantic_check",
    "semantic_mutes_list",
    "unmute_semantic_check",
    "semantic_feedback_list",
    "semantic_feedback_resolve",
    "semantic_model_detach",
    "semantic_model_reattach",
    "semantic_model_link_package",
    "semantic_model_unlink_package",
    "semantic_source_list",
    "semantic_source_add",
    "semantic_source_remove",
    "semantic_source_sync",
}

_ADMIN_ROUTE_BUT_VISIBLE: dict[str, str] = {}
FOUNDATION_TOOLS_PATH = Path(__file__).parents[1] / "app/api/mcp/foundation_tools.py"


def _tool_functions(tree: ast.Module) -> dict[str, ast.FunctionDef | ast.AsyncFunctionDef]:
    return {
        node.name: node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Name) and decorator.func.id == "tool"
            for decorator in node.decorator_list
        )
    }


def _body_without_docstring(node: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.stmt]:
    body = node.body
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        return body[1:]
    return body


def _string_values(node: ast.AST) -> set[str]:
    return {child.value for child in ast.walk(node) if isinstance(child, ast.Constant) and isinstance(child.value, str)}


def test_admin_gated_names_are_registered_and_hidden():
    from app.api.mcp.foundation_tools import ADMIN_GATED_TOOL_NAMES as actual
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

    assert set(actual) == ADMIN_GATED_TOOL_NAMES
    assert set(actual) <= set(FOUNDATION_TOOL_NAMES)


def test_every_admin_route_foundation_tool_is_classified():
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

    tree = ast.parse(FOUNDATION_TOOLS_PATH.read_text())
    tools = _tool_functions(tree)
    admin_route_tools = {
        name
        for name, node in tools.items()
        if any(
            "/api/admin/" in value for statement in _body_without_docstring(node) for value in _string_values(statement)
        )
    }

    assert admin_route_tools <= set(ADMIN_TOOL_NAMES) | set(_ADMIN_ROUTE_BUT_VISIBLE)
    assert set(_ADMIN_ROUTE_BUT_VISIBLE) <= admin_route_tools


def test_admin_only_tool_summaries_are_classified():
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

    tree = ast.parse(FOUNDATION_TOOLS_PATH.read_text())
    tools = _tool_functions(tree)
    admin_only_tools = {
        name
        for name, node in tools.items()
        if ast.get_docstring(node)
        and (
            "(admin only)" in ast.get_docstring(node).splitlines()[0].lower()
            or "— admin only" in ast.get_docstring(node).splitlines()[0].lower()
        )
    }

    assert admin_only_tools <= set(ADMIN_TOOL_NAMES)


def _foundation_listing(caller_id: str | None, paused: bool = False) -> set[str]:
    from unittest.mock import patch

    from mcp.server.mcpserver import MCPServer

    from app.api.mcp.tools_generator import install_grant_filtered_list_tools

    mcp = MCPServer("Test", instructions="t")
    names = ADMIN_GATED_TOOL_NAMES | {
        "admin_config_surface",
        "data_app_deploy",
        "artifact_unshare",
        "apply_semantic_model",
        "whoami",
        "effective_access",
        "issue_reply",
    }
    for name in sorted(names):

        def stand_in() -> dict:
            return {}

        stand_in.__name__ = name
        mcp.tool(description=name)(stand_in)
    with patch("app.api.mcp.foundation_tools.feature_hidden_tool_names", return_value=set()):
        if paused:
            with patch("app.auth.elevation.elevation_paused", return_value=True):
                filtered = install_grant_filtered_list_tools(mcp, caller_id_fn=lambda: caller_id, passthrough_names=[])
                return {tool.name for tool in asyncio.run(filtered())}
        filtered = install_grant_filtered_list_tools(mcp, caller_id_fn=lambda: caller_id, passthrough_names=[])
        return {tool.name for tool in asyncio.run(filtered())}


def _transport_listing(mcp, caller_id: str) -> set[str]:
    from unittest.mock import patch

    from mcp.types import ListToolsResult

    from app.api.mcp.tools_generator import install_grant_filtered_list_tools

    install_grant_filtered_list_tools(mcp, caller_id_fn=lambda: caller_id, passthrough_names=[])
    filter_middleware = mcp.__dict__["_agnes_tools_list_filter"]

    async def call_next(_context):
        return ListToolsResult(tools=await mcp.list_tools())

    with patch("app.api.mcp.foundation_tools.feature_hidden_tool_names", return_value=set()):
        result = asyncio.run(filter_middleware(SimpleNamespace(method="tools/list"), call_next))
    return {tool.name for tool in result.tools}


@pytest.mark.parametrize("transport", ["sse", "streamable"])
def test_sse_and_streamable_hide_admin_gated_tools_for_non_admins(seeded_app, transport):
    if transport == "sse":
        from app.api import mcp_http

        mcp = mcp_http.mcp
    else:
        mcp = seeded_app["client"].app.state.mcp_streamable_instance

    names = _transport_listing(mcp, "analyst1")

    assert not (ADMIN_GATED_TOOL_NAMES & names)
    assert {
        "data_app_deploy",
        "artifact_unshare",
        "apply_semantic_model",
        "whoami",
        "effective_access",
        "issue_reply",
    } <= names
    assert ADMIN_GATED_TOOL_NAMES <= _transport_listing(mcp, "admin1")


def test_non_admin_listing_hides_admin_gated_tools_and_keeps_owner_or_branching_tools(seeded_app):
    names = _foundation_listing("analyst1")

    assert not (ADMIN_GATED_TOOL_NAMES & names)
    assert {
        "data_app_deploy",
        "artifact_unshare",
        "apply_semantic_model",
        "whoami",
        "effective_access",
        "issue_reply",
    } <= names


def test_admin_listing_shows_admin_gated_tools(seeded_app):
    names = _foundation_listing("admin1")

    assert ADMIN_GATED_TOOL_NAMES <= names
    assert "admin_config_surface" in names


def test_paused_admin_and_unresolved_agent_caller_do_not_see_admin_gated_tools(seeded_app):
    assert not (ADMIN_GATED_TOOL_NAMES & _foundation_listing("admin1", paused=True))
    assert not (ADMIN_GATED_TOOL_NAMES & _foundation_listing(None))


def test_admin_gated_tools_cannot_be_offered_as_agent_approvals():
    from unittest.mock import patch

    from app.api.agent_tool_approvals import _approvable_foundation_names

    with (
        patch("app.api.agent_tool_approvals.ta.approvable_agnes_tool_names", return_value=ADMIN_GATED_TOOL_NAMES),
        patch("app.api.mcp.foundation_tools.feature_hidden_tool_names", return_value=set()),
    ):
        assert _approvable_foundation_names(engine=True) == []
