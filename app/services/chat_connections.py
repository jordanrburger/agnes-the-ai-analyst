from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

CONNECTED = "connected"
SIGN_IN_NEEDED = "sign_in_needed"
NO_ACCESS = "no_access"
REQUESTED = "requested"

REGISTER_HREF = "/admin/mcp-sources"
REQUEST_SOURCE = "connection_access_request"


@dataclass(frozen=True)
class ChatContext:
    session_id: str
    user: dict[str, Any]
    agent: dict[str, Any] | None

    @property
    def owns_agent(self) -> bool:
        return self.agent is not None and str(self.agent.get("owner_user_id")) == str(self.user["id"])


def chat_context(session_id: str, user: dict[str, Any]) -> ChatContext | None:
    from src.repositories import agents_repo, chat_session_repo

    session = chat_session_repo().get_session(session_id)
    if session is None or str(session.user_email).lower() != str(user.get("email") or "").lower():
        return None
    agent_id = str(getattr(session, "agent_id", None) or "")
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if agent is not None and agent.get("deleted_at") is not None:
        agent = None
    return ChatContext(session_id=session_id, user=user, agent=agent)


def conversation_path(session_id: str) -> str:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    agent_id = str(getattr(session, "agent_id", None) or "") if session is not None else ""
    if agent_id:
        return f"/agents?open={quote(agent_id, safe='')}&session={quote(session_id, safe='')}"
    return f"/chat?session={quote(session_id, safe='')}"


def display_name(source: dict[str, Any]) -> str:
    from app.services.connection_popularity import source_catalog_entry
    from src.mcp_catalog import readable_source_name

    entry = source_catalog_entry(source)
    return entry["name"] if entry else readable_source_name(str(source.get("name") or source["id"]))


def is_admin(user: dict[str, Any]) -> bool:
    from app.api.mcp_policy import caller_authority

    return caller_authority(user).is_admin


def _registered_sources() -> list[dict[str, Any]]:
    from src.repositories import mcp_sources_repo
    from src.wallet.access_classify import without_purchased

    return without_purchased(mcp_sources_repo().list_all(enabled_only=True))


def _attached_ids(agent: dict[str, Any] | None) -> set[str] | None:
    if agent is None:
        return set()
    if (agent.get("connections_mode") or "selected") == "all":
        return None
    from src.repositories import agents_repo

    return {row["item_id"] for row in agents_repo().get_scope(agent["id"]) if row.get("item_type") == "connection"}


def _pending_requests(user_id: str) -> set[str]:
    from src.repositories import RequiresPostgresBackend, connection_access_requests_repo

    try:
        return connection_access_requests_repo().pending_source_ids(user_id)
    except RequiresPostgresBackend:
        return set()


def reachable_source_ids(user: dict[str, Any]) -> set[str] | None:
    from app.api.mcp_passthrough import _visible_passthrough_tools
    from app.api.mcp_policy import caller_authority
    from app.services.mcp_member_access import member_access_source_ids_for

    authority = caller_authority(user)
    if authority.is_admin:
        return None
    reachable = {tool["source_id"] for tool in _visible_passthrough_tools(user)}
    if not authority.restricted:
        reachable |= member_access_source_ids_for(authority.user_id)
    return reachable


def _states(user: dict[str, Any], sources: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    from app.services.per_user_connections import connection_statuses

    reachable = reachable_source_ids(user)
    statuses = {status["id"]: status for status in connection_statuses(user, is_admin=is_admin(user))}
    states: dict[str, tuple[str, str]] = {}
    for source in sources:
        if reachable is not None and source["id"] not in reachable:
            continue
        status = statuses.get(source["id"])
        if status is None:
            states[source["id"]] = (CONNECTED, "shared")
        else:
            states[source["id"]] = (CONNECTED if status["has_secret"] else SIGN_IN_NEEDED, status["auth_kind"])
    return states


def connection_offers(context: ChatContext) -> list[dict[str, Any]]:
    sources = _registered_sources()
    states = _states(context.user, sources)
    pending = _pending_requests(str(context.user["id"]))
    attached = _attached_ids(context.agent)
    offers: list[dict[str, Any]] = []
    for source in sources:
        state, auth_kind = states.get(source["id"], (NO_ACCESS, ""))
        if state == NO_ACCESS and source["id"] in pending:
            state = REQUESTED
        reachable = state in (CONNECTED, SIGN_IN_NEEDED)
        offers.append(
            {
                "source_id": source["id"],
                "name": display_name(source),
                "state": state,
                "sign_in": auth_kind if auth_kind in ("oauth", "secret") else "none",
                "attached": reachable and (attached is None or source["id"] in attached),
            }
        )
    offers.sort(key=lambda offer: offer["name"].lower())
    return offers


def _matches(offer: dict[str, Any], wanted: str) -> bool:
    needle = " ".join(wanted.lower().replace("-", " ").replace("_", " ").split())
    name = offer["name"].lower()
    return bool(needle) and (needle == name or needle in name or name in needle)


def find_offer(offers: list[dict[str, Any]], source_id: str, service: str) -> dict[str, Any] | None:
    if source_id:
        return next((offer for offer in offers if offer["source_id"] == source_id), None)
    exact = [offer for offer in offers if offer["name"].lower() == service.strip().lower()]
    return (exact or [offer for offer in offers if _matches(offer, service)] or [None])[0]


def connect_href(source_id: str, auth_kind: str, session_id: str) -> str:
    from app.services.per_user_connections import library_connection_href

    if auth_kind == "oauth":
        return f"/api/mcp/sources/{quote(source_id, safe='')}/oauth/authorize?origin=chat&session={quote(session_id, safe='')}"
    return library_connection_href(source_id)


def card(context: ChatContext, offer: dict[str, Any] | None, service: str) -> dict[str, Any]:
    agent = context.agent or {}
    base = {"agent_id": agent.get("id"), "agent_name": agent.get("name"), "session_id": context.session_id}
    if offer is None:
        return {
            **base,
            "kind": "not_registered",
            "name": service.strip() or "This service",
            "admin": is_admin(context.user),
            "href": REGISTER_HREF,
        }
    common = {**base, "source_id": offer["source_id"], "name": offer["name"]}
    if offer["state"] == SIGN_IN_NEEDED:
        return {
            **common,
            "kind": "connect",
            "attach": context.owns_agent and not offer["attached"],
            "href": connect_href(offer["source_id"], offer["sign_in"], context.session_id),
            "redirect": offer["sign_in"] == "oauth",
        }
    if offer["state"] == CONNECTED:
        if context.owns_agent and not offer["attached"]:
            return {**common, "kind": "attach"}
        return {**common, "kind": "ready"}
    if offer["state"] == REQUESTED:
        return {**common, "kind": "requested"}
    return {**common, "kind": "request_access"}


def attach(context: ChatContext, source_id: str) -> bool:
    agent = context.agent
    if agent is None or not context.owns_agent:
        return False
    attached = _attached_ids(agent)
    if attached is None or source_id in attached:
        return False
    from app.api.agents_builder_shared import _validated_connections

    _validated_connections([source_id], str(context.user["id"]), attached)
    _write_connection(agent["id"], source_id, str(context.user["id"]), present=True)
    return True


def detach(context: ChatContext, source_id: str) -> bool:
    agent = context.agent
    if agent is None or not context.owns_agent:
        return False
    attached = _attached_ids(agent)
    if attached is None or source_id not in attached:
        return False
    _write_connection(agent["id"], source_id, str(context.user["id"]), present=False)
    return True


def _write_connection(agent_id: str, source_id: str, user_id: str, *, present: bool) -> None:
    from src.audit_helpers import log_safe
    from src.repositories import agents_repo

    repo = agents_repo()
    items = [(row["item_type"], row["item_id"]) for row in repo.get_scope(agent_id)]
    items = [item for item in items if item != ("connection", source_id)]
    if present:
        items.append(("connection", source_id))
    repo.set_scope(agent_id, items, granted_by=user_id)
    log_safe(user_id=user_id, action="agent.update", resource=agent_id, params={"fields": ["connections"]})


def _member_counts(group_ids: list[str]) -> dict[str, int]:
    from src.repositories import user_group_members_repo

    return user_group_members_repo().count_members_by_group(group_ids)


def granting_groups(source_id: str, requester_id: str) -> list[dict[str, Any]]:
    from app.services.mcp_member_access import get_member_access, member_access_group_ids
    from src.repositories import tool_registry_repo, user_group_members_repo, user_groups_repo

    candidates: set[str] = set()
    for tool in tool_registry_repo().list_for_source(source_id):
        candidates.update(tool_registry_repo().grants_for_tool(tool["tool_id"]))
    if get_member_access(source_id) is not None:
        candidates.update(member_access_group_ids(source_id))
    candidates -= set(user_group_members_repo().list_groups_for_user(requester_id))
    groups = [group for group in (user_groups_repo().get(gid) for gid in candidates) if group is not None]
    groups = [group for group in groups if not (group.get("is_system") and group.get("name") == "Admin")]
    counts = _member_counts([group["id"] for group in groups])
    return sorted(groups, key=lambda group: (counts.get(group["id"], 0), str(group.get("name") or "")))


def grants_access(source_id: str, user: dict[str, Any]) -> bool:
    from src.request_memo import clear

    clear()
    reachable = reachable_source_ids(user)
    return reachable is None or source_id in reachable


def connection_group_name(source: dict[str, Any]) -> str:
    return f"Connection: {display_name(source)} ({source['id']})"


def _group_marker(source: dict[str, Any]) -> str:
    return f"Created by connection access requests; gives its members only the MCP source {source['id']}."


def _connection_group(source: dict[str, Any], actor_id: str) -> dict[str, Any] | None:
    from src.repositories import user_groups_repo

    groups = user_groups_repo()
    existing = groups.get_by_name(connection_group_name(source))
    if existing is not None:
        return existing if existing.get("description") == _group_marker(source) else None
    return groups.create(name=connection_group_name(source), description=_group_marker(source), created_by=actor_id)


def _copy_grants(source: dict[str, Any], template_id: str, group_id: str, actor_id: str) -> Callable[[], None]:
    from app.resource_types import ResourceType
    from app.services.mcp_member_access import member_access_group_ids
    from src.repositories import resource_grants_repo, tool_registry_repo

    tools = tool_registry_repo()
    added: list[str] = []
    for tool in tools.list_for_source(source["id"]):
        rows = {row["group_id"]: row["allow_mutating"] for row in tools.grant_rows_for_tool(tool["tool_id"])}
        if template_id in rows and group_id not in rows:
            tools.add_grant(tool["tool_id"], group_id, allow_mutating=bool(rows[template_id]))
            added.append(tool["tool_id"])
    grants = resource_grants_repo()
    source_type = ResourceType.MCP_SOURCE.value

    def own_rows() -> list[dict[str, Any]]:
        return [
            row
            for row in grants.list_all(resource_type=source_type)
            if row["group_id"] == group_id and row["resource_id"] == source["id"]
        ]

    created_ids: set[str] = set()
    if template_id in member_access_group_ids(source["id"]) and not own_rows():
        grants.ensure_grant(group_id, source_type, source["id"], assigned_by=actor_id, source=REQUEST_SOURCE)
        created_ids = {row["id"] for row in own_rows() if row.get("source") == REQUEST_SOURCE}

    def undo() -> None:
        for tool_id in added:
            tools.remove_grant(tool_id, group_id)
        for row in own_rows():
            if row["id"] in created_ids:
                grants.delete(row["id"])

    return undo


def grant_through_group(source: dict[str, Any], requester: dict[str, Any], actor_id: str) -> dict[str, Any] | None:
    from src.repositories import user_group_members_repo

    group = _connection_group(source, actor_id)
    if group is None:
        return None
    members = user_group_members_repo()
    requester_id = str(requester["id"])
    members.add_member(requester_id, group["id"], source=REQUEST_SOURCE, added_by=actor_id)
    if grants_access(source["id"], requester):
        return group
    for template in granting_groups(source["id"], requester_id):
        if template["id"] == group["id"]:
            continue
        undo = _copy_grants(source, template["id"], group["id"], actor_id)
        if grants_access(source["id"], requester):
            return group
        undo()
    members.remove_member(requester_id, group["id"], require_source=REQUEST_SOURCE)
    return None
