from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.api.agent_schedules import _load_agent_by_slug
from app.api.computers import (
    ComputerOut,
    _mapped,
    _out,
    _view_path,
    release_idle_conversations,
    require_computers_enabled,
    with_browser_ready,
)
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import require_session_or_user_pat
from src.computers import service
from src.computers.service import ComputerSource

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["computers"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(require_computers_enabled)],
)

_caller = require_session_or_user_pat(allow_stack_surface=True)


class AgentComputerOut(BaseModel):
    computer: ComputerOut | None
    source: ComputerSource
    view_path: str | None


def _answer(row: dict | None, source: ComputerSource, ready: bool | None, checked: bool = False) -> AgentComputerOut:
    if row is None:
        return AgentComputerOut(computer=None, source=source, view_path=None)
    out = _out(row, ready=ready)
    if checked:
        with_browser_ready(out, row)
    return AgentComputerOut(computer=out, source=source, view_path=_view_path(row["id"]))


@router.get("/{slug}/computer", response_model=AgentComputerOut)
def get_agent_computer(slug: str, user: dict = Depends(_caller)) -> AgentComputerOut:
    """The computer an agent you own works on, and why: `own` (its own computer), `shared` (a computer other agents of yours work on too), `owner_default` (no computer assigned; it works on your "My computer", which agents share by default) or `none`. `computer` is null when there is none yet. `404 agent_not_found` for an agent you do not own, `404 computers_disabled` while the `computers` switch is off."""
    agent = _load_agent_by_slug(slug, user)
    row, source = service.agent_computer(agent, user["id"])
    if row is None:
        return _answer(None, source, None)
    try:
        with _mapped():
            live = service.status(row)
    except HTTPException as exc:
        if exc.status_code < 500:
            raise
        return _answer(row, source, None)
    return _answer(live, source, bool(live.get("ready")), checked=True)


@router.post("/{slug}/computer/start", response_model=AgentComputerOut)
def start_agent_computer(slug: str, user: dict = Depends(_caller)) -> AgentComputerOut:
    """Start the computer an agent you own works on: its assigned computer, or your "My computer" (created when you have none). `409 computer_capacity` when the server already runs as many computers as `computers.max_running` allows; runner trouble answers `503 computers_runner_unavailable` or `502 computers_runner_error`. Audited as `computer.start`."""
    agent = _load_agent_by_slug(slug, user)
    with _mapped():
        computer = service.ensure_agent_computer(agent, user["id"])
        started = service.start(computer)
    return _answer(started, service.agent_computer(agent, user["id"])[1], False)


@router.post("/{slug}/computer/hibernate", response_model=AgentComputerOut)
async def hibernate_agent_computer(slug: str, user: dict = Depends(_caller)) -> AgentComputerOut:
    """Hibernate the computer an agent you own works on, keeping its files. `404 computer_not_found` when it has none, `409 computer_busy` while sessions run on it. Audited as `computer.hibernate`."""
    agent = await asyncio.to_thread(_load_agent_by_slug, slug, user)
    computer, source = await asyncio.to_thread(service.agent_computer, agent, user["id"])
    if computer is None:
        raise HTTPException(status_code=404, detail="computer_not_found")
    await release_idle_conversations(computer["id"])
    with _mapped():
        stopped = await asyncio.to_thread(service.hibernate, computer)
    return await asyncio.to_thread(_answer, stopped, source, False)
