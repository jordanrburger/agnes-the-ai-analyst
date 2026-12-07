from __future__ import annotations

import functools
import logging
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

ALWAYS_LOAD_META_KEY = "anthropic/alwaysLoad"

ALWAYS_LOADED_TOOLS = frozenset(
    {
        "whoami",
        "catalog",
        "schema",
        "describe",
        "query",
        "get_semantic_context",
        "metric_get",
        "knowledge_search",
        "tool_docs",
        "remember",
        "message_agent",
    }
)


_DESIGNER_TOOLS = frozenset(
    {
        "workflow_show",
        "workflow_dsl",
        "workflow_edit_preview",
        "workflow_validate",
        "workflow_update",
        "workflow_readiness",
        "workflow_run_show",
        "workflow_runs",
        "collections_list",
        "collection_get",
        "artifact_settings",
        "tool_docs",
    }
)


@dataclass(frozen=True)
class ToolGroup:
    id: str
    sentence: str
    prefixes: tuple[str, ...] = ()
    names: frozenset[str] = frozenset()
    admin: bool = False


TOOL_GROUPS: tuple[ToolGroup, ...] = (
    ToolGroup(
        id="admin",
        sentence=(
            "For administering this instance (background jobs, the people directory, telemetry, artifacts, "
            "knowledge digests, Brain Score runs) there are dedicated admin tools: find them with tool search."
        ),
        prefixes=("admin_", "brain_score_"),
        admin=True,
    ),
    ToolGroup(
        id="computers",
        sentence=(
            "For an agent's own computer (start it, hibernate it, sign in to a site) there are dedicated tools: "
            "find them with tool search."
        ),
        prefixes=("agent_computer",),
        names=frozenset({"computer_fill_login"}),
    ),
    ToolGroup(
        id="web",
        sentence=(
            "For scraping the web with Apify actors and for paid web fetches there are dedicated tools: "
            "find them with tool search."
        ),
        prefixes=("apify_",),
        names=frozenset({"wallet_paid_fetch"}),
    ),
    ToolGroup(
        id="semantic_layer",
        sentence=(
            "For work with the semantic layer (models, metrics, glossary, sources, coverage, certified queries) "
            "there are dedicated tools: find them with tool search."
        ),
        prefixes=("semantic_", "metric", "glossary_", "certified_quer", "certification_request_"),
        names=frozenset(
            {
                "apply_semantic_model",
                "get_semantic_schema",
                "validate_semantic_query",
                "flag_semantic_issue",
                "mute_semantic_check",
                "unmute_semantic_check",
            }
        ),
    ),
    ToolGroup(
        id="knowledge",
        sentence=(
            "For knowledge (collections, the knowledge graph and facts, personal knowledge repositories, company "
            "decisions, Brain pages, earlier conversations) there are dedicated tools: find them with tool search."
        ),
        prefixes=(
            "collection",
            "collaborative_session",
            "fact_",
            "graph_",
            "knowledge_repository_",
            "shared_knowledge_",
            "decision",
            "help_record",
            "my_share",
        ),
        names=frozenset(
            {
                "brain_overview",
                "brain_page",
                "record_help",
                "past_conversations_search",
                "shared_with_me",
                "cant_answer_reports_list",
            }
        ),
    ),
    ToolGroup(
        id="agents",
        sentence=(
            "For managing agents (create, update, templates, runs, schedules, files, settings) there are "
            "dedicated tools: find them with tool search."
        ),
        prefixes=("agent_", "personal_agent_"),
        names=frozenset({"approval_level_get", "flags_list", "flag_get"}),
    ),
    ToolGroup(
        id="artifacts",
        sentence=(
            "For artifacts (pages, sheets, sharing, comments, spaces), the Store, the marketplace, the Library, "
            "the stack and skills there are dedicated tools: find them with tool search."
        ),
        prefixes=(
            "artifact",
            "store_",
            "marketplace_",
            "library_",
            "stack_",
            "design_system_",
            "content_system_",
        ),
        names=frozenset(
            {
                "skills",
                "skill_read",
                "chat_skills",
                "contribute_skill",
                "list_contributed_skills",
                "delete_contributed_skill",
            }
        ),
    ),
    ToolGroup(
        id="data_apps",
        sentence="For hosted data apps there are dedicated tools: find them with tool search.",
        prefixes=("data_app", "agnes_data_app"),
    ),
    ToolGroup(
        id="workflows",
        sentence="For workflows (design, run, approve, hand over) there are dedicated tools: find them with tool search.",
        prefixes=("workflow_",),
    ),
    ToolGroup(
        id="issues",
        sentence=("For issues, data requests and notifications there are dedicated tools: find them with tool search."),
        prefixes=("issue_", "assigned_issue", "notification", "data_request_"),
        names=frozenset(
            {"get_issue", "list_my_issues", "shared_issues_list", "resolve_assigned_issue", "report_issue"}
        ),
    ),
    ToolGroup(
        id="wallet",
        sentence=(
            "For the agent wallet (purchases, mandates, funding), connections, secrets and access offers there are dedicated "
            "tools: find them with tool search."
        ),
        prefixes=("wallet_", "connection"),
        names=frozenset({"my_secret_test", "source_credentials_status", "package_access_offer"}),
    ),
    ToolGroup(
        id="documentation",
        sentence=(
            "For the {brand} product documentation and its REST API reference there are dedicated tools: "
            "find them with tool search."
        ),
        prefixes=("documentation_",),
    ),
    ToolGroup(
        id="away",
        sentence=(
            "For who is away and when, today or in a period such as next week (the Absences People imports), there is "
            "a dedicated tool: find it with tool search."
        ),
        names=frozenset({"directory_search"}),
    ),
    ToolGroup(
        id="people",
        sentence=(
            "For people and colleagues (the directory, who handles what, capabilities, your Sharing Rules) there are dedicated "
            "tools: find them with tool search."
        ),
        prefixes=("directory_", "capabilit"),
        names=frozenset({"find_capability", "colleagues_find", "my_sharing_rules_get", "my_sharing_rules_set"}),
    ),
    ToolGroup(
        id="monitoring",
        sentence="For monitoring (indicators, sets, findings, briefs) there are dedicated tools: find them with tool search.",
        prefixes=("monitoring_",),
    ),
    ToolGroup(
        id="account_and_platform",
        sentence=(
            "For your own access diagnosis, server status, session telemetry and ratings, and chat helpers there "
            "are dedicated tools: find them with tool search."
        ),
        names=frozenset(
            {
                "effective_access",
                "server_info",
                "telemetry_status",
                "session_ratings",
                "session_rating_report",
                "activity",
                "chat_suggestions",
                "chat_upload_file",
                "chat_continue_without_plugins",
            }
        ),
    ),
)


def tool_group_of(name: str) -> str | None:
    if name in always_loaded_base_names():
        return None
    for group in TOOL_GROUPS:
        if name in group.names:
            return group.id
    for group in TOOL_GROUPS:
        if name.startswith(group.prefixes):
            return group.id
    return None


@functools.cache
def always_loaded_base_names() -> frozenset[str]:
    from app.chat.runner import _POSTING_TOOLS

    return frozenset(name.rsplit("__", 1)[-1] for name in _POSTING_TOOLS) | ALWAYS_LOADED_TOOLS


def tool_lookup_rails(*, admin_visible: bool = False) -> str:
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES, feature_hidden_tool_names
    from app.instance_config import with_brand

    try:
        hidden = set(feature_hidden_tool_names())
    except Exception:
        logger.exception("tool lookup rails: feature-hidden tools could not be resolved")
        hidden = set()
    if not admin_visible:
        hidden |= set(ADMIN_TOOL_NAMES)
    seen: set[str] = set()
    for name in registered_foundation_tool_names():
        group = tool_group_of(name)
        if group is not None and name not in hidden:
            seen.add(group)
    sentences = [with_brand(group.sentence) for group in TOOL_GROUPS if group.id in seen and group.sentence]
    if not sentences:
        return ""
    return "\n\n## Tools you can look up\n\n" + "\n".join(f"- {sentence}" for sentence in sentences) + "\n"


def registered_foundation_tool_names() -> frozenset[str]:
    from app.api import mcp_http

    return frozenset(tool.name for tool in mcp_http.mcp._tool_manager.list_tools())


def always_loaded_tool_names(chat_session_id: str | None = None) -> frozenset[str]:
    from app.instance_config import get_value

    designer = _DESIGNER_TOOLS if _is_designer(chat_session_id) else frozenset()
    configured = get_value("chat", "tool_search_always_load", default=None)
    extra = {str(name).strip() for name in configured if str(name).strip()} if isinstance(configured, list) else set()
    return always_loaded_base_names() | extra | designer


def _is_designer(chat_session_id: str | None) -> bool:
    if not chat_session_id:
        return False
    from app.chat.workflow_designer import is_designer_session
    from src.repositories import chat_session_repo

    return is_designer_session(chat_session_repo().get_session(chat_session_id))


SURFACE_HEADER = "x-agnes-mcp-surface"
CORE_SURFACE = "core"
DEFERRED_SURFACE = "deferred"

CORE_MCP_SERVER = "agnes-core"
FOUNDATION_MCP_SERVER = "agnes-foundation"


def _tool_name(tool: Any) -> Any:
    return tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)


def narrow_to_surface(result: Any, names: frozenset[str], surface: str | None) -> Any:
    if surface not in (CORE_SURFACE, DEFERRED_SURFACE):
        return result
    keep_core = surface == CORE_SURFACE

    def kept(tool: Any) -> bool:
        return (_tool_name(tool) in names) == keep_core

    if isinstance(result, dict):
        tools = result.get("tools")
        if not isinstance(tools, list):
            return result
        return {**result, "tools": [tool for tool in tools if kept(tool)]}
    tools = getattr(result, "tools", None)
    if not isinstance(tools, list) or not hasattr(result, "model_copy"):
        return result
    return result.model_copy(update={"tools": [tool for tool in tools if kept(tool)]})


def _marked(tool: Any, names: frozenset[str]) -> Any:
    if isinstance(tool, dict):
        if tool.get("name") not in names:
            return tool
        return {**tool, "_meta": {**(tool.get("_meta") or {}), ALWAYS_LOAD_META_KEY: True}}
    if getattr(tool, "name", None) not in names or not hasattr(tool, "model_copy"):
        return tool
    return tool.model_copy(update={"meta": {**(getattr(tool, "meta", None) or {}), ALWAYS_LOAD_META_KEY: True}})


def mark_always_loaded(result: Any, names: frozenset[str]) -> Any:
    if isinstance(result, dict):
        tools = result.get("tools")
        if not isinstance(tools, list):
            return result
        return {**result, "tools": [_marked(tool, names) for tool in tools]}
    tools = getattr(result, "tools", None)
    if not isinstance(tools, list) or not hasattr(result, "model_copy"):
        return result
    return result.model_copy(update={"tools": [_marked(tool, names) for tool in tools]})
