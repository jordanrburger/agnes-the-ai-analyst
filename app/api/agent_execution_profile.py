"""Agent execution profile API — ``GET|PUT /api/v1/agents/{agent_id}/execution-profile``.

§E of ``docs/superpowers/specs/2026-09-23-autonomous-coding-agents-design.md``.
The owner narrows how one agent's runs execute — sandbox template, extra
egress hosts (kai engine only), max turns, per-tool timeout, per-run USD
budget — inside the operator's ``agents.execution`` bounds
(``app/agent_execution_policy.py``).

Auth follows the rest of the agent management surface
(``app/api/agents_admin.py::_load_agent``):

- ``GET``: owner or admin, session token or user PAT. A grantee of a shared
  agent 404s — a share conveys *use*, and the profile is the owner's
  configuration (same posture as the memory notebook).
- ``PUT``: owner only, interactive session token (every PAT refused). Raising
  an agent's own turn or spend ceiling is the self-service-authority-widening
  class ``agnes agent scope`` / ``token`` already keep human-witnessed, which
  is also why there is no MCP tool for it.

``PUT`` replaces the whole profile. A body that sets nothing deletes the row —
"no profile" and "an empty profile" are one state, so the engine claim and the
runner env never have to tell them apart.

Postgres-only (A3): on the DuckDB app-state backend both routes answer the
typed ``501 requires_postgres_backend`` (the repository factory raises and the
app-wide handler translates).
"""

from __future__ import annotations

import logging
from typing import Any

import duckdb
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt

from app.agent_execution_policy import (
    PROFILE_FIELDS,
    ProfileValidationError,
    effective_profile,
    get_execution_policy,
    is_empty,
    validate_profile,
)
from app.api.agents_admin import _load_agent
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import _get_db, require_session_or_user_pat, require_session_token
from app.auth.human_witnessed import deny_non_human
from src.audit_helpers import log_safe
from src.repositories import agent_execution_profiles_repo

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/agents",
    tags=["agents"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)

_AUDIT_ACTION = "agent.execution_profile.update"


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


class ExecutionProfileBody(BaseModel):
    """PUT body. Every field optional; an omitted field is unset (PUT replaces)."""

    model_config = ConfigDict(extra="forbid")

    sandbox_template: str | None = Field(
        default=None, description="A name from agents.execution.allowed_templates; null = the default image."
    )
    egress_allow: list[str] = Field(
        default_factory=list,
        description="Extra egress hostnames (kai engine only); each must match agents.execution.allowed_egress_hosts.",
    )
    max_turns: StrictInt | None = Field(default=None, description="Agent-loop turn cap per message.")
    tool_timeout_s: StrictInt | None = Field(default=None, description="Per-tool-call timeout, seconds.")
    run_budget_usd: StrictFloat | None = Field(
        default=None, description="Per-run (chat session) USD cap enforced at the LLM broker."
    )
    max_run_minutes: StrictInt | None = Field(
        default=None,
        description="How long one agent API, schedule or trigger run may take, in minutes, up to "
        "agents.execution.max_run_minutes_ceiling; null = the instance default. Applies only while the scout_runtime switch is on.",
    )


class StoredExecutionProfile(BaseModel):
    """What the owner saved (``agent_execution_profiles``)."""

    sandbox_template: str | None = None
    egress_allow: list[str] = Field(default_factory=list)
    max_turns: int | None = None
    tool_timeout_s: int | None = None
    run_budget_usd: float | None = None
    max_run_minutes: int | None = None
    updated_by: str | None = None
    updated_at: str | None = None


class EffectiveExecutionProfile(BaseModel):
    """The stored profile clamped to the CURRENT policy."""

    sandbox_template: str | None = None
    egress_allow: list[str] = Field(default_factory=list)
    max_turns: int | None = None
    tool_timeout_s: int | None = None
    run_budget_usd: float | None = None
    max_run_minutes: int | None = None


class ExecutionPolicyOut(BaseModel):
    allowed_templates: list[str]
    allowed_egress_hosts: list[str]
    egress_warnings: list[str] = []
    max_turns_ceiling: int
    tool_timeout_s_ceiling: int
    run_budget_usd_ceiling: float
    max_run_minutes_ceiling: int


class BudgetStopsOut(BaseModel):
    days: int
    count: int


class ExecutionProfileResponse(BaseModel):
    agent_id: str
    profile: StoredExecutionProfile | None
    effective: EffectiveExecutionProfile | None
    policy: ExecutionPolicyOut
    answer_max_usd: float | None = Field(
        default=None, description="The most one answer of the agent's model can cost, in USD."
    )
    budget_stops: BudgetStopsOut | None = Field(
        default=None, description="How many of the agent's runs stopped at a budget in the last `days` days."
    )


BUDGET_STOPS_DAYS = 7


def _answer_max_usd(agent_id: str) -> float:
    from src.llm_pricing import answer_model, largest_answer_usd
    from src.repositories import agents_repo

    agent = agents_repo().get_by_id(agent_id, include_managed=True) or {}
    return largest_answer_usd(answer_model(agent.get("model")))


def _budget_stops(agent_id: str) -> dict[str, int]:
    from datetime import UTC, datetime, timedelta

    from src.repositories import agent_runs_repo

    since = datetime.now(UTC) - timedelta(days=BUDGET_STOPS_DAYS)
    return {"days": BUDGET_STOPS_DAYS, "count": agent_runs_repo().count_budget_stops_since(agent_id, since)}


def _stored(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {k: row.get(k) for k in (*PROFILE_FIELDS, "updated_by", "updated_at")}


def _response(agent_id: str, row: dict[str, Any] | None) -> dict[str, Any]:
    policy = get_execution_policy()
    return {
        "agent_id": agent_id,
        # What the owner saved.
        "profile": _stored(row),
        # What a run gets today — the stored profile clamped to the CURRENT
        # policy (an operator may have lowered a ceiling since it was saved).
        "effective": effective_profile(row, policy),
        # The bounds, so a UI/CLI can show them next to each field.
        "policy": policy.to_dict(),
        "answer_max_usd": _answer_max_usd(agent_id),
        "budget_stops": _budget_stops(agent_id),
    }


@router.get("/{agent_id}/execution-profile", response_model=ExecutionProfileResponse)
def get_execution_profile(
    agent_id: str,
    request: Request,
    # A stack-surface PAT qualifies: this is the caller's own agent
    # configuration (same class as schedule cadence), not a data read.
    user: dict = Depends(require_session_or_user_pat(allow_stack_surface=True)),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict[str, Any]:
    deny_non_human(user, request, what="The execution profile")
    _load_agent(agent_id, user, conn, require_owner=False, allow_grantee=False)
    row = agent_execution_profiles_repo().get(agent_id)
    return _response(agent_id, row)


@router.put("/{agent_id}/execution-profile", response_model=ExecutionProfileResponse)
def put_execution_profile(
    agent_id: str,
    request: Request,
    payload: ExecutionProfileBody,
    user: dict = Depends(require_session_token),
    conn: duckdb.DuckDBPyConnection = Depends(_get_db),
) -> dict[str, Any]:
    deny_non_human(user, request, what="The execution profile")
    _load_agent(agent_id, user, conn, require_owner=True)
    return _response(agent_id, save_execution_profile(agent_id, payload.model_dump(), str(user["id"])))


def save_execution_profile(agent_id: str, payload: dict[str, Any], actor_id: str) -> dict[str, Any] | None:
    repo = agent_execution_profiles_repo()
    try:
        profile = validate_profile(payload, get_execution_policy())
    except ProfileValidationError as exc:
        raise _err(422, exc.code, exc.message) from None

    before = _stored(repo.get(agent_id))
    if is_empty(profile):
        repo.delete(agent_id)
        row = None
    else:
        row = repo.upsert(agent_id, **profile, updated_by=actor_id)

    log_safe(
        user_id=actor_id,
        action=_AUDIT_ACTION,
        resource=f"agent:{agent_id}",
        params={**profile, "cleared": row is None},
        params_before={k: before.get(k) for k in PROFILE_FIELDS} if before else None,
    )
    return row
