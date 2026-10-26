from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.agent_autonomy import autonomous_agent_enabled
from app.api.agents_admin import _load_agent
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_human_credential
from src.audit_helpers import log_safe
from src.repositories import agent_pauses_repo, use_pg

logger = logging.getLogger(__name__)

DISABLED_CODE = "autonomous_agent_disabled"
DEFAULT_AGENT_CODE = "default_agent_not_pausable"

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)


class AgentPauseState(BaseModel):
    agent_id: str
    paused: bool
    paused_at: datetime | None = None
    paused_by_user_id: str | None = None


class PauseAgentResponse(AgentPauseState):
    stopped_runs: int
    stopped_turns: int


class ResumeAgentResponse(AgentPauseState):
    was_paused: bool


def _manageable_agent(agent_id: str, user: dict, conn: Any) -> dict:
    return _load_agent(agent_id, user, conn, require_owner=True, allow_grantee=False)


def _readable_agent(agent_id: str, user: dict, conn: Any) -> dict:
    return _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)


def _signal_stopped(result: dict[str, Any], actor_id: str) -> tuple[int, int]:
    from app.chat import agent_run_cancel

    signalled_runs = 0
    for run in result["runs"]:
        if not (run.get("dispatched_at") and run.get("session_id")):
            continue
        try:
            agent_run_cancel.signal_run(run["session_id"], run.get("turn_id"), run["id"])
            signalled_runs += 1
        except Exception:
            logger.warning("agent pause: signalling run %s failed; the sweep retries it", run["id"], exc_info=True)
    stopped_turns = 0
    for turn in result["chat_turns"]:
        try:
            agent_run_cancel.stop_chat_turn(turn["session_id"], turn["turn_id"], actor_id)
            stopped_turns += 1
        except Exception:
            logger.warning(
                "agent pause: stopping the chat turn %s of %s failed",
                turn["turn_id"],
                turn["session_id"],
                exc_info=True,
            )
    return signalled_runs, stopped_turns


@router.get("/{agent_id}/pause", response_model=AgentPauseState)
def get_agent_pause(
    agent_id: str,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Whether the agent is paused, who paused it and since when. The agent's owner or an admin; anyone else gets `404 agent_not_found`."""
    agent = _readable_agent(agent_id, user, conn)
    row = agent_pauses_repo().get(agent["id"]) if use_pg() else None
    return {
        "agent_id": agent["id"],
        "paused": row is not None,
        "paused_at": row["paused_at"] if row else None,
        "paused_by_user_id": row["paused_by_user_id"] if row else None,
    }


@router.post("/{agent_id}/pause", response_model=PauseAgentResponse)
def pause_agent(
    agent_id: str,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Pause an agent: it then starts no schedule, run, chat turn, delegation or voice call, its queued runs never start and its running runs are stopped. Pausing twice is harmless. The agent's owner only (an admin only for the system agents an admin may manage); anyone else gets `404 agent_not_found` or `403`. `409 autonomous_agent_disabled` while the autonomous agent switch is off, `409 default_agent_not_pausable` for a person's default agent."""
    agent = _manageable_agent(agent_id, user, conn)
    if not autonomous_agent_enabled():
        raise HTTPException(status_code=409, detail={"code": DISABLED_CODE})
    if agent.get("is_default"):
        raise HTTPException(status_code=409, detail={"code": DEFAULT_AGENT_CODE})
    result = agent_pauses_repo().pause(agent["id"], user["id"])
    stopped_runs, stopped_turns = _signal_stopped(result, user["id"])
    log_safe(
        user_id=user["id"],
        action="agent.paused",
        resource=f"agent:{agent['id']}",
        params={
            "agent_id": agent["id"],
            "already_paused": not result["created"],
            "runs_flagged": len(result["runs"]),
            "chat_turns_found": len(result["chat_turns"]),
        },
    )
    state = agent_pauses_repo().get(agent["id"])
    return {
        "agent_id": agent["id"],
        "paused": state is not None,
        "paused_at": state["paused_at"] if state else result["paused_at"],
        "paused_by_user_id": state["paused_by_user_id"] if state else user["id"],
        "stopped_runs": stopped_runs,
        "stopped_turns": stopped_turns,
    }


@router.post("/{agent_id}/resume", response_model=ResumeAgentResponse)
def resume_agent(
    agent_id: str,
    user: dict = Depends(require_human_credential),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict:
    """Resume a paused agent. Schedules that came due while it was paused fire once, runs stopped by the pause stay stopped. Resuming an agent that is not paused is harmless. Works while the autonomous agent switch is off. The agent's owner or an admin only."""
    agent = _manageable_agent(agent_id, user, conn)
    was_paused = bool(agent_pauses_repo().resume(agent["id"]))
    return {
        "agent_id": agent["id"],
        "paused": False,
        "paused_at": None,
        "paused_by_user_id": None,
        "was_paused": was_paused,
    }
