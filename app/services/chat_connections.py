from __future__ import annotations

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


def _states(user: dict[str, Any]) -> dict[str, tuple[str, str]]:
    from app.api.mcp_passthrough import visible_passthrough_sources
    from app.services.per_user_connections import connection_statuses

    states: dict[str, tuple[str, str]] = {}
    for source in visible_passthrough_sources(user):
        states[source["id"]] = (CONNECTED, "shared")
    for status in connection_statuses(user, is_admin=is_admin(user)):
        if not status["can_act"]:
            continue
        state = CONNECTED if status["has_secret"] else SIGN_IN_NEEDED
        states[status["id"]] = (state, status["auth_kind"])
    return states


def connection_offers(context: ChatContext) -> list[dict[str, Any]]:
    states = _states(context.user)
    pending = _pending_requests(str(context.user["id"]))
    attached = _attached_ids(context.agent)
    offers: list[dict[str, Any]] = []
    for source in _registered_sources():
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
    _write_connections(agent, sorted(attached | {source_id}), str(context.user["id"]))
    return True


def detach(context: ChatContext, source_id: str) -> bool:
    agent = context.agent
    if agent is None or not context.owns_agent:
        return False
    attached = _attached_ids(agent)
    if attached is None or source_id not in attached:
        return False
    _write_connections(agent, sorted(attached - {source_id}), str(context.user["id"]))
    return True


def _write_connections(agent: dict[str, Any], connections: list[str], user_id: str) -> None:
    from app.api.agents_builder_shared import _decode, _hydrate_builder_axes, _sync_builder_scope
    from src.audit_helpers import log_safe

    knowledge, plugins = _hydrate_builder_axes(
        agent["id"], _decode(agent.get("knowledge"), []), _decode(agent.get("plugins"), [])
    )
    _sync_builder_scope(agent["id"], knowledge, plugins, user_id, connections=connections)
    log_safe(user_id=user_id, action="agent.update", resource=agent["id"], params={"fields": ["connections"]})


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
    from fastapi import HTTPException

    from app.api.mcp_user_secrets import _require_source_grant
    from src.request_memo import clear

    clear()
    try:
        _require_source_grant(source_id, user)
    except HTTPException:
        return False
    return True


def grant_through_group(source_id: str, requester: dict[str, Any], actor_id: str) -> dict[str, Any] | None:
    from src.repositories import user_group_members_repo

    members = user_group_members_repo()
    for group in granting_groups(source_id, str(requester["id"])):
        members.add_member(str(requester["id"]), group["id"], source=REQUEST_SOURCE, added_by=actor_id)
        if grants_access(source_id, requester):
            return group
        members.remove_member(str(requester["id"]), group["id"], require_source=REQUEST_SOURCE)
    return None
