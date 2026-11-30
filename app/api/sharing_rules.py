from __future__ import annotations

import logging
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app.api.agent_topics import require_posting_session, require_reporting_session
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import get_current_user, require_human_credential
from src.agent_tasks.commands import TaskRefusal
from src.sharing_rules import service

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1",
    tags=["sharing-rules"],
    dependencies=[Depends(require_agent_profiles_enabled)],
)


def _refuse(exc: TaskRefusal) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code})


class ConsultAgentOut(BaseModel):
    id: str
    slug: str | None = None
    name: str | None = None


class PolicyOut(BaseModel):
    configured: bool
    answers: bool
    approval: Literal["always", "when_needed"] | None = None
    agent_id: str | None = None
    agent_slug: str | None = None
    agent_name: str | None = None
    accept_from: Literal["everyone", "listed"] | None = None
    allowed_emails: list[str] = []
    consult_agents: list[ConsultAgentOut] = []
    rules: str = ""
    updated_at: str | None = None


class ExchangePolicyBody(BaseModel):
    agent: str | None = Field(default=None, max_length=200)
    approval: Literal["always", "when_needed"] | None = None
    accept_from: Literal["everyone", "listed"] | None = None
    allowed_emails: list[str] | None = Field(default=None, max_length=200)
    consult_agents: list[str] | None = Field(default=None, max_length=50)
    rules: str | None = Field(default=None, max_length=8000)


class OwnPolicyBody(BaseModel):
    answers: bool | None = None
    approval: Literal["always", "when_needed"] | None = None
    accept_from: Literal["everyone", "listed"] | None = None
    allowed_emails: list[str] | None = Field(default=None, max_length=200)
    consult_agents: list[str] | None = Field(default=None, max_length=50)
    rules: str | None = Field(default=None, max_length=8000)


class ColleagueOut(BaseModel):
    name: str
    email: str
    can_be_asked: bool


class ColleagueListOut(BaseModel):
    data: list[ColleagueOut]


@router.get("/me/agent-exchange-policy", response_model=PolicyOut)
def get_my_policy(user: dict = Depends(require_human_credential)) -> dict:
    """Whether other people's agents may ask one of your agents, and on which terms: the answering agent, who may ask (`everyone` on the instance or `listed` emails), which of your other agents it may consult (empty means all of them) and your Sharing Rules. `configured: false` means no other person's agent can ask you."""
    return service.policy_view(str(user["id"]))


@router.put("/me/agent-exchange-policy", response_model=PolicyOut)
def put_my_policy(body: ExchangePolicyBody, user: dict = Depends(require_human_credential)) -> dict:
    """Let other people's agents ask one of your agents, or change the terms. `agent` is the slug or id of your agent that answers (required the first time), `accept_from` is `everyone` or `listed` with `allowed_emails`, `consult_agents` lists your agents it may consult while preparing an answer (empty means all of yours), `rules` are your Sharing Rules: what it may share and what never. `approval` is `when_needed` (your own opt-in: your agent answers by itself and asks you only when it does not know, the answer would commit you, or you must decide) or `always` (the default: every answer waits for your ok). Fields left out keep their value. `422 agent_not_yours|invalid_accept_from|invalid_approval|rules_too_long`."""
    try:
        return service.set_policy(
            owner_user_id=str(user["id"]),
            actor_user_id=str(user["id"]),
            agent_ref=body.agent,
            accept_from=body.accept_from,
            allowed_emails=body.allowed_emails,
            consult_agents=body.consult_agents,
            rules=body.rules,
            approval=body.approval,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.delete("/me/agent-exchange-policy", status_code=204)
def delete_my_policy(user: dict = Depends(require_human_credential)) -> Response:
    """Stop other people's agents from asking your agents. Questions already asked keep their state."""
    service.clear_policy(str(user["id"]), str(user["id"]))
    return Response(status_code=204)


@router.get("/own-sharing-rules", response_model=PolicyOut)
def get_own_sharing_rules(principal: tuple[str, str, str] = Depends(require_reporting_session)) -> dict:
    """The calling agent's view of its owner's consent and Sharing Rules for questions from other people's agents. Only a session of the agent's owner (`403 exchange_owner_only`, `409 exchange_requires_agent_session`)."""
    session_id, caller_user_id, _email = principal
    try:
        agent = service.own_policy_session(session_id, caller_user_id, writing=False)
    except TaskRefusal as exc:
        raise _refuse(exc) from exc
    return service.policy_view(str(agent["owner_user_id"]))


@router.put("/own-sharing-rules", response_model=PolicyOut)
def put_own_sharing_rules(
    body: OwnPolicyBody, principal: tuple[str, str, str] = Depends(require_posting_session)
) -> dict:
    """Set, from a chat the owner types themselves, whether this agent answers other people's agents for its owner (`answers`) and on which terms (`accept_from`, `allowed_emails`, `consult_agents`, `rules`). `answers: false` stops all questions. A scheduled, triggered or answering run is refused (`403 sharing_rules_need_owner_chat`), as is anyone but the owner (`403 exchange_owner_only`)."""
    session_id, caller_user_id, _email = principal
    try:
        agent = service.own_policy_session(session_id, caller_user_id, writing=True)
        owner_id = str(agent["owner_user_id"])
        if body.answers is False:
            service.clear_policy(owner_id, caller_user_id)
            return service.policy_view(owner_id)
        return service.set_policy(
            owner_user_id=owner_id,
            actor_user_id=caller_user_id,
            agent_ref=None,
            agent_id=str(agent["id"]),
            accept_from=body.accept_from,
            allowed_emails=body.allowed_emails,
            consult_agents=body.consult_agents,
            rules=body.rules,
            approval=body.approval,
        )
    except TaskRefusal as exc:
        raise _refuse(exc) from exc


@router.get("/colleagues", response_model=ColleagueListOut)
def find_colleagues(q: str = Query(min_length=2, max_length=200), user: Any = Depends(get_current_user)) -> dict:
    """People on this instance matching a name or email, best match first: their name, email and whether their agent takes messages from other people's agents (`can_be_asked`). Matching ignores case and accents and tolerates inflected names ("Tomáše" finds Tomáš). Use it to find a colleague inside Agnes before looking anywhere else."""
    try:
        return {"data": service.colleagues_view(q)}
    except TaskRefusal as exc:
        raise _refuse(exc) from exc
