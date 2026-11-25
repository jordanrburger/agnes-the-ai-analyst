from __future__ import annotations

import functools
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from pydantic import BaseModel

from src.request_memo import ensure_request_memo, memoized

logger = logging.getLogger(__name__)

REASON_TEXT = {
    "owner_only": "its owner kept this connection's sign-in to themselves",
    "no_grant": "your groups have no grant on this tool; ask an admin for the connection's group",
    "source_hidden": "this connection is not visible to your groups; ask an admin",
    "sign_in_unavailable": "how this connection signs in could not be checked right now",
}


def tools_unavailable_to_caller(agent: dict[str, Any], caller_user_id: str | None) -> list[dict[str, Any]]:
    owner_id = str(agent.get("owner_user_id") or "")
    if not caller_user_id or not owner_id or str(caller_user_id) == owner_id:
        return []
    try:
        return _diff_owner_and_caller_views(agent, owner_id, str(caller_user_id))
    except Exception:
        logger.warning(
            "could not resolve the tools agent %s withholds from %s", agent.get("id"), caller_user_id, exc_info=True
        )
        return []


def _diff_owner_and_caller_views(agent: dict[str, Any], owner_id: str, caller_user_id: str) -> list[dict[str, Any]]:
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.api.mcp_policy import CallerAuthority, _frozen_modes, agent_sign_in_modes
    from src.repositories import mcp_sources_repo

    agent_id = str(agent["id"])
    owner_view = CallerAuthority(user_id=owner_id, is_admin=False, agent_id=agent_id, restricted=True)
    caller_view = CallerAuthority(
        user_id=owner_id,
        is_admin=False,
        agent_id=agent_id,
        restricted=True,
        driven_by_non_owner=True,
        driver_user_id=caller_user_id,
        sign_in_modes=_frozen_modes(agent_sign_in_modes(agent_id)),
    )
    reachable = {t["tool_id"] for t in _visible_passthrough_tools(caller_view)}
    withheld = [t for t in _visible_passthrough_tools(owner_view) if t["tool_id"] not in reachable]
    if not withheld:
        return []
    from app.api.mcp_policy import mcp_source_is_visible_to, user_may_use_tool
    from app.auth.access import is_user_admin

    caller_is_admin = is_user_admin(caller_user_id)
    sources = memoized(("mcp_sources_by_id",), lambda: {s["id"]: s for s in mcp_sources_repo().list_all()})
    out = []
    for tool in withheld:
        source = sources.get(tool.get("source_id")) or {}
        reason = _reason(tool, source, caller_view)
        source_visible = caller_is_admin or mcp_source_is_visible_to(caller_user_id, tool.get("source_id"))
        tool_visible = caller_is_admin or user_may_use_tool(tool, caller_user_id)
        out.append(
            {
                "tool_id": tool["tool_id"] if tool_visible else None,
                "name": tool.get("exposed_name") if tool_visible else None,
                "source_id": tool.get("source_id") if source_visible else None,
                "source_name": (source.get("name") or tool.get("source_id")) if source_visible else None,
                "reason": reason,
                "detail": REASON_TEXT[reason],
            }
        )
    return sorted(out, key=lambda t: (str(t["source_name"]), str(t["name"])))


def _reason(tool: dict[str, Any], source: dict[str, Any], caller_view: Any) -> str:
    from app.api.mcp_policy import mcp_source_is_visible_to, sign_in_plan
    from src.agent_credentials import AgentCredentialUnavailable
    from src.repositories import tool_registry_repo

    try:
        user_id, _ = sign_in_plan(source, caller_view)
    except AgentCredentialUnavailable:
        return "sign_in_unavailable"
    if user_id is None:
        return "owner_only"
    caller_id = caller_view.driver_user_id
    if not mcp_source_is_visible_to(caller_id, tool.get("source_id")):
        return "source_hidden"
    from app.auth.access import tool_grant_group_ids

    groups = sorted(tool_grant_group_ids(caller_id))
    granted_ids = memoized(
        ("granted_tool_ids", tuple(groups)),
        lambda: tool_registry_repo().granted_tool_ids_for_groups(groups),
    )
    if tool.get("tool_id") not in granted_ids:
        return "no_grant"
    return "source_hidden"


OWNER_ONLY_CODES = frozenset(
    {
        "tool_disabled",
        "source_missing",
        "source_disabled",
        "not_in_scope",
        "purchased_access",
        "no_tools_registered",
    }
)

TOOLSET_TEXT: dict[str, tuple[str, str]] = {
    "no_grant": (
        "The groups this agent runs under have no grant on this tool.",
        "Ask an admin to grant the tool to one of those groups.",
    ),
    "no_grant_for_you": (
        "Your groups have no grant on this tool.",
        "Ask an admin to grant the tool to one of your groups.",
    ),
    "source_not_granted": (
        "The connection {source} is not visible to the groups this agent runs under.",
        "Ask an admin to grant the connection to those groups.",
    ),
    "purchased_access": (
        "{source} is a Purchased Access and is not served as an agent tool.",
        "Use it through the wallet.",
    ),
    "mutating_not_allowed": (
        "This tool changes data and is not enabled for the groups this agent runs under.",
        "Ask an admin to allow changes for those groups.",
    ),
    "mutating_not_allowed_for_you": (
        "This tool changes data and your groups are not allowed to make changes with it.",
        "Ask an admin to allow changes for one of your groups.",
    ),
    "not_in_scope": (
        "{source} is outside this agent's connections.",
        "The agent's owner can add the connection to the agent.",
    ),
    "source_missing": ("The connection no longer exists.", "The agent's owner can remove it from the agent."),
    "source_disabled": ("{source} is turned off.", "An admin can turn the connection back on."),
    "tool_disabled": ("This tool is turned off.", "An admin can turn the tool back on."),
    "no_tools_registered": (
        "{source} has no tools registered yet.",
        "An admin can register the connection's tools.",
    ),
    "source_url_refused": (
        "This connection is not configured correctly.",
        "Ask an admin to check it.",
    ),
    "owner_only": (
        "{source} signs in with the agent owner's personal login, which is not shared with you.",
        "The agent's owner can let each person sign in themselves.",
    ),
    "sign_in_unavailable": (
        "How {source} signs in could not be checked right now.",
        "Try again in a moment.",
    ),
    "credential_missing": (
        "You are not signed in to {source}.",
        "Connect {source} from your Connections page.",
    ),
    "owner_credential_missing": (
        "{source} signs in with the agent owner's account, which is not connected.",
        "The agent's owner can connect it.",
    ),
    "approval_required": (
        "This tool needs approval and will be refused on an API run unless it is approved in advance.",
        "The agent's owner can approve it for the agent.",
    ),
    "interactive_approval_required": (
        "This tool needs your approval in chat each time it runs.",
        "Use this tool in an Agnes chat.",
    ),
    "personal_sign_in_required": (
        "Sending a Slack message requires a Slack connection that signs in with your own account.",
        "Use a personal Slack connection that lets you sign in yourself.",
    ),
    "approval_ambiguous": (
        "More than one tool answers to this name, so it cannot be approved in advance.",
        "An admin can rename one of the tools.",
    ),
    "name_reserved": (
        "This tool's name is taken by a built-in tool.",
        "An admin can rename the tool.",
    ),
    "schema_invalid": (
        "This tool's input description is not valid.",
        "An admin can fix the tool's registration.",
    ),
    "schema_unsupported": (
        "This tool's arguments cannot be passed through the sandbox's tool server.",
        "An admin can change the tool's input description.",
    ),
    "registration_failed": (
        "This agent's sandbox could not register the tool.",
        "An admin can fix the tool's registration.",
    ),
    "name_collision": (
        "Another tool with the same name was registered first.",
        "An admin can rename one of the tools.",
    ),
    "unknown": ("This tool is not available.", "Ask an admin."),
    "check_failed": ("The tools could not be checked right now.", "Try again in a moment."),
    "agent_owner_deactivated": (
        "The agent's owner is deactivated.",
        "An admin can reassign or remove the agent.",
    ),
    "agent_not_found": ("The agent could not be found.", "Check the agent and try again."),
    "not_supported": (
        "Tool check is not available for this engine yet.",
        "This agent's tools were not checked, which is not the same as having none.",
    ),
}


Engine = Literal["kai", "docker", "unknown"]
Surface = Literal["interactive", "api"]
Check = Literal["ok", "failed", "not_supported"]
Status = Literal["available", "limited", "unavailable"]


class ToolRowOut(BaseModel):
    tool_id: str
    name: str
    source_id: str
    source_name: str
    mutating: bool
    status: Status
    code: str | None = None
    message: str | None = None
    remedy: str | None = None
    asks_approval: bool = False


class SourceRowOut(BaseModel):
    source_id: str | None = None
    source_name: str | None = None
    status: Literal["unavailable"] = "unavailable"
    code: str
    message: str


class ToolsetSummary(BaseModel):
    available: int = 0
    limited: int = 0
    unavailable: int = 0


class ToolsetOut(BaseModel):
    engine: Engine
    surface: Surface
    checked_at: str
    check: Check
    code: str | None = None
    message: str | None = None
    evaluated_user_id: str | None = None
    tools: list[ToolRowOut] = []
    sources: list[SourceRowOut] = []
    hidden_unavailable: int = 0
    summary: ToolsetSummary = ToolsetSummary()


def toolset_text(code: str, source_name: str | None = None) -> tuple[str, str]:
    message, remedy = TOOLSET_TEXT.get(code, TOOLSET_TEXT["unknown"])
    label = source_name or "this connection"
    return message.format(source=label), remedy.format(source=label)


def current_engine() -> str:
    from app.chat.config import load_chat_config
    from app.chat.kai_engine_files import is_engine_sandbox
    from app.secrets import _state_dir

    return "kai" if is_engine_sandbox(load_chat_config(_state_dir() / "instance.yaml")) else "docker"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _terminal(
    engine: Engine, surface: Surface, check: Check, code: str | None, evaluated_user_id: str | None
) -> ToolsetOut:
    message = toolset_text(code)[0] if code else None
    return ToolsetOut(
        engine=engine,
        surface=surface,
        checked_at=_now(),
        check=check,
        code=code,
        message=message,
        evaluated_user_id=evaluated_user_id,
    )


def resolve_agent_toolset(
    agent: dict[str, Any],
    *,
    evaluated_user_id: str,
    surface: Surface,
    viewer: str,
    authority: Any = None,
    engine: str | None = None,
    include_evaluated_user: bool = False,
) -> ToolsetOut:
    shown_user = evaluated_user_id if include_evaluated_user else None
    try:
        resolved_engine = engine or current_engine()
    except Exception:
        logger.warning("tool check: could not tell which engine agent %s runs on", agent.get("id"), exc_info=True)
        return _terminal("unknown", surface, "failed", "check_failed", shown_user)
    if resolved_engine not in ("kai", "docker"):
        return _terminal("unknown", surface, "not_supported", "not_supported", shown_user)
    from app.auth.run_identity import AgentRunIdentityError

    engine_name: Engine = "kai" if resolved_engine == "kai" else "docker"
    try:
        out = _resolve_engine(engine_name, agent, evaluated_user_id, surface, viewer, authority)
    except AgentRunIdentityError as exc:
        return _terminal(engine_name, surface, "failed", exc.code, shown_user)
    except Exception:
        logger.warning("tool check failed for agent %s", agent.get("id"), exc_info=True)
        return _terminal(engine_name, surface, "failed", "check_failed", shown_user)
    out.evaluated_user_id = shown_user
    return out


@dataclass(frozen=True)
class _Membership:
    members: dict[str, dict[str, Any]]
    skipped: dict[str, str]
    asks_approval: Callable[[dict[str, Any], dict[str, Any] | None], bool]
    approval_frame: Callable[[dict[str, Any], dict[str, Any] | None], str]
    approval_engine: bool


def _kai_membership(agent: dict[str, Any], authority: Any) -> _Membership:
    from app.api.mcp.tools_generator import http_members, passthrough_catalog, passthrough_mcp_tool

    catalog = passthrough_catalog()
    members = {row["tool_id"]: row for row in http_members(catalog, authority)}
    return _Membership(
        members=members,
        skipped=dict(catalog.skipped),
        asks_approval=lambda row, _source: not passthrough_mcp_tool(row).annotations.read_only_hint,
        approval_frame=lambda row, _source: f"mcp__host__{row['exposed_name']}",
        approval_engine=True,
    )


def _docker_membership(agent: dict[str, Any], authority: Any) -> _Membership:
    from app.api.mcp_passthrough import docker_listing

    listing = docker_listing(authority)
    entries = [dto.model_dump(mode="json") for dto in listing.entries]
    registered, rejected = _probe_registration(entries)
    members = {entry["tool_id"]: entry for entry in entries if entry["tool_id"] in registered}
    read_only = _docker_read_only_resolver()
    return _Membership(
        members=members,
        skipped={**listing.skipped, **rejected},
        asks_approval=lambda row, source: read_only(_docker_approval_frame(row, source)) != row["tool_id"],
        approval_frame=_docker_approval_frame,
        approval_engine=False,
    )


PROBE_CACHE_SIZE = 256


class _Listing:
    __slots__ = ("digest", "entries")

    def __init__(self, entries: list[dict[str, Any]]) -> None:
        self.digest = hashlib.sha256(json.dumps(entries, sort_keys=True, default=str).encode()).hexdigest()
        self.entries: list[dict[str, Any]] = entries

    def __hash__(self) -> int:
        return hash(self.digest)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Listing) and other.digest == self.digest


@functools.lru_cache(maxsize=PROBE_CACHE_SIZE)
def _probe_outcome(listing: _Listing) -> tuple[frozenset[str], tuple[tuple[str, str], ...]]:
    entries, listing.entries = listing.entries, []
    registered, rejected = _run_probe(entries)
    return registered, tuple(rejected.items())


def _probe_registration(entries: list[dict[str, Any]]) -> tuple[frozenset[str], dict[str, str]]:
    registered, rejected = _probe_outcome(_Listing(entries))
    return registered, dict(rejected)


def _run_probe(entries: list[dict[str, Any]]) -> tuple[frozenset[str], dict[str, str]]:
    from mcp.server.mcpserver import MCPServer

    from cli.mcp import _dynamic_passthrough as registrar

    server = MCPServer("agnes-toolset-probe")
    if server._tool_manager.list_tools():
        raise RuntimeError("the probe registry is not empty")
    probe = registrar.register_passthrough_rows(server, entries)
    present = {tool.name for tool in server._tool_manager.list_tools()}
    if set(probe.registered) != present:
        raise RuntimeError("the probe registry disagrees with the registration result")
    return frozenset(probe.registered.values()), dict(probe.rejected)


def _docker_approval_frame(row: dict[str, Any], source: dict[str, Any] | None) -> str:
    return f"mcp__agnes__{(source or {}).get('name')}.{row['exposed_name']}"


def _docker_read_only_resolver() -> Callable[[Any], str | None]:
    from app.chat.tool_approvals import read_only_frame_resolver

    try:
        return read_only_frame_resolver()
    except Exception:
        logger.warning("tool check: could not read which tools an admin marked read-only", exc_info=True)
        return lambda _name: None


def _resolve_engine(
    engine: Engine, agent: dict[str, Any], person_id: str, surface: Surface, viewer: str, authority: Any
) -> ToolsetOut:
    from app.api.mcp_policy import connection_scope_ids, passthrough_access_verdict, passthrough_forward_verdict
    from app.auth.run_identity import DOCKER_BROKER, KAI_ENGINE, diagnostic_authority, run_shape
    from src.repositories import mcp_sources_repo, tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    agent_id = str(agent["id"])
    if authority is None:
        transport = KAI_ENGINE if engine == "kai" else DOCKER_BROKER
        authority = diagnostic_authority(agent, person_id, run_shape(agent, person_id, transport))
    membership = (_kai_membership if engine == "kai" else _docker_membership)(agent, authority)
    members = membership.members
    sources = {source["id"]: source for source in mcp_sources_repo().list_all()}
    rows = tool_registry_repo().list_by_mode(PASSTHROUGH, enabled_only=False)
    scope = connection_scope_ids(authority)

    person_callable = _admin_callable(rows, sources) if _person_is_admin(person_id) else frozenset()
    tools: list[ToolRowOut] = []
    hidden = 0
    for row in _candidates(rows, members, scope, authority, person_callable):
        source = sources.get(row["source_id"])
        member = row["tool_id"] in members
        status, code, asks_approval = _row_status(
            row,
            source,
            authority,
            agent_id,
            surface,
            member=member,
            skipped=membership.skipped.get(row["tool_id"]),
            membership=membership,
            access_verdict=passthrough_access_verdict,
            forward_verdict=passthrough_forward_verdict,
        )
        if row["tool_id"] not in person_callable and not _disclosable(viewer, person_id, row, code, member):
            hidden += 1
            continue
        source_name = (source or {}).get("name") or row["source_id"]
        message, remedy = toolset_text(code, source_name) if code else (None, None)
        tools.append(
            ToolRowOut(
                tool_id=row["tool_id"],
                name=row["exposed_name"],
                source_id=row["source_id"],
                source_name=source_name,
                mutating=bool(row.get("mutating")),
                status=status,
                code=code,
                message=message,
                remedy=remedy,
                asks_approval=asks_approval,
            )
        )

    source_rows, hidden_sources = _scope_source_rows(scope, rows, sources, viewer)
    order = {"available": 0, "limited": 1, "unavailable": 2}
    tools.sort(key=lambda t: (order[t.status], t.source_name.lower(), t.name))
    summary = ToolsetSummary(
        available=sum(1 for t in tools if t.status == "available"),
        limited=sum(1 for t in tools if t.status == "limited"),
        unavailable=sum(1 for t in tools if t.status == "unavailable"),
    )
    return ToolsetOut(
        engine=engine,
        surface=surface,
        checked_at=_now(),
        check="ok",
        tools=tools,
        sources=source_rows,
        hidden_unavailable=hidden + hidden_sources,
        summary=summary,
    )


def _person_is_admin(person_id: str) -> bool:
    from app.auth.elevation import admin_reach
    from app.switches import switch_value

    return bool(person_id) and bool(switch_value("connection_agent_tool_grants")) and admin_reach(person_id, rolling_out=True)


def _admin_callable(rows: list[dict[str, Any]], sources: dict[str, dict[str, Any]]) -> frozenset:
    from src.wallet.access_classify import without_purchased

    usable = [
        row
        for row in rows
        if row.get("enabled", True)
        and row["source_id"] in sources
        and sources[row["source_id"]].get("enabled", True)
    ]
    return frozenset(row["tool_id"] for row in without_purchased(usable, key="source_id"))


def _candidates(
    rows: list[dict[str, Any]],
    members: dict[str, dict[str, Any]],
    scope: frozenset | None,
    authority: Any,
    person_callable: frozenset = frozenset(),
) -> list[dict[str, Any]]:
    if scope is not None:
        return [row for row in rows if row["source_id"] in scope]
    if not authority.user_id:
        return []
    if authority.is_admin:
        return list(rows)
    from app.auth.access import tool_grant_group_ids
    from src.repositories import tool_registry_repo

    repo = tool_registry_repo()
    group_ids = list(tool_grant_group_ids(authority.user_id))
    granted = {tool["tool_id"] for tool in repo.list_passthrough_for_groups(group_ids)}
    ordered = sorted(group_ids)

    loaded: list[set] = []

    def granted_any() -> set:
        if not loaded:
            loaded.append(
                memoized(("granted_tool_ids", tuple(ordered)), lambda: repo.granted_tool_ids_for_groups(ordered))
            )
        return loaded[0]

    out = []
    for row in rows:
        if row["tool_id"] in members or row["tool_id"] in granted or row["tool_id"] in person_callable:
            out.append(row)
        elif not row.get("enabled", True) and row["tool_id"] in granted_any():
            out.append(row)
    return out


def _row_status(
    row: dict[str, Any],
    source: dict[str, Any] | None,
    authority: Any,
    agent_id: str,
    surface: Surface,
    *,
    member: bool,
    skipped: str | None,
    membership: _Membership,
    access_verdict: Any,
    forward_verdict: Any,
) -> tuple[Status, str | None, bool]:
    if not member:
        return "unavailable", _unavailable_code(row, source, authority, skipped, access_verdict), False
    from app.chat.slack_post_approval import is_slack_post

    refusal = access_verdict(row, authority)
    if refusal is not None:
        return "limited", refusal.code, False
    slack_post = source is not None and is_slack_post(source, row)
    if slack_post and surface == "api":
        return "limited", "interactive_approval_required", False
    refusal = forward_verdict(row, source, authority, agent_id)
    if refusal is not None:
        return "limited", refusal.code, False
    if slack_post:
        return "available", None, True
    if not membership.asks_approval(row, source):
        return "available", None, False
    if surface != "api":
        return "available", None, True
    from app.chat.tool_approvals import approved_grant_key_for_frame, tool_approval_keys_for_frame

    frame = membership.approval_frame(row, source)
    engine = membership.approval_engine
    if approved_grant_key_for_frame(frame, agent_id, engine=engine) is not None:
        return "available", None, False
    if not tool_approval_keys_for_frame(frame, agent_id, engine=engine):
        return "limited", "approval_ambiguous", False
    return "limited", "approval_required", False


def _unavailable_code(
    row: dict[str, Any], source: dict[str, Any] | None, authority: Any, skipped: str | None, access_verdict: Any
) -> str:
    if source is None:
        return "source_missing"
    if not source.get("enabled", True):
        return "source_disabled"
    if not row.get("enabled", True):
        return "tool_disabled"
    refusal = access_verdict(row, authority, include_mutating=False)
    if refusal is not None:
        return refusal.code
    driver_code = _driver_listing_code(row, source, authority)
    if driver_code:
        return driver_code
    if skipped:
        return skipped
    logger.warning("tool check: tool %s is neither served nor explained", row.get("tool_id"))
    return "unknown"


def _driver_listing_code(row: dict[str, Any], source: dict[str, Any], authority: Any) -> str | None:
    from app.api.mcp_policy import driver_may_use_tool, sign_in_plan
    from src.agent_credentials import AgentCredentialUnavailable

    if not authority.driven_by_non_owner:
        return None
    try:
        user_id, _ = sign_in_plan(source, authority)
    except AgentCredentialUnavailable:
        return "sign_in_unavailable"
    if user_id is None:
        return "owner_only"
    if not driver_may_use_tool(row, authority):
        return "no_grant_for_you"
    return None


def _disclosable(viewer: str, person_id: str, row: dict[str, Any], code: str | None, member: bool) -> bool:
    if viewer in ("owner", "admin") or member:
        return True
    if code in OWNER_ONLY_CODES:
        return False
    from app.api.mcp_policy import mcp_source_is_visible_to, user_may_use_tool

    return mcp_source_is_visible_to(person_id, row["source_id"]) and user_may_use_tool(row, person_id)


def _scope_source_rows(
    scope: frozenset | None, rows: list[dict[str, Any]], sources: dict[str, dict[str, Any]], viewer: str
) -> tuple[list[SourceRowOut], int]:
    if not scope:
        return [], 0
    with_tools = {row["source_id"] for row in rows}
    out: list[SourceRowOut] = []
    hidden = 0
    for source_id in sorted(scope):
        source = sources.get(source_id)
        if source is not None and source_id in with_tools:
            continue
        if viewer not in ("owner", "admin"):
            hidden += 1
            continue
        code = "source_missing" if source is None else "no_tools_registered"
        name = (source or {}).get("name")
        out.append(SourceRowOut(source_id=source_id, source_name=name, code=code, message=toolset_text(code, name)[0]))
    return out, hidden


TOOLS_LABEL = "Passthrough tools, checked at run start"

SNAPSHOT_KEYS = (
    "tools_label",
    "tools_check",
    "tools_check_message",
    "tools_checked_at",
    "tools_engine",
    "tools_unavailable",
    "tools_limited",
    "tools_hidden_unavailable",
    "tools_scope",
)

POLICY_CODES = frozenset(
    {
        "mutating_not_allowed",
        "mutating_not_allowed_for_you",
        "approval_required",
        "interactive_approval_required",
        "approval_ambiguous",
    }
)


def connections_scope(agent: dict[str, Any] | None) -> str | None:
    if agent is None:
        return None
    if agent.get("is_default") or (agent.get("connections_mode") or "selected") == "all":
        return "all"
    return "selected"


def snapshot_from_toolset(
    toolset: ToolsetOut,
    fallback_unavailable: list[dict[str, Any]] | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    unavailable: list[dict[str, Any]] = []
    limited: list[dict[str, Any]] = []
    for tool in toolset.tools:
        if tool.status == "unavailable":
            unavailable.append(
                {
                    "tool_id": tool.tool_id,
                    "name": tool.name,
                    "source_id": tool.source_id,
                    "source_name": tool.source_name,
                    "reason": tool.code,
                    "detail": f"{tool.message} {tool.remedy}".strip(),
                }
            )
        elif tool.status == "limited":
            limited.append(
                {
                    "tool_id": tool.tool_id,
                    "name": tool.name,
                    "source_id": tool.source_id,
                    "source_name": tool.source_name,
                    "code": tool.code,
                    "message": tool.message,
                    "remedy": tool.remedy,
                }
            )
    for source in toolset.sources:
        unavailable.append(
            {
                "tool_id": None,
                "name": None,
                "source_id": source.source_id,
                "source_name": source.source_name,
                "reason": source.code,
                "detail": source.message,
            }
        )
    if toolset.check == "not_supported":
        unavailable = list(fallback_unavailable or [])
    return {
        "tools_label": TOOLS_LABEL,
        "tools_check": toolset.check,
        "tools_check_message": toolset.message if toolset.check != "ok" else None,
        "tools_checked_at": toolset.checked_at,
        "tools_engine": toolset.engine,
        "tools_unavailable": unavailable,
        "tools_limited": limited,
        "tools_hidden_unavailable": toolset.hidden_unavailable,
        "tools_scope": scope,
    }


def failed_snapshot(surface: Surface = "interactive", scope: str | None = None) -> dict[str, Any]:
    return snapshot_from_toolset(_terminal("unknown", surface, "failed", "check_failed", None), scope=scope)


def run_start_toolset(
    agent: dict[str, Any], caller_user_id: str | None, surface: Surface = "interactive"
) -> dict[str, Any] | None:
    person = str(caller_user_id or "")
    if not person:
        return None
    try:
        owner_id = str(agent.get("owner_user_id") or "")
        with ensure_request_memo():
            toolset = resolve_agent_toolset(
                agent,
                evaluated_user_id=person,
                surface=surface,
                viewer="owner" if person == owner_id else "person",
            )
            fallback = tools_unavailable_to_caller(agent, person) if toolset.check == "not_supported" else None
        return snapshot_from_toolset(toolset, fallback, connections_scope(agent))
    except Exception:
        logger.warning("run-start tool snapshot failed for agent %s", agent.get("id"), exc_info=True)
        return failed_snapshot(surface, connections_scope(agent))


def _row_line(row: dict[str, Any]) -> str:
    source = row.get("source_name") or "a connection you cannot see"
    name = f"`{row['name']}`" if row.get("name") else "a tool"
    return f"{name} ({source})"


PROMPT_NAMES_PER_GROUP = 5


def _limited_groups(limited: list[dict[str, Any]], chat_cards: bool) -> list[tuple[str, str, list[str], str]]:
    groups: dict[tuple[str, str], tuple[str, list[str], str]] = {}
    for t in limited:
        source = t.get("source_name") or "a connection you cannot see"
        code = t.get("code") or ""
        quiet_remedy = chat_cards and code == "credential_missing"
        parts = (t.get("message"),) if quiet_remedy else (t.get("message"), t.get("remedy"))
        _, names, _ = groups.setdefault(
            (t.get("source_id") or source, code), (source, [], " ".join(part for part in parts if part) or code)
        )
        names.append(f"`{t['name']}`" if t.get("name") else "a tool")
    return [(source, code, names, reason) for (_, code), (source, names, reason) in groups.items()]


def _group_line(source: str, names: list[str], reason: str, every_name: bool = False) -> str:
    cap = len(names) if every_name else PROMPT_NAMES_PER_GROUP
    shown = ", ".join(names[:cap])
    more = len(names) - cap
    noun = "tool" if len(names) == 1 else "tools"
    listed = f"{shown} and {more} more" if more > 0 else shown
    return f"- {source}, {len(names)} {noun} ({listed}): {reason}\n"


def toolset_prompt_section(snapshot: dict[str, Any] | None, chat_cards: bool = False) -> str:
    if not snapshot:
        return ""
    head = f"\n\n## {TOOLS_LABEL}\n\n"
    if snapshot.get("tools_check") == "failed":
        return (
            head + "The check of this agent's passthrough tools failed when this conversation started, so which of "
            "them work for the person you are talking to is unknown. Do not assume they are all available. "
            "If a call is refused, tell the person the reason it gives."
        )
    unavailable = snapshot.get("tools_unavailable") or []
    limited = snapshot.get("tools_limited") or []
    hidden = int(snapshot.get("tools_hidden_unavailable") or 0)
    if not (unavailable or limited or hidden):
        return ""
    groups = _limited_groups(limited, chat_cards)
    sign_in = [g for g in groups if g[1] == "credential_missing"]
    policy = [g for g in groups if g[1] in POLICY_CODES]
    other = [g for g in groups if g[1] != "credential_missing" and g[1] not in POLICY_CODES]
    lines = [head, "This is a snapshot from when the conversation started. It covers passthrough tools only.\n"]
    if unavailable:
        lines.append("\nUnavailable to the person you are talking to (do not call them):\n")
        for t in unavailable:
            lines.append(f"- {_row_line(t)}: {t.get('detail') or t.get('reason')}\n")
    if sign_in:
        lines.append("\nThe person has not connected their own account yet:\n")
        lines.extend(_group_line(source, names, reason) for source, _code, names, reason in sign_in)
    if policy:
        lines.append("\nRefused on this run (they change data or need approval in advance):\n")
        lines.extend(_group_line(source, names, reason, every_name=True) for source, _code, names, reason in policy)
    if other:
        lines.append("\nLimited (listed, but a call may be refused):\n")
        lines.extend(_group_line(source, names, reason) for source, _code, names, reason in other)
    if hidden:
        verb = "is" if hidden == 1 else "are"
        noun = "tool" if hidden == 1 else "tools"
        lines.append(f"\n{hidden} more {noun} {verb} unavailable; the agent's owner can say why.\n")
    if unavailable:
        lines.append(
            "\nWhen a request needs an unavailable tool, say so in your first reply, naming the tool, the "
            "connection and the reason above, instead of trying it or discovering it later."
        )
    if sign_in and chat_cards:
        lines.append(
            "\nDo not mention a connection the request does not need. When the request needs one the person has "
            "not connected, call the tool anyway: if it is refused because they are not connected, the chat shows "
            "them a card to connect it. Then say in one sentence that once they have connected it, they can send "
            "their message again and you will pick it up."
        )
    elif sign_in:
        lines.append(
            "\nDo not mention a connection the request does not need. When the request needs one the person has "
            "not connected, say in one sentence that this step needs their own account there and that they can "
            "connect it on their Connections page, then do what you can without it."
        )
    if policy:
        lines.append(
            "\nThe tools in that list will be refused on this run, so do not call them. When the request needs "
            "one, say in one sentence why, using the reason above, and offer what you can do instead, such as "
            "drafting the change for the person to make themselves."
        )
    if other:
        lines.append(
            "\nA limited tool may work; use it only when the request needs it, and if it is refused, give the "
            "person the reason and what they can do."
        )
    return "".join(lines)
