"""Every `agnes ...` command the instructions tell an agent to run has an MCP counterpart."""

import pathlib
import re

from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
from tests.test_mcp_tool_parity import STDIO_TOOL_NAMES

SOURCES = [
    "cli/templates/global_rails.md",
    "cli/templates/global_rails_codex.md",
    "config/claude_md_template.txt",
    "cli/skills/agnes-data-querying.md",
    *map(str, pathlib.Path("src/_builtin_marketplace").rglob("SKILL.md")),
]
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
}
COUNTERPART = {
    "catalog": {"catalog", "metrics_list", "metric_get"},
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
    "artifact": {"artifact_list", "artifact_get", "artifact_create", "artifact_update"},
    "graph": {"graph_search", "graph_neighbors", "graph_claims"},
}


def _verbs() -> set[str]:
    verbs: set[str] = set()
    for src in SOURCES:
        text = pathlib.Path(src).read_text(encoding="utf-8")
        verbs |= set(re.findall(r"`agnes ([a-z-]+)", text))
    return verbs


def test_every_instructed_command_has_an_mcp_counterpart():
    available = set(STDIO_TOOL_NAMES) | set(FOUNDATION_TOOL_NAMES)
    missing = {v for v in _verbs() - EXEMPT if not (COUNTERPART.get(v, set()) & available)}
    assert not missing, f"instructed commands without an MCP tool: {sorted(missing)}"


def test_counterpart_names_are_real_tools():
    """A counterpart that names a tool nobody defines would make the map lie."""
    available = set(STDIO_TOOL_NAMES) | set(FOUNDATION_TOOL_NAMES)
    for verb, tools in COUNTERPART.items():
        assert tools & available, f"{verb!r} maps to no tool that exists: {sorted(tools)}"
