from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import httpx

from scripts.eval.arms import ChatSurface


@dataclass(frozen=True)
class Notebook:
    text: str
    active_notes: int
    delivered_notes: int
    shadowed_notes: int
    delivered_chars: int


class AgnesInstance:
    def __init__(self, base_url: str, token: str, *, agent_slug: str = "default") -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.agent_slug = agent_slug
        self.surface = ChatSurface(self.base_url, agent_slug)

    def _get(self, path: str, **params: Any) -> Any:
        response = httpx.get(
            f"{self.base_url}{path}",
            params=params,
            headers={"Authorization": f"Bearer {self.token}"},
            timeout=30.0,
        )
        response.raise_for_status()
        return response.json()

    def default_agent(self) -> dict[str, Any]:
        agents = self._get("/api/v1/agents", include_default="true").get("data") or []
        for agent in agents:
            if agent.get("is_default"):
                return agent
        raise RuntimeError("the bench user has no default agent; create a chat session once to provision it")

    def relay(self, prompt: str, *, timeout_s: float) -> dict[str, Any]:
        started = time.monotonic()
        result = self.surface.ask(prompt, token=self.token, timeout_s=timeout_s)
        result["seconds"] = round(time.monotonic() - started, 1)
        result["session_id"] = ChatSurface._session_id(result)
        return result


def read_notebook(agent_id: str) -> Notebook:
    from app.api.kai import _active_notes_in_budget
    from app.chat.agent_profile import _MEMORY_BUDGET_CHARS, select_in_budget
    from app.chat.user_memory_rules import render_user_memory_rules
    from src.repositories import agent_memories_repo

    active = agent_memories_repo().list_active(agent_id)
    delivered = _active_notes_in_budget(agent_id, None)
    _in_budget, shadowed = select_in_budget(active, _MEMORY_BUDGET_CHARS)
    return Notebook(
        text=render_user_memory_rules(delivered),
        active_notes=len(active),
        delivered_notes=len(delivered),
        shadowed_notes=len(shadowed),
        delivered_chars=sum(len(str(note.get("content") or "")) for note in delivered),
    )
