from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

HUMAN_CHAT_ORIGINS = (None, "session")
_TERMS = ("schedule", "prompt", "enabled", "timezone")


def reports_in_chat(agent: dict[str, Any] | None) -> bool:
    from app.chat import copilot_background_runs
    from src.repositories import use_pg

    if not (agent and agent.get("is_default") and use_pg()):
        return False
    return copilot_background_runs.enabled() or _bound(agent)


def _bound(agent: dict[str, Any]) -> bool:
    from src.chief_of_staff.provisioning import is_chief_of_staff

    return is_chief_of_staff(agent)


def _own_chat(agent: dict[str, Any], session_id: str | None, owner_email: str | None = None) -> bool:
    from src.repositories import chat_session_repo

    session = chat_session_repo().get_session(session_id) if session_id else None
    return bool(
        session is not None
        and str(session.agent_id or "") == str(agent["id"])
        and getattr(session, "origin", None) in HUMAN_CHAT_ORIGINS
        and (owner_email is None or session.user_email.lower() == owner_email.lower())
    )


def home_schedules(agent: dict[str, Any], session_id: str | None, schedule_ids: Iterable[str]) -> None:
    from src.repositories import agent_schedules_repo

    if not reports_in_chat(agent) or not _own_chat(agent, session_id):
        return
    repo = agent_schedules_repo()
    for schedule_id in schedule_ids:
        try:
            repo.set_home_session(schedule_id, str(session_id))
        except Exception:
            logger.warning("schedule %s: could not remember its chat %s", schedule_id, session_id, exc_info=True)


def home_changed_schedules(
    agent: dict[str, Any], session_id: str | None, before: list[dict[str, Any]], items: list[dict[str, Any]]
) -> None:
    from src.repositories import agent_schedules_repo

    if not session_id or not reports_in_chat(agent):
        return
    held = {row["name"]: row for row in before}
    changed = {
        item["name"]
        for item in items
        if item["name"] not in held
        or any(item.get(key) != held[item["name"]].get(key) for key in _TERMS if key in item)
    }
    if not changed:
        return
    rows = agent_schedules_repo().list_for_agent(str(agent["id"]))
    home_schedules(agent, session_id, [row["id"] for row in rows if row["name"] in changed])


def home_for_run(schedule: dict[str, Any], agent: dict[str, Any], owner: dict[str, Any]) -> str | None:
    if not reports_in_chat(agent):
        return None
    home = schedule.get("home_session_id")
    if home and _own_chat(agent, home, owner["email"]):
        return str(home)
    if _bound(agent):
        from src.personal_agent.conversation import resolve_main

        main = resolve_main(str(owner["id"]))
        if main and _own_chat(agent, main, owner["email"]):
            return main
    try:
        return _new_home(schedule, agent, owner)
    except Exception:
        logger.warning("schedule %s: could not open a chat for its runs", schedule.get("id"), exc_info=True)
        return None


def _new_home(schedule: dict[str, Any], agent: dict[str, Any], owner: dict[str, Any]) -> str:
    from app.chat.types import Surface
    from src.repositories import agent_schedules_repo, chat_message_repo, chat_session_repo

    session = chat_session_repo().create_session(
        user_email=owner["email"],
        surface=Surface.WEB,
        agent_id=str(agent["id"]),
        title=schedule["name"],
        origin="session",
    )
    chat_message_repo().append_message(
        session_id=session.id,
        role="assistant",
        content=f"The runs of your schedule “{schedule['name']}” show up in this chat.",
        client_msg_id=f"schedule-home-{schedule['id']}-{session.id}",
    )
    agent_schedules_repo().set_home_session(str(schedule["id"]), session.id)
    return session.id
