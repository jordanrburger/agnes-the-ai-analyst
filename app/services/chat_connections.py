from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypeVar
from urllib.parse import quote

T = TypeVar("T")

CONNECTED = "connected"
SIGN_IN_NEEDED = "sign_in_needed"
NO_ACCESS = "no_access"
REQUESTED = "requested"

REGISTER_HREF = "/admin/mcp-sources"
ADMIN_MODE_HREF = "/settings/access#admin-mode"
MEMBERSHIP_SOURCE = "admin"


@dataclass(frozen=True)
class ChatContext:
    session_id: str
    user: dict[str, Any]
    agent: dict[str, Any] | None
    own_credential: bool = False

    @property
    def owns_agent(self) -> bool:
        return self.agent is not None and str(self.agent.get("owner_user_id")) == str(self.user["id"])


def chat_context(session_id: str, user: dict[str, Any], *, own_credential: bool = False) -> ChatContext | None:
    from src.repositories import agents_repo, chat_session_repo

    session = chat_session_repo().get_session(session_id)
    if session is None or str(session.user_email).lower() != str(user.get("email") or "").lower():
        return None
    agent_id = str(getattr(session, "agent_id", None) or "")
    agent = agents_repo().get_by_id(agent_id) if agent_id else None
    if agent is not None and agent.get("deleted_at") is not None:
        agent = None
    return ChatContext(session_id=session_id, user=user, agent=agent, own_credential=own_credential)


def conversation_path(session_id: str) -> str:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id)
    agent_id = str(getattr(session, "agent_id", None) or "") if session is not None else ""
    if agent_id:
        return f"/agents?open={quote(agent_id, safe='')}&session={quote(session_id, safe='')}"
    return f"/chat?session={quote(session_id, safe='')}"


def display_name(source: dict[str, Any]) -> str:
    from app.services.connection_popularity import source_catalog_entry
    from src.mcp_catalog import source_display_name

    return source_display_name(source, source_catalog_entry(source))


def logo(source: dict[str, Any]) -> str | None:
    from app.services.connection_popularity import source_logo

    return source_logo(source)


def is_admin(user: dict[str, Any]) -> bool:
    from app.api.mcp_policy import caller_authority

    return caller_authority(user).is_admin


def person_is_admin(user: dict[str, Any]) -> bool:
    from app.auth.admin_gate import person_is_admin as is_admin_person

    return is_admin_person(str(user.get("id") or ""))


def _can_approve_now(user: dict[str, Any]) -> bool:
    from app.auth.admin_gate import run_with_gate_state
    from app.auth.elevation import elevation_paused

    return person_is_admin(user) and not run_with_gate_state(None, elevation_paused, str(user["id"]))


def _chat_closes_admin_gate() -> bool:
    from app.auth.run_identity import DOCKER_BROKER, run_shape

    return run_shape(None, None, DOCKER_BROKER).admin_gate_closed


def as_the_chat(user: dict[str, Any], compute: Callable[[], T]) -> T:
    from app.auth.admin_gate import closed_subject, run_with_gate_state
    from src.request_memo import without_request_memo

    user_id = str(user["id"])
    if closed_subject() == user_id or not _chat_closes_admin_gate():
        return compute()

    def without_admin_rights() -> T:
        with without_request_memo():
            return compute()

    return run_with_gate_state(user_id, without_admin_rights)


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
        return connection_access_requests_repo().open_source_ids(user_id)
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


def _states(user: dict[str, Any], sources: list[dict[str, Any]], only: str | None = None) -> dict[str, tuple[str, str]]:
    from app.services.per_user_connections import connection_statuses

    reachable = reachable_source_ids(user)
    statuses = {status["id"]: status for status in connection_statuses(user, is_admin=is_admin(user), only=only)}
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


def connection_offers(context: ChatContext, only: str | None = None) -> list[dict[str, Any]]:
    sources = [source for source in _registered_sources() if only is None or source["id"] == only]
    states = as_the_chat(context.user, lambda: _states(context.user, sources, only))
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
                "logo": logo(source),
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
    from app.services.per_user_connections import connection_fix_href

    if auth_kind == "oauth":
        return f"/api/mcp/sources/{quote(source_id, safe='')}/oauth/authorize?origin=chat&session={quote(session_id, safe='')}"
    return connection_fix_href(source_id)


def _is_oauth(source: dict[str, Any]) -> bool:
    return (source.get("auth_method") or "").lower() == "oauth"


def oauth_setup_href(context: ChatContext, source_id: str) -> str | None:
    if not person_is_admin(context.user):
        return None
    if context.own_credential and not _can_approve_now(context.user):
        return None
    from src.mcp_catalog import match_catalog_entry, normalize_endpoint

    sources = _registered_sources()
    source = next((row for row in sources if row["id"] == source_id), None)
    if source is None or _is_oauth(source):
        return None
    endpoint = normalize_endpoint(source.get("url"))
    if not endpoint:
        return None
    sibling = next(
        (
            row
            for row in sources
            if row["id"] != source_id and _is_oauth(row) and normalize_endpoint(row.get("url")) == endpoint
        ),
        None,
    )
    if sibling is not None:
        return f"{REGISTER_HREF}/{quote(sibling['id'], safe='')}"
    entry = match_catalog_entry(source.get("url"))
    if entry is not None and entry.get("auth_type") == "oauth":
        return f"{REGISTER_HREF}/{quote(source_id, safe='')}"
    return None


def agent_display_name(agent: dict[str, Any] | None) -> str | None:
    if agent is None:
        return None
    if agent.get("is_default"):
        from app.instance_config import get_instance_brand_short

        return get_instance_brand_short()
    return agent.get("name")


def card(context: ChatContext, offer: dict[str, Any] | None, service: str) -> dict[str, Any]:
    agent = context.agent or {}
    base = {
        "agent_id": agent.get("id"),
        "agent_name": agent_display_name(context.agent),
        "session_id": context.session_id,
    }
    if offer is None:
        return {
            **base,
            "kind": "not_registered",
            "name": service.strip() or "This service",
            "admin": person_is_admin(context.user),
            "href": REGISTER_HREF,
        }
    common = {
        **base,
        "source_id": offer["source_id"],
        "name": offer["name"],
        "logo": offer.get("logo"),
        "owner": context.owns_agent,
    }
    if offer["state"] == SIGN_IN_NEEDED:
        return {
            **common,
            "kind": "connect",
            "attach": context.owns_agent and not offer["attached"],
            "href": connect_href(offer["source_id"], offer["sign_in"], context.session_id),
            "redirect": offer["sign_in"] == "oauth",
            "oauth_setup_href": (
                oauth_setup_href(context, offer["source_id"]) if offer["sign_in"] == "secret" else None
            ),
        }
    if offer["state"] == CONNECTED:
        if offer["attached"]:
            return {**common, "kind": "ready"}
        return {**common, "kind": "attach" if context.owns_agent else "not_in_agent"}
    if offer["state"] == REQUESTED:
        return {**common, "kind": "requested"}
    if person_is_admin(context.user) and not approvable(offer["source_id"]):
        if context.own_credential and not _can_approve_now(context.user):
            return {**common, "kind": "setup_needed", "href": ADMIN_MODE_HREF}
        setup = f"{REGISTER_HREF}/{quote(offer['source_id'], safe='')}"
        return {**common, "kind": "setup_needed", "admin": True, "href": setup}
    if context.own_credential and _can_approve_now(context.user):
        return {**common, "kind": "request_access", "admin": True}
    return {**common, "kind": "request_access"}


STATE_IN_WORDS = {
    CONNECTED: "works now",
    SIGN_IN_NEEDED: "the person has to sign in first",
    NO_ACCESS: "not shared with the person",
    REQUESTED: "the person asked for it and an admin has not decided",
}


def what_to_say(shown: dict[str, Any]) -> str:
    name = shown["name"]
    agent = shown.get("agent_name") or "this chat"
    kind = shown["kind"]
    if kind == "connect":
        sign_in = f"The card is where the person signs in to {name} with their own account."
        if not shown.get("owner"):
            return sign_in
        if not shown.get("attach") or shown.get("redirect"):
            return f"{sign_in} {agent} can use it right after."
        return f"{sign_in} Back in this chat the card then lets {agent} use it."
    if kind == "attach":
        return f"{name} is connected for the person; the card lets {agent} use it."
    if kind == "ready":
        return f"{name} works in this chat now."
    if kind == "not_in_agent":
        return f"{name} is connected for the person, but {agent} does not use it and only its owner can add it."
    if kind == "requested":
        return f"The person already asked for {name} and an admin has not decided yet."
    if kind == "setup_needed":
        return (
            f"{name} is registered but not shared with the person, and no card can share it until its setup is "
            "finished. The person is an admin and the card leads them to that setup. Nobody has to approve anything."
        )
    if kind == "not_registered":
        if shown.get("admin"):
            return f"{name} is not registered here. The person is an admin and the card opens the place to add it."
        return f"{name} is not registered here and only an admin can add it."
    return (
        f"{name} is not shared with the person yet. Nothing was asked or sent: the person asks for it themselves "
        "with the button on the card. Say only that, not who decides or how fast."
    )


def attach(context: ChatContext, source_id: str) -> bool:
    agent = context.agent
    if agent is None or not context.owns_agent:
        return False
    attached = _attached_ids(agent)
    if attached is None or source_id in attached:
        return False
    from app.api.agents_builder_shared import _validated_connections
    from src.repositories import agents_repo

    user_id = str(context.user["id"])
    _validated_connections([source_id], user_id, attached)
    changed = agents_repo().add_scope_item(agent["id"], "connection", source_id, granted_by=user_id)
    _audit_connections(agent["id"], user_id, changed)
    return changed


def detach(context: ChatContext, source_id: str) -> bool:
    agent = context.agent
    if agent is None or not context.owns_agent or _attached_ids(agent) is None:
        return False
    from src.repositories import agents_repo

    user_id = str(context.user["id"])
    changed = agents_repo().remove_scope_item(agent["id"], "connection", source_id)
    _audit_connections(agent["id"], user_id, changed)
    return changed


def _audit_connections(agent_id: str, user_id: str, changed: bool) -> None:
    from src.audit_helpers import log_safe

    if changed:
        log_safe(user_id=user_id, action="agent.update", resource=agent_id, params={"fields": ["connections"]})


def grants_access(source_id: str, user: dict[str, Any]) -> bool:
    from src.request_memo import clear

    clear()
    reachable = as_the_chat(user, lambda: reachable_source_ids(user))
    return reachable is None or source_id in reachable


def connection_group_name(source: dict[str, Any]) -> str:
    return f"Connection: {display_name(source)} ({source['id']})"


def approvable(source_id: str) -> bool:
    from app.services.mcp_member_access import get_member_access
    from src.repositories import tool_registry_repo
    from src.repositories.tool_registry import PASSTHROUGH

    if get_member_access(source_id) is None:
        return False
    tools = tool_registry_repo().list_for_source(source_id)
    return any(tool.get("mode") == PASSTHROUGH and tool.get("enabled", True) for tool in tools)


def _dedicated(group: dict[str, Any], source: dict[str, Any]) -> bool:
    from app.resource_types import ResourceType
    from src.repositories import resource_grants_repo, tool_registry_repo

    if not str(group.get("name") or "").endswith(f"({source['id']})"):
        return False
    for row in resource_grants_repo().list_all():
        if row["group_id"] != group["id"]:
            continue
        if row["resource_type"] != ResourceType.MCP_SOURCE.value or row["resource_id"] != source["id"]:
            return False
    own_tools = {tool["tool_id"] for tool in tool_registry_repo().list_for_source(source["id"])}
    return tool_registry_repo().granted_tool_ids_for_groups([group["id"]]) <= own_tools


def _connection_group(source: dict[str, Any], actor_id: str) -> dict[str, Any] | None:
    import sqlalchemy as sa

    from src.repositories import connection_access_requests_repo, user_groups_repo

    groups = user_groups_repo()
    for group_id in connection_access_requests_repo().granted_group_ids(source["id"]):
        group = groups.get(group_id)
        if group is not None and _dedicated(group, source):
            return group
    name = connection_group_name(source)
    existing = groups.get_by_name(name)
    if existing is None:
        try:
            existing = groups.create(
                name=name,
                description=f"People an admin let use {display_name(source)} through a connection access request.",
                created_by=actor_id,
            )
        except sa.exc.IntegrityError:
            existing = groups.get_by_name(name)
    return existing if existing is not None and _dedicated(existing, source) else None


def _ready_group(source: dict[str, Any], group: dict[str, Any], allow_writes: bool, actor_id: str) -> bool:
    from app.resource_types import ResourceType
    from app.services.mcp_member_access import GRANT_SOURCE, member_access_group_ids, sync_tool_grants
    from src.repositories import resource_grants_repo, user_group_members_repo

    if group["id"] in member_access_group_ids(source["id"]):
        return True
    if user_group_members_repo().count_members(group["id"]) > 0:
        return False
    sync_tool_grants(source["id"], group_ids=[group["id"]], allow_writes=allow_writes)
    resource_grants_repo().ensure_grant(
        group["id"], ResourceType.MCP_SOURCE.value, source["id"], assigned_by=actor_id, source=GRANT_SOURCE
    )
    return True


def grant_through_member_access(
    source: dict[str, Any], requester: dict[str, Any], actor_id: str
) -> dict[str, Any] | None:
    from app.services.mcp_member_access import get_member_access
    from src.repositories import user_group_members_repo

    access = get_member_access(source["id"])
    if access is None or not approvable(source["id"]):
        return None
    group = _connection_group(source, actor_id)
    if group is None or not _ready_group(source, group, bool(access["allow_writes"]), actor_id):
        return None
    members = user_group_members_repo()
    requester_id = str(requester["id"])
    members.add_member(requester_id, group["id"], source=MEMBERSHIP_SOURCE, added_by=actor_id)
    if grants_access(source["id"], requester):
        return group
    members.remove_member(requester_id, group["id"], require_source=MEMBERSHIP_SOURCE)
    return None
