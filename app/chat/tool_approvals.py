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

Failure posture: every lookup failure — the frozen DuckDB backend
(``RequiresPostgresBackend``), a database error, anything — is "no approval",
which falls through to the existing unattended deny. This runs inside a live
turn's pump and must never crash it.
"""

from __future__ import annotations

import functools
import logging
import re
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

#: The server name the native runner registers the Agnes stdio MCP under
#: (``app/chat/runner.py::_AGNES_MCP_SERVER_NAME``). Restated rather than
#: imported so this module stays importable without the runner's globals.
AGNES_MCP_SERVER = "agnes"
FOUNDATION_MCP_SERVER = "agnes-foundation"

HOST_MCP_SERVER = "host"

GRANT_KINDS = ("tool", "source", "agnes")

AUTO_ALLOWED_TOOL_NAMES = frozenset({"agent_schedule_propose", "agent_schedule_list"})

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
    - in-process tools runtime: the HTTP foundation surface, where only a tool
      whose ``readOnlyHint`` is not true asks.

    Any failure to enumerate a surface is the empty set — nothing is
    approvable, so every card falls through to the unattended deny.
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
    try:
        from app.api.mcp.foundation_tools import FOUNDATION_TOOL_NAMES
        from app.chat.runner import _POSTING_TOOLS, _READ_ONLY_FOUNDATION_MCP_TOOLS

        prefix = f"mcp__{FOUNDATION_MCP_SERVER}__"
        posting = frozenset(n[len(prefix) :] for n in _POSTING_TOOLS if n.startswith(prefix))
        return frozenset(FOUNDATION_TOOL_NAMES) - _READ_ONLY_FOUNDATION_MCP_TOOLS - posting
    except Exception:
        logger.warning("tool approval: could not enumerate the native foundation surface", exc_info=True)
        return frozenset()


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
    from src.workflows.rights import marked_read_only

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
                "read_only": marked_read_only(tool),
            }
        )
    return out


def agnes_passthrough_names(source_name: str, exposed_name: str) -> tuple[str, ...]:
    if not source_name or not exposed_name:
        return ()
    return (f"{source_name}.{exposed_name}", f"{source_name}_{exposed_name}")


def stdio_tool_name(rest: str) -> bool:
    from app.chat.outside_content import stdio_static_tool_names

    names = stdio_static_tool_names()
    return "." not in rest and (not names or rest in names)


def agnes_passthrough_matches(
    rest: str, index: Callable[[], list[dict[str, Any]]] | None = None
) -> dict[str, dict[str, Any]]:
    if stdio_tool_name(rest):
        return {}
    rows = (index or _passthrough_index)()
    return {t["tool_id"]: t for t in rows if rest in agnes_passthrough_names(t["source_name"], t["exposed_name"])}


def agnes_run_names(tool_id: str, source_name: str, exposed_name: str, index: list[dict[str, Any]]) -> list[str]:
    names = agnes_passthrough_names(source_name, exposed_name)
    if not names:
        return []
    dotted, underscore = names
    if set(agnes_passthrough_matches(underscore, lambda: index)) == {tool_id}:
        return [dotted, underscore]
    return [dotted]


def _read_only_match(tool_name: Any, index: list[dict[str, Any]]) -> str | None:
    if not isinstance(tool_name, str):
        return None
    parts = tool_name.split("__", 2)
    if len(parts) != 3 or parts[0] != "mcp" or not parts[2]:
        return None
    server, rest = parts[1], parts[2]
    if server == AGNES_MCP_SERVER:
        matches = agnes_passthrough_matches(rest, lambda: index)
    elif server == FOUNDATION_MCP_SERVER and not _is_foundation_namespace_name(rest):
        matches = {t["tool_id"]: t for t in index if t["exposed_name"] == rest}
    else:
        return None
    if len(matches) != 1:
        return None
    (tool,) = matches.values()
    if not tool["read_only"]:
        return None
    from app.chat.approval_level import is_critical

    if server == AGNES_MCP_SERVER:
        tool_name = f"mcp__{server}__{tool['source_name']}.{tool['exposed_name']}"
    return None if is_critical(tool_name, None) else tool["tool_id"]


def read_only_tool_for_frame(tool_name: Any) -> str | None:
    return _read_only_match(tool_name, _passthrough_index())


def read_only_frame_resolver() -> Callable[[Any], str | None]:
    index = _passthrough_index()
    return lambda name: _read_only_match(name, index)


def _approved_keys(agent_id: str) -> set[str]:
    from src.repositories import agent_tool_approvals_repo

    return set(agent_tool_approvals_repo().list_keys(agent_id))


def tool_approval_keys_for_frame(tool_name: Any, agent_id: str | None, *, engine: bool = False) -> list[str]:
    """Candidate grant keys for one ``approval_request`` frame's ``tool``,
    most specific first — ``[]`` when the name maps to nothing or to more
    than one thing.

    ``engine`` selects the in-process runtime's naming (``mcp__host__<name>``);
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
    passthrough: dict[str, dict[str, Any]] = {}
    foundation: str | None = None
    if engine:
        if server != HOST_MCP_SERVER:
            return []
        if _is_foundation_namespace_name(rest):
            if rest in approvable_agnes_tool_names(True):
                foundation = rest
        else:
            for tool in _passthrough_index():
                if tool["exposed_name"] == rest:
                    passthrough[tool["tool_id"]] = tool
    elif server == AGNES_MCP_SERVER:
        if rest in approvable_agnes_tool_names(False):
            foundation = rest
        else:
            passthrough = agnes_passthrough_matches(rest)
    elif server == FOUNDATION_MCP_SERVER:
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


def _unattended_session(session_id: str | None) -> Any:
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    if not session_id:
        return None
    session = chat_session_repo().get_session(session_id)
    return session if session is not None and session.surface == Surface.API else None


def _refused_unattended(
    entry: Any, row: dict[str, Any], source: dict[str, Any] | None, approved: set[str], read_only: Any, skips: bool
) -> bool:
    from app.chat import approval_level
    from app.chat.slack_post_approval import is_slack_post

    if source is not None and is_slack_post(source, row):
        return True
    frame = f"mcp__{AGNES_MCP_SERVER}__{entry.source_name}.{entry.exposed_name}"
    if read_only(frame) == entry.tool_id:
        return False
    if approval_level.enabled() and approval_level.is_critical(frame, None):
        return True
    if skips:
        return False
    return f"tool:{entry.tool_id}" not in approved and f"source:{entry.source_id}" not in approved


def unattended_refused_tool_ids(entries: list[Any], agent_id: str | None, session_id: str | None) -> frozenset[str]:
    if not agent_id or not entries:
        return frozenset()
    try:
        session = _unattended_session(session_id)
        if session is None:
            return frozenset()
        from app.chat import approval_level
        from src.repositories import mcp_sources_repo, tool_registry_repo
        from src.repositories.tool_registry import PASSTHROUGH

        skips = approval_level.enabled() and approval_level.skips_card(
            approval_level.effective_level(session.user_email, agent_id), human_turn=False
        )
        approved = _approved_keys(agent_id)
        read_only = read_only_frame_resolver()
        rows = {row["tool_id"]: row for row in tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=False)}
        sources = {source["id"]: source for source in mcp_sources_repo().list_all()}
        return frozenset(
            entry.tool_id
            for entry in entries
            if _refused_unattended(
                entry, rows.get(entry.tool_id) or {}, sources.get(entry.source_id), approved, read_only, skips
            )
        )
    except Exception as exc:
        from src.repositories import RequiresPostgresBackend

        if not isinstance(exc, RequiresPostgresBackend):
            logger.warning("unattended tool filter failed for agent %s; listing every tool", agent_id, exc_info=True)
        return frozenset()
