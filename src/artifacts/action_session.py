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


def outcome_of(error: dict | None, cancelled: bool, completion: Any) -> tuple[str, str | None]:
    from src.agent_runs import VERIFIED_COMPLETIONS

    if error is not None:
        return "failed", str(error.get("kind") or "runner_error")
    if cancelled:
        return "cancelled", None
    if completion in VERIFIED_COMPLETIONS:
        return "succeeded", None
    return "unknown", "completion_unverified"


class _SilentSink:
    def __init__(self, manager: Any, session_id: str, run_id: str) -> None:
        self._manager = manager
        self._session_id = session_id
        self._run_id = run_id
        self._error: dict | None = None
        self._cancelled = False
        self._detaching: asyncio.Task | None = None

    async def send_json(self, frame: dict) -> None:
        kind = frame.get("type")
        if kind == "error" and self._error is None:
            self._error = {"kind": frame.get("kind")}
        elif kind == "cancelled":
            self._cancelled = True
        elif kind == "done" and self._detaching is None:
            status, code = outcome_of(self._error, self._cancelled, frame.get("completion"))
            self._detaching = asyncio.create_task(self._finish(status, code))

    async def settled(self) -> None:
        if self._detaching is not None:
            await self._detaching

    async def _finish(self, status: str, code: str | None) -> None:
        from src.artifacts.action_runs import record_outcome

        await asyncio.to_thread(record_outcome, self._run_id, status, error_code=code)
        await self._manager.detach_sink(self._session_id, self)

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
    await manager.attach(session.id, _SilentSink(manager, session.id, run_id), is_primary=True)
    await manager.send_user_message(session.id, task_text, sender_email=reader["email"])
    return ActionSession(session_id=session.id, first_message=task_text)
