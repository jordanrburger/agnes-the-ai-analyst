from __future__ import annotations

import logging
from typing import Any, Literal

logger = logging.getLogger(__name__)

Availability = Literal["available", "narrowed", "not_owner"]

UNAVAILABLE_REASON: dict[str, str] = {
    "narrowed": (
        "Only an agent with access to all your data, connections, memory and plugins can have admin tools. "
        "This one is limited to what it was given."
    ),
    "not_owner": "Only the agent's owner can have admin tools in their conversations with it.",
}


def availability(agent: dict[str, Any], user_id: str) -> Availability:
    if str(agent.get("owner_user_id") or "") != str(user_id):
        return "not_owner"
    from src.agent_scope_intersection import agent_is_passthrough

    if not agent_is_passthrough(agent):
        return "narrowed"
    return "available"


def default_enabled(agent: dict[str, Any]) -> bool:
    return bool(agent.get("is_default"))


def chosen(user_id: str, agent: dict[str, Any]) -> bool:
    from src.repositories import use_pg, user_preferences_repo

    if not use_pg():
        return default_enabled(agent)
    stored = user_preferences_repo().get_agent_admin_tools(str(user_id), str(agent["id"]))
    return default_enabled(agent) if stored is None else stored


def enabled_for(user_id: str, agent: dict[str, Any]) -> bool:
    return availability(agent, user_id) == "available" and chosen(user_id, agent)


def default_agent_chosen(user_id: str) -> bool:
    from src.repositories import use_pg, user_preferences_repo

    if not use_pg():
        return True
    stored = user_preferences_repo().get_default_agent_admin_tools(str(user_id))
    return True if stored is None else stored


def session_allows(user_id: str, agent: dict[str, Any] | None) -> bool:
    if agent is None:
        return default_agent_chosen(user_id)
    return enabled_for(user_id, agent)


def session_agent_allows(session: Any, user_id: str) -> bool:
    from src.repositories import agents_repo

    agent_id = getattr(session, "agent_id", None)
    if not agent_id:
        return default_agent_chosen(user_id)
    agent = agents_repo().get_by_id(agent_id)
    if agent is None or agent.get("deleted_at") is not None:
        return False
    return enabled_for(user_id, agent)


SessionAdminTools = Literal["on", "read_only", "instance_off", "off", "unavailable", "none"]


def _effective_on() -> SessionAdminTools:
    from app.auth.admin_gate import chat_admin_writes_on
    from app.switches import switch_value

    if not switch_value("chat_broker_admin_reads"):
        return "instance_off"
    return "on" if chat_admin_writes_on() else "read_only"


def session_admin_tools(session: Any) -> SessionAdminTools:
    from app.auth.admin_gate import own_web_chat, person_is_admin
    from src.repositories import users_repo

    if session is None:
        return "none"
    person = users_repo().get_by_email(session.user_email)
    if person is None:
        return "none"
    user_id = str(person["id"])
    own, agent = own_web_chat(str(session.id), user_id)
    if not own or not person_is_admin(user_id):
        return "none"
    if agent is not None and availability(agent, user_id) != "available":
        return "unavailable"
    if not session_allows(user_id, agent):
        return "off"
    return _effective_on()


def session_admin_tools_safe(session: Any) -> SessionAdminTools:
    try:
        return session_admin_tools(session)
    except Exception:
        logger.warning("admin tools state unavailable for session %s", getattr(session, "id", None), exc_info=True)
        return "none"


_NOTES: dict[str, str] = {
    "on": (
        "Your person is an admin and admin tools are on in their conversations with you: you can read "
        "and change what needs admin rights (people and accounts, groups and grants, instance settings, "
        "background jobs, telemetry and the like) with their admin rights, through the admin tools you find "
        "with tool search. Some changes wait for your person to approve them on a card in this conversation. "
        "If they turn admin tools off in your agent panel, you no longer have them from their next message."
    ),
    "read_only": (
        "Your person is an admin and admin tools are on in their conversations with you, but this instance lets a "
        "conversation only read with admin rights: you can read what needs admin rights (people and accounts, groups "
        "and grants, instance settings, background jobs, telemetry and the like) through the admin tools you find "
        "with tool search, but you cannot change any of it. When they ask for an admin change, tell them to make it "
        "in the web app."
    ),
    "instance_off": (
        "Your person is an admin, but this instance does not let conversations use admin rights, so you cannot read "
        "or change what needs admin rights. When they ask for something like that, tell them to do it in the web "
        "app, and that an administrator controls this in the server settings."
    ),
    "off": (
        "Your person is an admin, but admin tools are off in their conversations with you, so you cannot read or "
        "change what needs admin rights (people and accounts, groups and grants, instance settings, background "
        "jobs, telemetry and the like). When they ask for something like that, do not try another way: tell them "
        "you don't have admin tools turned on, and that they can turn on Admin tools in your agent panel, beside "
        "this conversation. You will have them from their next message."
    ),
    "unavailable": (
        "Your person is an admin, but you cannot have admin tools: only an agent they own that has access to all "
        "their data, connections, memory and plugins can. When they ask for something that needs admin rights, "
        "tell them so, and that they can ask their default agent, or another agent of theirs that is not limited, "
        "after turning on Admin tools in that agent's panel."
    ),
}


def admin_tools_turn_note(state: str) -> str:
    text = _NOTES.get(state)
    if not text:
        return ""
    return "[Admin tools. This replaces anything you were told about admin tools earlier.]\n" + text + "\n"
