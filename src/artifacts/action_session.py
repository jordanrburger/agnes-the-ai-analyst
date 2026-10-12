from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

ACTION_SESSION_TITLE_MAX = 120


@dataclass(frozen=True)
class ActionSession:
    session_id: str
    first_message: str


class _SilentSink:
    def __init__(self, manager: Any, session_id: str) -> None:
        self._manager = manager
        self._session_id = session_id
        self._detaching: asyncio.Task | None = None

    async def send_json(self, frame: dict) -> None:
        if frame.get("type") == "done" and self._detaching is None:
            self._detaching = asyncio.create_task(self._manager.detach_sink(self._session_id, self))

    async def close(self) -> None:
        return None


def action_mode_available(agent_id: str) -> bool:
    from src.artifacts.actions import template_policy_digest

    return bool(template_policy_digest(agent_id))


async def start_action_session(
    manager: Any,
    *,
    agent_id: str,
    reader: dict,
    task_text: str,
    frozen_inputs: list[dict[str, Any]],
    run_id: str,
    title: str,
    on_created: Callable[[str], Awaitable[None]],
    origin: str | None = None,
) -> ActionSession:
    session = await manager.create_action_session(
        user_email=reader["email"], agent_id=agent_id, title=title[:ACTION_SESSION_TITLE_MAX]
    )
    await on_created(session.id)
    await manager.attach(session.id, _SilentSink(manager, session.id), is_primary=True)
    await manager.send_user_message(session.id, task_text, sender_email=reader["email"])
    return ActionSession(session_id=session.id, first_message=task_text)
