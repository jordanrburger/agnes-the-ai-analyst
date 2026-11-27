from __future__ import annotations

import logging
from typing import Any

from app.resource_types import ResourceType
from src.source_access.session_origin import UNKNOWN_SLACK_THREAD

logger = logging.getLogger(__name__)

CHANNEL_ORIGINS: frozenset[str] = frozenset({"slack_thread", "slack_routed", "teams_thread", UNKNOWN_SLACK_THREAD})

CHANNEL_DATA_HINT = (
    "That data is limited to certain people, so I can't use it in a channel. "
    "Ask me in a direct message (in Teams, a 1:1 chat)."
)
CHANNEL_RULES_FILE = "agnes_channel.md"
CHANNEL_RULES_TEXT = (
    "# Channel conversation\n\n"
    "Everyone in this channel reads your answers, so only data that every person on this instance may "
    "read is available here. When a question needs other data, a tool refusal or a missing table means "
    "it is limited to certain people. Say: “" + CHANNEL_DATA_HINT + "”\n"
)


CHANNEL_SURFACES: frozenset[str] = frozenset({"slack_thread", "teams_thread"})


def is_channel_session(session: Any) -> bool:
    from src.source_access.session_origin import _surface_value, effective_origin

    if session is None:
        return False
    return effective_origin(session) in CHANNEL_ORIGINS or _surface_value(session) in CHANNEL_SURFACES


CHANNEL_SESSION_CLAIM = "channel_session"


def channel_claims(session: Any) -> dict[str, bool]:
    return {CHANNEL_SESSION_CLAIM: True} if is_channel_session(session) else {}


def is_channel_principal(user: Any) -> bool:
    from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal

    return isinstance(user, ChannelAnswerPrincipal) or (isinstance(user, AgentPrincipal) and user.channel_answer)


def everyone_reach() -> dict[str, frozenset[str]]:
    from src.agent_scope_intersection import _derived_table_ids, _package_table_ids
    from src.grant_scopes import carrier_group_id
    from src.repositories import resource_grants_repo, use_pg

    carrier = carrier_group_id()
    if not carrier:
        return {}
    repo = resource_grants_repo()
    reach: dict[str, frozenset[str]] = {}
    for rt in ResourceType:
        if rt is ResourceType.ARTIFACT and use_pg():
            from src.repositories import artifacts_repo

            ids = frozenset(artifacts_repo().granted_ids_for_groups([carrier], True))
        else:
            ids = frozenset(r["resource_id"] for r in repo.list_for_groups([carrier], rt.value, include_everyone=True))
        if ids:
            reach[rt.value] = ids
    collections = reach.get(ResourceType.COLLECTION.value, frozenset())
    collections = collections - document_mode_collections(collections)
    if collections:
        reach[ResourceType.COLLECTION.value] = collections
    else:
        reach.pop(ResourceType.COLLECTION.value, None)
    tables = (
        reach.get(ResourceType.TABLE.value, frozenset())
        | _package_table_ids(reach.get(ResourceType.DATA_PACKAGE.value, frozenset()))
        | _derived_table_ids(collections, frozenset())
    )
    tables = tables - _policied_table_ids(tables)
    if tables:
        reach[ResourceType.TABLE.value] = tables
    else:
        reach.pop(ResourceType.TABLE.value, None)
    return reach


def everyone_tool_ids() -> frozenset[str]:
    from app.auth.access import everyone_tool_group_id
    from src.repositories import tool_registry_repo

    carrier = everyone_tool_group_id()
    if not carrier:
        return frozenset()
    return frozenset(tool_registry_repo().granted_tool_ids_for_groups([carrier]))


def _policied_table_ids(candidates: frozenset[str]) -> frozenset[str]:
    if not candidates:
        return frozenset()
    from src.repositories import table_registry_repo

    return frozenset(
        r["id"] for r in table_registry_repo().list_all() if r.get("id") in candidates and r.get("access_policy_sql")
    )


def document_mode_collections(candidates: frozenset[str]) -> frozenset[str]:
    if not candidates:
        return frozenset()
    from src.repositories import sp_origin_repo, use_pg
    from src.sharepoint_access import read_model

    if not use_pg() or read_model.current() != "document":
        return frozenset()
    return frozenset(row["id"] for row in sp_origin_repo().sharepoint_collections(candidates))


def narrow_to_channel(base: dict[str, frozenset[str]]) -> dict[str, frozenset[str]]:
    everyone = everyone_reach()
    narrowed: dict[str, frozenset[str]] = {}
    for rt_value, ids in base.items():
        allowed = frozenset(ids) & everyone.get(rt_value, frozenset())
        if allowed:
            narrowed[rt_value] = allowed
    return narrowed


def _mentioner_reach(user_id: str) -> dict[str, frozenset[str]]:
    from src.agent_scope_intersection import reach_resolver

    resolve = reach_resolver()
    out: dict[str, frozenset[str]] = {}
    for rt in ResourceType:
        ids = resolve(user_id, rt.value)
        if ids:
            out[rt.value] = ids
    return out


def mentioner_channel_reach(user_ids: list[str]) -> dict[str, frozenset[str]]:
    if len(user_ids) != 1 or not user_ids[0]:
        return {}
    return narrow_to_channel(_mentioner_reach(str(user_ids[0])))


def channel_principal(session: Any, mentioner: dict[str, Any]) -> Any:
    from app.auth.session_principal import AgentPrincipal, ChannelAnswerPrincipal

    mentioner_id = mentioner.get("id")
    if not mentioner_id:
        return None
    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return ChannelAnswerPrincipal(
            session_id=getattr(session, "id", ""),
            participant_user_ids=[str(mentioner_id)],
            participant_emails=[str(mentioner.get("email") or "")],
            intersection=mentioner_channel_reach([str(mentioner_id)]),
        )
    from src.agent_action_policy import is_action_mode_session
    from src.agent_scope_intersection import resolve_caller_authority
    from src.repositories import agents_repo, users_repo

    agent = agents_repo().get_by_id(agent_id, include_managed=True)
    if not agent or agent.get("deleted_at") is not None:
        return None
    owner = users_repo().get_by_id(agent.get("owner_user_id") or "")
    if not owner:
        return None
    return AgentPrincipal(
        session_id=getattr(session, "id", ""),
        agent_id=agent_id,
        owner_user_id=owner["id"],
        owner_email=owner["email"],
        intersection=narrow_to_channel(dict(resolve_caller_authority(agent_id, str(mentioner_id)))),
        caller_user_id=str(mentioner_id),
        caller_email=mentioner.get("email"),
        action_mode=is_action_mode_session(session),
        channel_answer=True,
    )
