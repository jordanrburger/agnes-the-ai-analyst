import ast
import asyncio
import functools
import re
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
    "certification_request_list",
    "semantic_feedback_resolve",
    "semantic_model_detach",
    "semantic_dataset_links_list",
    "semantic_dataset_links_unmapped",
    "semantic_dataset_link_set",
    "semantic_dataset_link_clear",
    "semantic_model_reattach",
    "semantic_model_link_package",
    "semantic_model_unlink_package",
    "semantic_source_list",
    "semantic_source_add",
    "semantic_source_remove",
    "semantic_source_sync",
    "semantic_source_update",
    "semantic_source_preview",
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


def _path_template(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(value.value if isinstance(value, ast.Constant) else "{value}" for value in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _path_template(node.left)
        right = _path_template(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _tool_api_calls(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    functions: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    visited: set[str] | None = None,
) -> set[tuple[str, str]]:
    methods = {"get", "post", "put", "patch", "delete", "stream"}
    calls: set[tuple[str, str]] = set()
    visited = visited or set()
    visited.add(node.name)
    for call in (child for child in ast.walk(node) if isinstance(child, ast.Call)):
        name = (
            call.func.attr
            if isinstance(call.func, ast.Attribute)
            else call.func.id
            if isinstance(call.func, ast.Name)
            else ""
        )
        helper = functions.get(name)
        if helper is not None and name not in visited:
            calls.update(_tool_api_calls(helper, functions, visited))
        method = name.upper() if name in methods else None
        path_nodes = [*call.args, *(keyword.value for keyword in call.keywords)]
        if name in {"request", "_artifact_call", "_wallet_call"} and call.args:
            method_value = _path_template(call.args[0])
            if method_value and method_value.lower() in methods:
                method = method_value.upper()
                path_nodes = [*call.args[1:], *(keyword.value for keyword in call.keywords)]
        elif name == "_finance_get":
            method = "GET"
        for value in path_nodes:
            path = _path_template(value)
            if path and "/api/" in path:
                calls.add((method or "?", path[path.index("/api/") :].split("?", 1)[0]))
    return calls


def _route_dependencies(dependant) -> set[object]:
    found = set()
    for dependency in dependant.dependencies:
        found.add(dependency.call)
        found.update(_route_dependencies(dependency))
    return found


@functools.cache
def _route_pattern(route_path: str) -> re.Pattern[str]:
    parts = re.split(r"(\{[^}]+\})", route_path)
    return re.compile(
        "^"
        + "".join(
            ".*" if part.endswith(":path}") else "[^/]+" if part.startswith("{") else re.escape(part) for part in parts
        )
        + "$"
    )


def _route_matches(path: str, route_path: str) -> bool:
    sample = re.sub(r"\{[^}]*\}", "sample", path)
    return _route_pattern(route_path).match(sample) is not None


def _matched_tool_routes(app, tools):
    from fastapi.routing import APIRoute

    from app.auth.access import require_admin, require_admin_all_surface
    from app.auth.super_admin import SUPER_ADMIN_GATES

    routes = [route for route in app.routes if isinstance(route, APIRoute)]
    gates = {require_admin, require_admin_all_surface, *SUPER_ADMIN_GATES}
    tree = ast.parse(FOUNDATION_TOOLS_PATH.read_text())
    functions = {
        node.name: node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    matched = {}
    for name, node in tools.items():
        tool_routes = {}
        for method, path in _tool_api_calls(node, functions):
            candidates = [
                route
                for route in routes
                if _route_matches(path, route.path) and (method == "?" or method in route.methods)
            ]
            candidates.sort(key=lambda route: route.path.count("{") + ("path}" in route.path))
            for route in candidates[:1]:
                tool_routes[id(route)] = route
        matched[name] = [(route, bool(_route_dependencies(route.dependant) & gates)) for route in tool_routes.values()]
    return matched


def test_every_admin_route_foundation_tool_is_classified(shared_app):
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

    tree = ast.parse(FOUNDATION_TOOLS_PATH.read_text())
    tools = _tool_functions(tree)
    matched = _matched_tool_routes(shared_app, tools)
    admin_tool_names = set(ADMIN_TOOL_NAMES)
    admin_route_tools = {name for name, routes in matched.items() if routes and all(is_admin for _, is_admin in routes)}
    assert admin_route_tools <= admin_tool_names | set(_ADMIN_ROUTE_BUT_VISIBLE)
    assert set(_ADMIN_ROUTE_BUT_VISIBLE) <= admin_route_tools
    assert all(reason.strip() for reason in _ADMIN_ROUTE_BUT_VISIBLE.values())
    for name in ADMIN_GATED_TOOL_NAMES - {name for name in ADMIN_GATED_TOOL_NAMES if name.startswith("admin_")}:
        assert matched[name], f"{name} has no matched API route"
        assert all(is_admin for _, is_admin in matched[name]), (
            f"{name} reaches a route without an admin gate: {[(route.path, is_admin) for route, is_admin in matched[name]]}"
        )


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

    from app.api.mcp.tools_generator import install_passthrough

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
                filtered = install_passthrough(mcp, caller_id_fn=lambda: caller_id)
                return {tool.name for tool in asyncio.run(filtered())}
        filtered = install_passthrough(mcp, caller_id_fn=lambda: caller_id)
        return {tool.name for tool in asyncio.run(filtered())}


def _transport_listing(mcp, caller_id: str) -> set[str]:
    from unittest.mock import patch

    from mcp.types import ListToolsResult

    from app.api.mcp.tools_generator import install_passthrough

    original_middleware = list(mcp.middleware)
    attr_name = "_agnes_tools_list_filter"
    had_filter_attr = attr_name in mcp.__dict__
    original_filter = mcp.__dict__.get(attr_name)
    try:
        install_passthrough(mcp, caller_id_fn=lambda: caller_id)
        filter_middleware = mcp.__dict__[attr_name]

        async def call_next(_context):
            return ListToolsResult(tools=await mcp.list_tools())

        with patch("app.api.mcp.foundation_tools.feature_hidden_tool_names", return_value=set()):
            result = asyncio.run(filter_middleware(SimpleNamespace(method="tools/list"), call_next))
        return {tool.name for tool in result.tools}
    finally:
        mcp.middleware[:] = original_middleware
        if had_filter_attr:
            mcp.__dict__[attr_name] = original_filter
        else:
            mcp.__dict__.pop(attr_name, None)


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


def _grant_audit_log_access(user_id: str) -> None:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, user_group_members_repo, user_groups_repo

    group = user_groups_repo().create(name=f"Auditors {user_id}", description="test", created_by="test")
    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")
    right = ResourceType.AUDIT_LOG_ACCESS.value
    resource_grants_repo().create(group_id=group["id"], resource_type=right, resource_id=right, assigned_by="test")


def test_activity_follows_the_admin_listing_while_super_admin_mode_is_off(seeded_app):
    assert "activity" in _foundation_listing("admin1")
    assert "activity" not in _foundation_listing("analyst1")


def test_activity_is_listed_to_holders_of_audit_log_access_and_to_nobody_else(seeded_app, super_admin_on):
    other_admin_tools = ADMIN_GATED_TOOL_NAMES - {"activity"}
    super_admin_on(["root@test.com"])

    admin = _foundation_listing("admin1")
    assert "activity" not in admin
    assert other_admin_tools <= admin
    assert "activity" not in _foundation_listing("analyst1")
    assert "activity" not in _foundation_listing(None)

    _grant_audit_log_access("analyst1")
    holder = _foundation_listing("analyst1")
    assert "activity" in holder
    assert not (other_admin_tools & holder)

    _grant_audit_log_access("admin1")
    assert ADMIN_GATED_TOOL_NAMES <= _foundation_listing("admin1")
