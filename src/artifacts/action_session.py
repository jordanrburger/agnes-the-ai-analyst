from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ACTION_SESSION_TITLE_MAX = 120


@dataclass(frozen=True)
class ActionSession:
    session_id: str
    first_message: str


async def start_action_session(
    manager: Any,
    *,
    agent_id: str,
    reader: dict,
    task_text: str,
    frozen_inputs: list[dict[str, Any]],
    run_id: str,
    title: str,
    origin: str | None = None,
) -> ActionSession:
    from app.chat.types import Surface

    session = await manager.create_session(
        user_email=reader["email"],
        surface=Surface.WEB,
        title=title[:ACTION_SESSION_TITLE_MAX],
        agent_id=agent_id,
        origin=origin,
    )
    return ActionSession(session_id=session.id, first_message=task_text)
