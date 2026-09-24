"""Unattended tool approvals — which approval card an agent's owner has
pre-answered for runs nobody is watching.

§B of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
An unattended run (``Surface.API`` with no card-capable sink) answers every
approval card ``unattended`` → deny. An owner may approve specific tools in
advance; this module maps the sandbox-facing tool name on an
``approval_request`` frame back to the grant keys that could cover it, and
answers whether one of them is approved.

Grant-key grammar (validated on write by ``app/api/agent_tool_approvals.py``):

- ``tool:<tool_registry.tool_id>`` — one passthrough tool;
- ``source:<mcp_sources.id>`` — every passthrough tool of that source;
- ``agnes:<foundation_tool_name>`` — an Agnes foundation MCP tool that is not
  already read-only (a read-only one never raises a card).

An approval only skips the *card*. It never bypasses ``check_mutating``,
``tool_grants``, the agent's connection scope or the file-hook ``deny`` —
the forward seam still enforces every one of those.

Sandbox-facing names:

- native runner: the stdio ``agnes`` MCP server, so ``mcp__agnes__<tool>``
  for a foundation tool and ``mcp__agnes__<source_name>.<exposed_name>`` for a
  passthrough tool (``cli/mcp/_dynamic_passthrough.py``). Only the ``agnes``
  server is ever considered — a plugin's own MCP server exposing a same-named
  tool must not inherit an approval meant for the Agnes one.
- kai engine: ``/api/kai/mcp`` exposes the raw ``exposed_name`` (and the
  foundation tools by name) under the one server the engine's sandbox
  registers for the host (``HOST_MCP_SERVER_NAME = "host"`` in
  ``kai-agent-sandbox``), so ``mcp__host__<name>``. Any other server prefix —
  the engine's own ``keboola``/``cmcp`` servers, a plugin's server — never
  inherits an approval, even for a same-named tool. A name that could mean
  two tools (two sources exposing the same name, or a passthrough name equal
  to a foundation tool) matches NEITHER.

Failure posture: every lookup failure — the frozen DuckDB backend
(``RequiresPostgresBackend``), a database error, anything — is "no approval",
which falls through to the existing unattended deny. This runs inside a live
turn's pump and must never crash it.
"""

from __future__ import annotations

import functools
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)

#: The server name the native runner registers the Agnes stdio MCP under
#: (``app/chat/runner.py::_AGNES_MCP_SERVER_NAME``). Restated rather than
#: imported so this module stays importable without the runner's globals.
AGNES_MCP_SERVER = "agnes"

#: The server name the kai engine's sandbox registers the host (Agnes) MCP
#: under (``packages/kai-agent-sandbox/src/tools.ts::HOST_MCP_SERVER_NAME``).
KAI_HOST_MCP_SERVER = "host"

GRANT_KINDS = ("tool", "source", "agnes")

#: One grant key: ``<kind>:<ref>`` with a printable, whitespace-free ref.
_KEY_RE = re.compile(r"\A(tool|source|agnes):([A-Za-z0-9_.:@/-]{1,200})\Z")

#: Hard cap on how many approvals one agent may hold — the list is rendered
#: as toggles, and a set larger than any real tool surface is a bug.
MAX_APPROVALS_PER_AGENT = 500


def parse_grant_key(key: Any) -> tuple[str, str] | None:
    """``(kind, ref)`` for a syntactically valid grant key, else ``None``."""
    if not isinstance(key, str):
        return None
    m = _KEY_RE.match(key)
    if m is None:
        return None
    return m.group(1), m.group(2)


@functools.lru_cache(maxsize=1)
def approvable_agnes_tool_names() -> frozenset[str]:
    """Foundation MCP tools that raise an approval card — every foundation
    tool the runner's gate does not already treat as read-only."""
    from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
    from app.chat.runner import _READ_ONLY_AGNES_MCP_TOOLS

    return frozenset(FOUNDATION_TOOL_NAMES) - _READ_ONLY_AGNES_MCP_TOOLS


def _passthrough_index() -> list[dict[str, Any]]:
    """Every enabled passthrough tool of an enabled source, with its source
    name. Deliberately NOT narrowed to one agent's reach: ambiguity has to be
    judged over the whole exposed surface (what the engine's MCP server
    lists), and reach is enforced at the forward seam anyway."""
    from src.repositories import mcp_sources_repo, tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    sources = {s["id"]: s for s in mcp_sources_repo().list_all(enabled_only=True)}
    out: list[dict[str, Any]] = []
    for tool in tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=True):
        source = sources.get(tool.get("source_id"))
        if source is None:
            continue
        out.append(
            {
                "tool_id": tool["tool_id"],
                "source_id": tool["source_id"],
                "source_name": source.get("name") or "",
                "exposed_name": tool.get("exposed_name") or "",
                "mutating": bool(tool.get("mutating")),
            }
        )
    return out


def _approved_keys(agent_id: str) -> set[str]:
    from src.repositories import agent_tool_approvals_repo

    return set(agent_tool_approvals_repo().list_keys(agent_id))


def tool_approval_keys_for_frame(tool_name: Any, agent_id: str | None, *, engine: bool = False) -> list[str]:
    """Candidate grant keys for one ``approval_request`` frame's ``tool``,
    most specific first — ``[]`` when the name maps to nothing or to more
    than one thing.

    ``engine`` selects the kai engine's naming (``mcp__host__<name>``);
    otherwise only the native ``mcp__agnes__…`` shapes count. The server
    segment is always checked, so a same-named tool on another MCP server
    never inherits an approval.
    """
    if not agent_id or not isinstance(tool_name, str):
        return []
    parts = tool_name.split("__", 2)
    if len(parts) != 3 or parts[0] != "mcp" or not parts[1] or not parts[2]:
        return []
    server, rest = parts[1], parts[2]
    approvable = approvable_agnes_tool_names()

    passthrough: dict[str, dict[str, Any]] = {}
    foundation: str | None = None
    if engine:
        if server != KAI_HOST_MCP_SERVER:
            return []
        for tool in _passthrough_index():
            if tool["exposed_name"] == rest:
                passthrough[tool["tool_id"]] = tool
        if rest in approvable:
            foundation = rest
    else:
        if server != AGNES_MCP_SERVER:
            return []
        if "." in rest:
            for tool in _passthrough_index():
                if rest == f"{tool['source_name']}.{tool['exposed_name']}":
                    passthrough[tool["tool_id"]] = tool
        elif rest in approvable:
            foundation = rest

    matches = len(passthrough) + (1 if foundation else 0)
    if matches != 1:
        if matches > 1:
            logger.info("tool approval: %r is ambiguous (%d candidates) — not auto-approvable", tool_name, matches)
        return []
    if foundation:
        return [f"agnes:{foundation}"]
    (tool,) = passthrough.values()
    return [f"tool:{tool['tool_id']}", f"source:{tool['source_id']}"]


def approved_grant_key_for_frame(tool_name: Any, agent_id: str | None, *, engine: bool = False) -> str | None:
    """The approved grant key covering this call, or ``None``.

    Never raises: any failure — including the DuckDB app-state backend, where
    ``agent_tool_approvals`` does not exist — is "not approved". Reads the
    agent's approvals first, so an agent with none costs one query and never
    touches the tool registry.
    """
    if not agent_id:
        return None
    try:
        approved = _approved_keys(agent_id)
        if not approved:
            return None
        for key in tool_approval_keys_for_frame(tool_name, agent_id, engine=engine):
            if key in approved:
                return key
    except Exception as exc:
        from src.repositories import RequiresPostgresBackend

        if not isinstance(exc, RequiresPostgresBackend):
            logger.warning(
                "tool approval lookup failed for agent %s — falling back to the unattended deny",
                agent_id,
                exc_info=True,
            )
        return None
    return None
