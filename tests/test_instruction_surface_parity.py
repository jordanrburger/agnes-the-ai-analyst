import pathlib
import re

from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
from scripts.ci.prompt_checks import text_sources
from tests.test_mcp_tool_parity import STDIO_TOOL_NAMES

EXEMPT = {
    "init",
    "update",
    "push",
    "global",
    "auth",
    "onboard",
    "self-upgrade",
    "statusline",
    "mark-private",
    "refresh-marketplace",
    "update-workspace",
    "status",
    "config",
    "login",
    "--version",
    "admin",
    "fetch",
    "discuss",
    "my-agent",
    "diagnose",
    "setup",
    "scripts",
}
COUNTERPART = {
    "catalog": {"catalog", "metrics_list", "metric_get"},
    "certified-query": {"certified_queries_list", "certified_query_get", "certified_query_run"},
    "schema": {"schema"},
    "describe": {"describe"},
    "query": {"query", "query_local"},
    "snapshot": {"snapshot_create", "snapshot_list", "snapshot_drop"},
    "pull": {"pull"},
    "disk-info": {"disk_info"},
    "semantic-model": {
        "get_semantic_context",
        "validate_semantic_query",
        "get_semantic_schema",
        "apply_semantic_model",
    },
    "glossary": {"glossary_search", "glossary_get"},
    "skills": {"skills_show", "skills"},
    "search": {"knowledge_search"},
    "collections": {"collections_search", "collections_list"},
    "docs": {"documentation_search", "documentation_get"},
    "library": {"library_list"},
    "stack": {"stack_browse"},
    "marketplace": {"marketplace_search"},
    "app": {"data_apps_list"},
    "issue": {"report_issue"},
    "report": {"report_cant_answer", "cant_answer_reports_list"},
    "artifact": {"artifact_list", "artifact_get", "artifact_create", "artifact_update"},
    "render": {"artifact_render"},
    "content-system": {"content_system_list", "content_system_get", "content_system_check"},
    "graph": {"graph_search", "graph_neighbors", "graph_claims"},
    "wallet": {"wallet_my_purchases", "wallet_status", "wallet_paid_fetch"},
    "memory": {"remember"},
    "agent": {"agent_list", "agent_runs"},
    "design-system": {"design_system_list", "design_system_get"},
    "personal-agent": {"personal_agent_status", "personal_agent_rules"},
    "ask": {"agent_ask"},
    "chat": {"agent_ask"},
    "workflow": {"workflow_dsl", "workflow_list", "workflow_show", "workflow_validate", "workflow_create"},
}


def _verbs() -> set[str]:
    verbs: set[str] = set()
    for src in text_sources():
        text = pathlib.Path(src).read_text(encoding="utf-8")
        verbs |= set(re.findall(r"`agnes ([a-z-]+)", text))
    return verbs


def test_every_instructed_command_has_an_mcp_counterpart():
    available = set(STDIO_TOOL_NAMES) | set(FOUNDATION_TOOL_NAMES)
    missing = {v for v in _verbs() - EXEMPT if not (COUNTERPART.get(v, set()) & available)}
    assert not missing, f"instructed commands without an MCP tool: {sorted(missing)}"
