"""Unattended tool approvals for an agent profile — §B of
``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.

An unattended run (the agent API with no card-capable sink, a schedule, a
trigger) answers every approval card ``unattended`` → deny. These routes let
the agent's OWNER pre-approve specific tools for such runs; the chat
manager then answers the card ``allow`` (``app/chat/tool_approvals.py``).

- ``GET /api/v1/agents/{agent_id}/tool-approvals`` — owner or admin (a
  grantee cannot read it: it describes what the agent does unattended, a
  management concern, not a use one). Session token or user PAT.
  Returns ``{approvals: [key, ...], available: [{key, label, source,
  mutating, kind}, ...]}`` — ``available`` lists what the agent can reach
  under its scope today.
- ``PUT /api/v1/agents/{agent_id}/tool-approvals`` — owner only, session
  token only (a standing grant of unattended write power is set by a person,
  never by a PAT an agent could hold). Body ``{approvals: [key, ...]}``
  REPLACES the set; returns the same shape as GET.

Validation is on write, for keys being ADDED: ``tool:<id>`` must be an
enabled passthrough tool the agent can reach; ``source:<id>`` a registered
MCP source; ``agnes:<name>`` a foundation MCP tool that is not read-only. A
key the agent already holds is kept as-is even if it no longer validates
(the tool left the agent's scope) — it is inert because approvals never
widen reach, and refusing it would leave the owner unable to save any other
change. Removing it is always allowed.

Postgres-only (A3): on the DuckDB app-state backend both routes answer the
typed ``501 requires_postgres_backend``.
"""

from __future__ import annotations

import logging
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app.api.agents_admin import _err, _load_agent
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_session_or_user_pat, require_session_token
from app.auth.human_witnessed import deny_non_human
from app.chat import slack_post_approval
from app.chat import tool_approvals as ta
from app.instance_config import get_instance_brand_short, with_brand
from src.audit_helpers import log_safe
from src.repositories import agent_tool_approvals_repo, mcp_sources_repo, tool_registry_repo
from src.repositories.agent_tool_approvals_pg import AgentToolApprovalsChanged

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agent-tool-approvals"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)


#: Read auth: an interactive session or the caller's own PAT (same as the
#: other owner-facing agent reads, e.g. ``GET /{agent_id}/memories``).
_SESSION_OR_USER_PAT = require_session_or_user_pat()


class ToolApprovalsRequest(BaseModel):
    approvals: list[str] = Field(default_factory=list, max_length=ta.MAX_APPROVALS_PER_AGENT)


class ToolApprovalAvailable(BaseModel):
    key: str
    label: str
    source: str
    mutating: bool
    kind: str
    run_names: list[str] = []


class ToolApprovalsResponse(BaseModel):
    approvals: list[str]
    available: list[ToolApprovalAvailable]


def _reachable_passthrough_tools(agent: dict[str, Any], *, ignore_action_policy: bool = False) -> list[dict[str, Any]]:
    """Passthrough tool rows the agent can reach, through the same listing
    the passthrough surface itself uses — so what the owner may approve is
    exactly what the agent would be offered.

    An all-``'all'`` (passthrough) agent runs on its owner's plain identity;
    any other agent runs as a restricted ``AgentPrincipal`` (owner's grants,
    never the admin short-circuit, narrowed to its connection scope).
    """
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.auth.session_principal import AgentPrincipal
    from src.agent_scope_intersection import agent_is_passthrough

    owner_id = agent.get("owner_user_id") or ""
    if agent_is_passthrough(agent):
        caller: Any = {"id": owner_id}
    else:
        caller = AgentPrincipal(
            session_id="",
            agent_id=agent["id"],
            owner_user_id=owner_id,
            owner_email="",
            intersection={},
            caller_user_id=owner_id,
        )
    return _visible_passthrough_tools(caller, ignore_agent_policy=ignore_action_policy)


def _instance_uses_engine(request: Request, agent: dict[str, Any]) -> bool:
    from app.chat.tool_runtime import runs_in_process

    return bool(runs_in_process(agent))


def _approvable_foundation_names(engine: bool) -> list[str]:
    """Agnes tools worth offering: ones that can actually ask on this
    runtime (see ``tool_approvals.approvable_agnes_tool_names``), not
    admin-only (an agent never holds the admin short-circuit), not hidden on
    this instance."""
    from app.api.mcp.foundation_tools import (
        ADMIN_TOOL_NAMES,
        INTERACTIVE_SESSION_ONLY_TOOL_NAMES,
        PERSON_AGENT_TOOL_NAMES,
        feature_hidden_tool_names,
    )

    hidden = feature_hidden_tool_names() | INTERACTIVE_SESSION_ONLY_TOOL_NAMES | PERSON_AGENT_TOOL_NAMES
    names = ta.approvable_agnes_tool_names(engine)
    if not engine:
        names = names | ta.approvable_native_foundation_tool_names()
    return sorted(
        n for n in names if n not in ADMIN_TOOL_NAMES and n not in hidden and n not in ta.AUTO_ALLOWED_TOOL_NAMES
    )


def _read_only_foundation_names() -> frozenset[str] | None:
    try:
        from app.api import mcp_http

        return frozenset(
            t.name
            for t in mcp_http.mcp._tool_manager.list_tools()
            if t.annotations is not None and t.annotations.read_only_hint is True
        )
    except Exception:
        logger.warning("tool approvals: could not read the foundation read-only hints", exc_info=True)
        return None


def _approval_sources(*, enabled_only: bool = False) -> dict[str, dict[str, Any]]:
    from src.wallet.access_classify import without_purchased

    return {
        source["id"]: source for source in without_purchased(mcp_sources_repo().list_all(enabled_only=enabled_only))
    }


def _available(
    agent: dict[str, Any], engine: bool, sources: dict[str, dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    from src.mcp_catalog import own_display_name

    if sources is None:
        sources = _approval_sources(enabled_only=True)
    out: list[dict[str, Any]] = []
    reachable = _reachable_passthrough_tools(agent)
    index = ta._passthrough_index() if reachable else []
    for tool in reachable:
        source = sources.get(tool.get("source_id"))
        if source is None or not source.get("enabled", True) or slack_post_approval.is_slack_post(source, tool):
            continue
        source_name = own_display_name(source) or source.get("name") or source["id"]
        out.append(
            {
                "key": f"tool:{tool['tool_id']}",
                "label": tool.get("exposed_name") or tool["tool_id"],
                "source": source_name,
                "mutating": bool(tool.get("mutating")),
                "kind": "passthrough",
                "run_names": ta.agnes_run_names(
                    tool["tool_id"], source.get("name") or "", tool.get("exposed_name") or "", index
                ),
            }
        )
    out.sort(key=lambda item: (item["source"], item["label"]))
    read_only = _read_only_foundation_names() or frozenset()
    for name in _approvable_foundation_names(engine):
        out.append(
            {
                "key": f"agnes:{name}",
                "label": name,
                "source": "agnes",
                "mutating": name not in read_only,
                "kind": "agnes",
            }
        )
    return out


def _validate_new_key(
    key: str,
    agent: dict[str, Any],
    reachable_ids: set[str] | None,
    engine: bool,
    *,
    sources: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    """``None`` when ``key`` may be added, else the refusal reason."""
    parsed = ta.parse_grant_key(key)
    if parsed is None:
        return "not a grant key (expected tool:<id>, source:<id> or agnes:<tool>)"
    kind, ref = parsed
    if kind == "tool":
        from src.repositories.tool_registry import PASSTHROUGH
        from src.wallet.access_classify import is_purchased_source

        tool = tool_registry_repo().get(ref)
        if tool is None or tool.get("mode") != PASSTHROUGH or not tool.get("enabled", True):
            return "no such passthrough tool"
        source_id = tool["source_id"]
        if (sources is not None and source_id not in sources) or (sources is None and is_purchased_source(source_id)):
            return "no such passthrough tool"
        if reachable_ids is not None and ref not in reachable_ids:
            return "tool is not reachable by this agent"
        source = sources.get(source_id) if sources is not None else mcp_sources_repo().get(source_id)
        if source is not None and slack_post_approval.is_slack_post(source, tool):
            return with_brand(slack_post_approval.REFUSAL)
        return None
    if kind == "source":
        from src.wallet.access_classify import is_purchased_source

        if sources is not None:
            registered = ref in sources
        else:
            registered = mcp_sources_repo().get(ref) is not None and not is_purchased_source(ref)
        return None if registered else "no such MCP source"
    # The same set `available` offers: never an admin-only tool, and never
    # one hidden on this instance right now — otherwise a stored grant would
    # auto-allow a tool the moment an operator enables it, without the owner
    # ever having been offered it.
    if ref not in _approvable_foundation_names(engine):
        return f"not an approvable {get_instance_brand_short()} tool (unknown, read-only, admin-only, or not enabled on this instance)"
    return None


def _payload(
    agent: dict[str, Any], keys: list[str], engine: bool, sources: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    return {"approvals": keys, "available": _available(agent, engine, sources)}


@router.get("/{agent_id}/tool-approvals", response_model=ToolApprovalsResponse)
def get_tool_approvals(
    agent_id: str,
    request: Request,
    user: dict = Depends(_SESSION_OR_USER_PAT),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    # Resolve the PG-only repo first: on the DuckDB backend this is the typed
    # 501 whatever the agent id, rather than a 404-or-501 depending on it.
    deny_non_human(user, request, what="Unattended tool approvals are")
    repo = agent_tool_approvals_repo()
    agent = _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)
    keys = repo.list_keys(agent_id)
    return _payload(agent, keys, _instance_uses_engine(request, agent), _approval_sources(enabled_only=True))


@router.put("/{agent_id}/tool-approvals", response_model=ToolApprovalsResponse)
def put_tool_approvals(
    agent_id: str,
    request: Request,
    payload: ToolApprovalsRequest,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
):
    deny_non_human(user, request, what="Unattended tool approvals are")
    repo = agent_tool_approvals_repo()
    agent = _load_agent(agent_id, user, conn, require_owner=True)
    current = set(repo.list_keys(agent_id))
    wanted: list[str] = []
    seen: set[str] = set()
    for key in payload.approvals:
        if not isinstance(key, str):
            raise _err(400, "invalid_grant_key", "every approval must be a string grant key")
        key = key.strip()
        if key in seen:
            continue
        seen.add(key)
        wanted.append(key)
    added = [k for k in wanted if k not in current]
    reachable_ids: set[str] | None = None
    if any(k.startswith("tool:") for k in added):
        reachable_ids = {t["tool_id"] for t in _reachable_passthrough_tools(agent)}
    engine = _instance_uses_engine(request, agent)
    sources = _approval_sources()
    for key in added:
        reason = _validate_new_key(key, agent, reachable_ids, engine, sources=sources)
        if reason is not None:
            raise _err(400, "invalid_grant_key", f"{key!r}: {reason}")
    try:
        stored = repo.replace(agent_id, wanted, actor_id=user["id"], expected_keys=current)
    except AgentToolApprovalsChanged as exc:
        raise _err(409, "approvals_changed", "Tool approvals changed while saving. Reload them and try again.") from exc
    removed = sorted(current - set(stored))
    log_safe(
        user_id=user["id"],
        action="agent.tool_approvals.update",
        resource=f"agent:{agent_id}",
        params={"agent_id": agent_id, "added": sorted(added), "removed": removed, "count": len(stored)},
    )
    return _payload(agent, stored, engine, sources)
