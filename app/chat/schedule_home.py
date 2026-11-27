from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)


def reports_in_chat(agent: dict[str, Any] | None) -> bool:
    from app.chat import copilot_background_runs
    from src.repositories import use_pg

    return bool(agent and agent.get("is_default") and use_pg() and copilot_background_runs.enabled())


def home_schedules(agent: dict[str, Any], session_id: str | None, schedule_ids: Iterable[str]) -> None:
    from src.repositories import agent_schedules_repo, chat_session_repo

    if not session_id or not reports_in_chat(agent):
        return
    session = chat_session_repo().get_session(session_id)
    if session is None or str(session.agent_id or "") != str(agent["id"]):
        return
    repo = agent_schedules_repo()
    for schedule_id in schedule_ids:
        try:
            repo.set_home_session(schedule_id, session_id)
        except Exception:
            logger.warning("schedule %s: could not remember its chat %s", schedule_id, session_id, exc_info=True)


_TERMS = ("schedule", "prompt", "enabled", "timezone")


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


def homed_schedule_ids(agent: dict[str, Any], session_id: str) -> set[str]:
    from src.repositories import agent_schedules_repo

    if not reports_in_chat(agent):
        return set()
    return {str(row["id"]) for row in agent_schedules_repo().list_homed_in(str(agent["id"]), session_id)}
