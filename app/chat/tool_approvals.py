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
- ``agnes:<tool_name>`` — an Agnes MCP tool that can raise a card on the
  runtime (a tool the runtime never asks about is not approvable). One key
  covers the tool under every server that serves it.

An approval only skips the *card*. It never bypasses ``check_mutating``,
``tool_grants``, the agent's connection scope or the file-hook ``deny`` —
the forward seam still enforces every one of those.

Sandbox-facing names:

- native runner: the stdio ``agnes`` MCP server, so ``mcp__agnes__<tool>``
  for a stdio tool and ``mcp__agnes__<source_name>.<exposed_name>`` for a
  passthrough tool (``cli/mcp/_dynamic_passthrough.py``); and, while
  ``chat.foundation_mcp_enabled`` is on, the HTTP ``agnes-foundation`` server,
  so ``mcp__agnes-foundation__<tool>`` for a foundation tool or a passthrough
  tool by its bare ``exposed_name``. A name that is a foundation tool (even a
  read-only or unapproved one) is that tool and never a passthrough. Only these
  two servers are ever considered — a plugin's own MCP server exposing a
  same-named tool must not inherit an approval meant for the Agnes one.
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
FOUNDATION_MCP_SERVER = "agnes-foundation"

#: The server name the kai engine's sandbox registers the host (Agnes) MCP
#: under (``packages/kai-agent-sandbox/src/tools.ts::HOST_MCP_SERVER_NAME``).
KAI_HOST_MCP_SERVER = "host"

GRANT_KINDS = ("tool", "source", "agnes")

AUTO_ALLOWED_TOOL_NAMES = frozenset({"agent_schedule_propose"})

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


def _write_tool_names(server: Any) -> frozenset[str]:
    """Tools registered on a FastMCP ``server`` that do not declare
    ``readOnlyHint=True`` — the ones a gate keyed on that hint asks about."""
    tools = server._tool_manager.list_tools()
    return frozenset(t.name for t in tools if not (t.annotations and t.annotations.read_only_hint))


@functools.lru_cache(maxsize=2)
def approvable_agnes_tool_names(engine: bool = False) -> frozenset[str]:
    """Agnes MCP tools that can raise an approval card on this runtime.

    The two runtimes expose different Agnes surfaces, so the set is per
    runtime — offering a tool that can never ask would store an approval that
    means nothing:

    - native runner: the sandbox's ``agnes`` server is the stdio
      ``cli/mcp/server.py`` (a deliberately closed tool set), and the gate
      asks for every tool outside ``_READ_ONLY_AGNES_MCP_TOOLS`` (pinned equal
      to that server's ``readOnlyHint`` annotations by
      ``tests/test_chat_approval_gate.py``);
    - kai engine: ``/api/kai/mcp`` serves the HTTP foundation surface, and the
      engine asks only for a tool whose ``readOnlyHint`` is not true.

    Any failure to enumerate a surface is the empty set — nothing is
    approvable, so every card falls through to the unattended deny. The native
    ``agnes-foundation`` server has its own set,
    :func:`approvable_native_foundation_tool_names`.
    """
    try:
        if engine:
            from app.api import mcp_http
            from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES

            return _write_tool_names(mcp_http.mcp) & frozenset(FOUNDATION_TOOL_NAMES)
        from app.chat.runner import _READ_ONLY_AGNES_MCP_TOOLS
        from cli.mcp import server as stdio_server

        names = frozenset(t.name for t in stdio_server.mcp._tool_manager.list_tools())
        return names - _READ_ONLY_AGNES_MCP_TOOLS
    except Exception:
        logger.warning("tool approval: could not enumerate the Agnes MCP surface (engine=%s)", engine, exc_info=True)
        return frozenset()


@functools.lru_cache(maxsize=1)
def approvable_native_foundation_tool_names() -> frozenset[str]:
    """Foundation tools the native runner's gate asks about when they are
    called through the ``agnes-foundation`` server: every foundation tool
    outside ``_READ_ONLY_FOUNDATION_MCP_TOOLS`` and outside the posting tools
    the gate lets through. Whether the server is registered at all
    (``foundation_mcp_enabled``) is deliberately not part of this cached set.
    """
    try:
        from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
        from app.chat.runner import _POSTING_TOOLS, _READ_ONLY_FOUNDATION_MCP_TOOLS

        prefix = f"mcp__{FOUNDATION_MCP_SERVER}__"
        posting = frozenset(n[len(prefix) :] for n in _POSTING_TOOLS if n.startswith(prefix))
        return frozenset(FOUNDATION_TOOL_NAMES) - _READ_ONLY_FOUNDATION_MCP_TOOLS - posting
    except Exception:
        logger.warning("tool approval: could not enumerate the native foundation surface", exc_info=True)
        return frozenset()


def native_foundation_approvals_available() -> bool:
    from app.chat.config import foundation_mcp_enabled

    return foundation_mcp_enabled()


def _is_foundation_namespace_name(name: str) -> bool:
    from app.api.mcp.foundation_tools import is_reserved_tool_name

    return is_reserved_tool_name(name)


def _passthrough_index() -> list[dict[str, Any]]:
    """Every enabled passthrough tool of an enabled source, with its source
    name. Deliberately NOT narrowed to one agent's reach: ambiguity has to be
    judged over the whole exposed surface (what the engine's MCP server
    lists), and reach is enforced at the forward seam anyway."""
    from src.repositories import mcp_sources_repo, tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH
    from src.wallet.access_classify import SourceClassificationUnavailable, without_purchased

    try:
        sources = {s["id"]: s for s in without_purchased(mcp_sources_repo().list_all(enabled_only=True))}
    except SourceClassificationUnavailable:
        logger.warning("tool approval: source classification unavailable; no passthrough tool is approvable")
        return []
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
    otherwise only the native ``mcp__agnes__…`` and ``mcp__agnes-foundation__…``
    shapes count. The server
    segment is always checked, so a same-named tool on another MCP server
    never inherits an approval.
    """
    if not agent_id or not isinstance(tool_name, str):
        return []
    parts = tool_name.split("__", 2)
    if len(parts) != 3 or parts[0] != "mcp" or not parts[1] or not parts[2]:
        return []
    server, rest = parts[1], parts[2]
    passthrough: dict[str, dict[str, Any]] = {}
    foundation: str | None = None
    if engine:
        if server != KAI_HOST_MCP_SERVER:
            return []
        if _is_foundation_namespace_name(rest):
            if rest in approvable_agnes_tool_names(True):
                foundation = rest
        else:
            for tool in _passthrough_index():
                if tool["exposed_name"] == rest:
                    passthrough[tool["tool_id"]] = tool
    elif server == AGNES_MCP_SERVER:
        if "." in rest:
            for tool in _passthrough_index():
                if rest == f"{tool['source_name']}.{tool['exposed_name']}":
                    passthrough[tool["tool_id"]] = tool
        elif rest in approvable_agnes_tool_names(False):
            foundation = rest
    elif server == FOUNDATION_MCP_SERVER:
        if not native_foundation_approvals_available():
            return []
        if _is_foundation_namespace_name(rest):
            if rest in approvable_native_foundation_tool_names():
                foundation = rest
        else:
            for tool in _passthrough_index():
                if tool["exposed_name"] == rest:
                    passthrough[tool["tool_id"]] = tool
    else:
        return []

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
