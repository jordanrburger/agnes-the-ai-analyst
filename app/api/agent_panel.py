from __future__ import annotations

from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agents_model import is_admin_manageable_system_agent, may_manage_agent
from app.api.agents_admin import AgentReachResponse, _load_agent
from app.api.agents_builder_shared import _granted_agent_ids
from app.auth.access import require_admin, require_agent_profiles_enabled, unrestricted_admin_reaches
from app.auth.admin_gate import person_is_admin
from app.auth.dependencies import _get_db, get_current_user, require_person_credential, require_session_token
from app.auth.elevation import admin_reach
from app.auth.super_admin import admin_reaches_item
from app.services.agent_recipient_reach import build_recipient_reach
from src import agent_admin_tools
from src.personal_agent.provisioning import is_personal_agent
from src.rbac import _credential_surface
from src.repositories import RequiresPostgresBackend, chat_channel_repo, use_pg
from src.request_memo import request_memo_scope
from src.standing_instructions import settings as standing_settings

DISABLED_CODE = "agent_panel_disabled"


def require_agent_panel_enabled(user: Any = Depends(get_current_user)) -> None:
    from app.switches import switch_value

    if not bool(switch_value("agent_panel")):
        raise HTTPException(status_code=404, detail={"code": DISABLED_CODE})


router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_agent_panel_enabled)],
)

PanelTab = Literal["about", "schedules", "instructions"]


class PanelChannel(BaseModel):
    id: str
    name: str


class PanelAdminTools(BaseModel):
    enabled: bool = Field(description="Admin tools are on in the caller's conversations with this agent.")
    available: bool = Field(description="The agent can have admin tools: the caller owns it and it is not narrowed.")
    reason: str | None = Field(default=None, description="Why the agent cannot have admin tools, when it cannot.")


class AgentAdminToolsRequest(BaseModel):
    enabled: bool


class AgentAdminToolsResponse(BaseModel):
    agent_id: str
    enabled: bool


class AgentPanelOut(BaseModel):
    agent_id: str
    slug: str
    name: str
    kind: Literal["default", "personal", "built", "system"]
    relation: Literal["owner", "recipient", "admin"]
    role: str | None = None
    description: str | None = None
    owner_name: str | None = None
    can_manage: bool
    builder_path: str | None = None
    personal_settings_path: str | None = None
    reach: AgentReachResponse | None = None
    channels: list[PanelChannel]
    other_channel_count: int
    tabs: list[PanelTab]
    admin_tools: PanelAdminTools | None = Field(
        default=None,
        description=(
            "Only for an admin looking at their own agent: whether admin tools are on in their conversations with it, "
            "and why the agent cannot have them when it is narrowed."
        ),
    )


def _admin_tools(agent: dict[str, Any], user_id: str) -> PanelAdminTools | None:
    availability = agent_admin_tools.availability(agent, user_id)
    if availability == "not_owner" or not person_is_admin(user_id):
        return None
    if availability != "available":
        return PanelAdminTools(
            enabled=False, available=False, reason=agent_admin_tools.UNAVAILABLE_REASON[availability]
        )
    return PanelAdminTools(enabled=agent_admin_tools.chosen(user_id, agent), available=True)


def _kind(agent: dict[str, Any]) -> Literal["default", "personal", "built", "system"]:
    if agent.get("is_default"):
        return "default"
    if is_personal_agent(agent["id"]):
        return "personal"
    if is_admin_manageable_system_agent(agent):
        return "system"
    return "built"


def _relation(agent: dict[str, Any], user_id: str, is_admin: bool) -> Literal["owner", "recipient", "admin"]:
    if agent["owner_user_id"] == user_id:
        return "owner"
    if is_admin and agent["id"] not in _granted_agent_ids(user_id):
        return "admin"
    return "recipient"


def _owner_channels(agent_id: str, user_id: str) -> tuple[list[dict], int]:
    from src.chat_channels.config import channels_enabled

    if not channels_enabled():
        return [], 0
    try:
        repo = chat_channel_repo()
        mine = repo.list_channels_for_agent_member(agent_id, user_id)
        total = len(repo.list_channels_for_agent(agent_id))
    except RequiresPostgresBackend:
        return [], 0
    return [{"id": c["id"], "name": c["name"]} for c in mine], max(total - len(mine), 0)


def panel_tabs(relation: str, kind: str) -> list[PanelTab]:
    tabs: list[PanelTab] = ["about"]
    if relation == "owner" and kind != "default":
        tabs.append("schedules")
    if relation in ("owner", "recipient") and kind != "default" and standing_settings.enabled() and use_pg():
        tabs.append("instructions")
    return tabs


@router.get("/{agent_id}/panel", response_model=AgentPanelOut, dependencies=[Depends(request_memo_scope)])
def get_agent_panel(
    agent_id: str,
    user: dict = Depends(require_person_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """What the agent panel shows for this agent, scoped to the caller's relationship to it. The owner gets the management links and the names of the team channels they belong to with the agent. Someone the agent is shared with gets its details and reach only. An admin gets the same inspection rights as everywhere else. Anyone else, a channel-only member included, gets `404 agent_not_found`."""
    agent = _load_agent(agent_id, user, conn, require_owner=False)
    uid = user["id"]
    is_admin = admin_reach(uid, conn) and admin_reaches_item(agent["owner_user_id"], uid, conn)
    relation = _relation(agent, uid, is_admin)
    kind = _kind(agent)
    owner = relation == "owner"
    reach = None
    owner_name = None
    if kind != "default":
        reach = build_recipient_reach(
            agent,
            caller_id=uid,
            caller_is_admin=unrestricted_admin_reaches(user, agent["owner_user_id"], conn),
            caller_surface=_credential_surface(user),
        )
        owner_name = reach.get("owner_name")
    channels, other = _owner_channels(agent["id"], uid) if owner and kind != "default" else ([], 0)
    can_manage = may_manage_agent(agent, uid=uid, is_admin=is_admin) and kind != "default"
    return {
        "agent_id": agent["id"],
        "slug": agent["slug"],
        "name": agent["name"],
        "kind": kind,
        "relation": relation,
        "role": agent.get("role"),
        "description": agent.get("description"),
        "owner_name": owner_name,
        "can_manage": can_manage,
        "builder_path": f"/agents/build?open={agent['id']}" if can_manage else None,
        "personal_settings_path": "/me/personal-agent" if owner and kind == "personal" else None,
        "reach": reach,
        "channels": channels,
        "other_channel_count": other,
        "tabs": panel_tabs(relation, kind),
        "admin_tools": _admin_tools(agent, uid),
    }


@router.put(
    "/{agent_id}/admin-tools",
    response_model=AgentAdminToolsResponse,
    dependencies=[Depends(require_session_token)],
)
def set_agent_admin_tools(
    agent_id: str,
    payload: AgentAdminToolsRequest,
    user: dict = Depends(require_admin),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> AgentAdminToolsResponse:
    """Turn admin tools on or off in the calling admin's own conversations with one of their agents.

    Changes only the caller's conversations with this agent; other admins who talk to it keep their own choice. Only an
    agent the caller owns that is not narrowed can have admin tools (400 `admin_tools_unavailable`). Browser session
    only: a chat, agent or personal token is refused, so an agent cannot give itself admin tools. Needs a
    Postgres-backed instance (501 otherwise). A conversation that is open gets the change with the next message.
    """
    if not use_pg():
        raise HTTPException(
            status_code=501,
            detail={"code": "admin_tools_unavailable", "message": "Admin tools for agents need a Postgres-backed instance"},
        )
    agent = _load_agent(agent_id, user, conn, require_owner=False)
    availability = agent_admin_tools.availability(agent, user["id"])
    if availability != "available":
        raise HTTPException(
            status_code=400,
            detail={"code": "admin_tools_unavailable", "message": agent_admin_tools.UNAVAILABLE_REASON[availability]},
        )
    from src.repositories import user_preferences_repo

    enabled = user_preferences_repo().set_agent_admin_tools(user["id"], agent["id"], payload.enabled)
    return AgentAdminToolsResponse(agent_id=agent["id"], enabled=enabled)
