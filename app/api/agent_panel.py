from __future__ import annotations

from typing import Any, Literal

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.agents_model import is_admin_manageable_system_agent, may_manage_agent
from app.api.agents_admin import AgentReachResponse, _load_agent
from app.api.agents_builder_shared import _granted_agent_ids
from app.auth.access import require_agent_profiles_enabled, unrestricted_admin_reaches
from app.auth.dependencies import _get_db, get_current_user, require_person_credential
from app.auth.elevation import admin_reach
from app.auth.super_admin import admin_reaches_item
from app.services.agent_recipient_reach import build_recipient_reach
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


def _is_chief_of_staff(agent: dict) -> bool:
    from src.chief_of_staff.provisioning import is_chief_of_staff

    return is_chief_of_staff(agent)


def panel_tabs(relation: str, kind: str, chief_of_staff: bool = False) -> list[PanelTab]:
    tabs: list[PanelTab] = ["about"]
    if relation == "owner" and (kind != "default" or chief_of_staff):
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
        "builder_path": f"/agents/build?open={agent['id']}" if can_manage and not _builder_retired() else None,
        "personal_settings_path": "/me/artifact-updates" if owner and kind == "personal" else None,
        "reach": reach,
        "channels": channels,
        "other_channel_count": other,
        "tabs": panel_tabs(relation, kind, _is_chief_of_staff(agent)),
    }


def _builder_retired() -> bool:
    from app.instance_config import get_agent_builder_retired

    return get_agent_builder_retired()
