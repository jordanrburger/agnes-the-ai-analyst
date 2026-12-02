from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from app.api.agent_topics import require_posting_session
from app.auth.access import require_agent_profiles_enabled
from app.auth.dependencies import get_current_user
from app.auth.session_principal import PRINCIPAL_TYPES, AgentPrincipal
from src import agent_flags
from src.audit_helpers import client_kind_from_user, log_safe

logger = logging.getLogger(__name__)


def _gate() -> None:
    if not agent_flags.enabled():
        raise HTTPException(status_code=404, detail={"code": "agent_flags_disabled"})


router = APIRouter(
    prefix="/api/v1",
    tags=["agent-flags"],
    dependencies=[Depends(require_agent_profiles_enabled), Depends(_gate)],
)


class FlagAmount(BaseModel):
    value: int | float = Field(description="Signed: positive for incoming, negative for outgoing. Never a sum of both.")
    currency: str = Field(min_length=3, max_length=3, description="ISO 4217 code, such as `CZK`.")
    document: str | None = Field(
        default=None, max_length=agent_flags.DOCUMENT_MAX, description="The document this amount belongs to."
    )


class FlagAction(BaseModel):
    label: str = Field(
        max_length=agent_flags.ACTION_LABEL_MAX,
        description="The one thing to do, starting with a verb, such as `Open entries` or `Review the correction`.",
    )
    link: str | None = Field(
        default=None,
        max_length=agent_flags.LINK_MAX,
        description="A page on this instance where it is done. Without it the action opens `link`.",
    )


class FlagBody(BaseModel):
    key: str = Field(
        max_length=agent_flags.KEY_MAX,
        description="Your own stable id for what you flag, such as `bank:2026-10:item-4411`. "
        "Raising the same key again updates the flag, or reopens it after it was resolved.",
    )
    kind: Literal["finding", "action"] = Field(
        default="finding",
        description="`finding`: something wrong you found. `action`: something a person should do.",
    )
    title: str = Field(max_length=agent_flags.TITLE_MAX, description="What is wrong or what to do, in one line.")
    body: str | None = Field(default=None, max_length=agent_flags.BODY_MAX)
    link: str | None = Field(
        default=None, max_length=agent_flags.LINK_MAX, description="A page in Agnes, as a path or an Agnes URL."
    )
    document_number: str | None = Field(
        default=None, max_length=agent_flags.DOCUMENT_MAX, description="One document. With `documents`, it comes first."
    )
    documents: list[str] | None = Field(
        default=None,
        max_length=agent_flags.DOCUMENTS_MAX,
        description="The accounting documents it concerns, the most important first.",
    )
    amounts: list[FlagAmount] | None = Field(
        default=None, max_length=agent_flags.AMOUNTS_MAX, description="The amounts it concerns, one per document."
    )
    report: str | None = Field(
        default=None, max_length=agent_flags.REPORT_MAX, description="The report it concerns, such as `balance_sheet`."
    )
    report_label: str | None = Field(
        default=None,
        max_length=agent_flags.REPORT_LABEL_MAX,
        description="The report's name as people read it, such as `Balance sheet`.",
    )
    line: str | None = Field(default=None, max_length=agent_flags.LINE_MAX, description="The line of the report.")
    check: str | None = Field(
        default=None, max_length=agent_flags.CHECK_MAX, description="The check that found it, such as `Bank`."
    )
    period: str | None = Field(default=None, description="The month it belongs to, as `YYYY-MM`.")
    blocks_close: bool = Field(
        default=False,
        description="The period can't be closed while this is open. A person can't dismiss such a flag: it has to be fixed.",
    )
    entity: str | None = Field(
        default=None,
        max_length=agent_flags.ENTITY_MAX,
        description="The company it concerns, as the app identifies it, such as an entity code.",
    )
    entity_label: str | None = Field(
        default=None,
        max_length=agent_flags.ENTITY_LABEL_MAX,
        description="The company's name as people know it, shown on the flag, such as `Acme CZ`.",
    )
    action: FlagAction | None = Field(default=None, description="The one thing the person should do about it.")
    to_email: str | None = Field(
        default=None,
        max_length=320,
        description="A person: the agent's owner or someone in a group the agent is shared with.",
    )
    to_group: str | None = Field(
        default=None, max_length=200, description="A group the agent is shared with, by name or id."
    )


class FlagResolveBody(BaseModel):
    resolution: str | None = Field(
        default=None, max_length=agent_flags.RESOLUTION_MAX, description="What changed, in one line."
    )


class FlagDismissBody(BaseModel):
    reason: str = Field(
        min_length=1,
        max_length=agent_flags.DISMISS_REASON_MAX,
        description="Why it can be set aside, in one line, such as `Fixed at the source` or `Not a problem`.",
    )


class FlagPerson(BaseModel):
    id: str | None = None
    name: str | None = None


class FlagResolvedBy(BaseModel):
    type: Literal["person", "agent"]
    id: str | None = None
    name: str | None = None


class FlagBackAgain(BaseModel):
    reason: str
    at: str | None = None
    by: FlagPerson


class FlagAgentLook(BaseModel):
    colour: str
    accessory: str
    shape: str
    source: str


class FlagAgent(BaseModel):
    id: str
    name: str
    avatar: FlagAgentLook | None = None


class FlagRecipient(BaseModel):
    type: Literal["user", "group"]
    id: str | None = None
    name: str | None = None
    email: str | None = None


class FlagOut(BaseModel):
    id: str
    key: str
    kind: str
    state: Literal["open", "resolved"]
    title: str
    body: str | None = None
    link: str | None = None
    document_number: str | None = None
    documents: list[str] = []
    amounts: list[FlagAmount] = []
    report: str | None = None
    report_label: str | None = None
    line: str | None = None
    check: str | None = None
    period: str | None = None
    blocks_close: bool = False
    entity: str | None = None
    entity_label: str | None = None
    action: FlagAction | None = None
    agent: FlagAgent
    to: FlagRecipient
    run_id: str | None = None
    run_url: str | None = None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None = None
    resolution: str | None = None
    resolved_by: FlagResolvedBy | None = None
    dismissed_by_you: bool = False
    back_again: FlagBackAgain | None = None


class FlagChangeOut(FlagOut):
    outcome: Literal[
        "created", "updated", "reopened", "unchanged", "kept_dismissed", "resolved", "already_resolved", "dismissed"
    ]
    delivered_to: int | None = None


class FlagListOut(BaseModel):
    data: list[FlagOut]
    has_more: bool = False


def _refuse(exc: agent_flags.FlagRefusal) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, **exc.detail})


def _person_id(user: Any) -> str:
    if isinstance(user, AgentPrincipal):
        if not user.caller_user_id:
            raise HTTPException(status_code=403, detail={"code": "flags_require_resolved_caller"})
        return str(user.caller_user_id)
    if isinstance(user, PRINCIPAL_TYPES):
        raise HTTPException(status_code=403, detail={"code": "flags_require_person"})
    return str(user["id"])


def _person_only(request: Request, user: Any) -> str:
    """A person's own decision: an agent or chat session acting for its owner can't dismiss on their behalf."""
    if isinstance(user, PRINCIPAL_TYPES) or getattr(request.state, "chat_session_id", None):
        raise HTTPException(status_code=403, detail={"code": "flags_require_person"})
    return str(user["id"])


@router.post("/agent-flags", response_model=FlagChangeOut)
async def raise_agent_flag(
    body: FlagBody,
    principal: tuple[str, str, str] = Depends(require_posting_session),
    user: Any = Depends(get_current_user),
) -> dict:
    """Raise an Agent flag from inside a running agent's conversation or run: a finding (something wrong) or an action (something a person should do) for the agent's owner (the default), a person in a group the agent is shared with (`to_email`), or such a group (`to_group`); anyone else gets `403 flag_recipient_not_allowed`. It shows in the recipient's Inbox and under Needs you on Home until the agent resolves it, and links to the run that raised it. `link` must point into Agnes (`422 link_not_agnes`). The same `key` from the same agent updates the flag in place, or reopens it when it was resolved; an identical repeat changes nothing (`outcome: unchanged`) but restores a missing Inbox item, and an identical repeat of a flag a person dismissed stays dismissed (`outcome: kept_dismissed`; `resolution` holds their reason) until what you report changes. A key another person's run raised is refused with `409 flag_key_in_use` unless you own the agent. The agent and the run come from the session, never from the body; a session without an agent gets `409 flag_requires_agent_session`."""
    session_id, caller_user_id, caller_email = principal
    try:
        result = await run_in_threadpool(
            agent_flags.raise_flag,
            session_id=session_id,
            caller_user_id=caller_user_id,
            caller_email=caller_email,
            payload=body.model_dump(),
        )
    except agent_flags.FlagRefusal as exc:
        raise _refuse(exc) from exc
    await run_in_threadpool(
        log_safe,
        user_id=caller_user_id,
        action="agent.flag.raised",
        resource=f"agent_flag:{result['id']}",
        params={
            "agent_id": result["agent"]["id"],
            "kind": result["kind"],
            "outcome": result["outcome"],
            "recipient_type": result["to"]["type"],
            "delivered_to": result["delivered_to"],
            "run_id": result["run_id"],
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return result


@router.post("/agent-flags/{flag_id}/resolve", response_model=FlagChangeOut)
async def resolve_agent_flag(
    flag_id: str,
    body: FlagResolveBody,
    principal: tuple[str, str, str] = Depends(require_posting_session),
    user: Any = Depends(get_current_user),
) -> dict:
    """Resolve an Agent flag the same agent raised, by its id or its `key`, when what it flagged is gone. It leaves Needs you for everyone it reached, and `resolution` says what changed. Only a run or conversation of the agent that raised it can resolve it, and only for the person it was raised for or the agent's owner; anything else gets `404 flag_not_found`. Resolving twice is harmless (`outcome: already_resolved`); raising the same key again reopens it."""
    session_id, caller_user_id, caller_email = principal
    try:
        result = await run_in_threadpool(
            agent_flags.resolve_flag,
            session_id=session_id,
            caller_user_id=caller_user_id,
            caller_email=caller_email,
            flag=flag_id,
            resolution=body.resolution,
        )
    except agent_flags.FlagRefusal as exc:
        raise _refuse(exc) from exc
    await run_in_threadpool(
        log_safe,
        user_id=caller_user_id,
        action="agent.flag.resolved",
        resource=f"agent_flag:{result['id']}",
        params={"agent_id": result["agent"]["id"], "outcome": result["outcome"]},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return result


@router.get("/agent-flags", response_model=FlagListOut)
async def list_agent_flags(
    agent: str | None = Query(default=None, max_length=200, description="Only flags this agent raised (its id)."),
    report: str | None = Query(default=None, max_length=agent_flags.REPORT_MAX),
    state: Literal["open", "resolved", "all"] = "open",
    limit: int = Query(default=100, ge=1, le=agent_flags.LIST_MAX),
    offset: int = Query(default=0, ge=0, le=10000),
    user: Any = Depends(get_current_user),
) -> dict:
    """The Agent flags addressed to you or to a group you are in, those your own runs and conversations raised, and those raised by agents you own: `{data, has_more}`, open ones first, newest first; page with `limit` and `offset`. Filter by `agent`, `report` (such as `balance_sheet`, for a report's detail) and `state`. `run_url` is set only for the person whose run or conversation raised the flag."""
    person_id = _person_id(user)
    return await run_in_threadpool(
        agent_flags.list_flags, person_id, agent=agent, report=report, state=state, limit=limit, offset=offset
    )


@router.get("/agent-flags/{flag_id}", response_model=FlagOut)
async def get_agent_flag(flag_id: str, user: Any = Depends(get_current_user)) -> dict:
    """One Agent flag, for a person it was addressed to (directly or through a group), the person whose run or conversation raised it, or the owner of the agent that raised it; anyone else gets `404 flag_not_found`."""
    person_id = _person_id(user)
    try:
        return await run_in_threadpool(agent_flags.get_flag, person_id, flag_id)
    except agent_flags.FlagRefusal as exc:
        raise _refuse(exc) from exc


@router.post("/agent-flags/{flag_id}/dismiss", response_model=FlagChangeOut)
async def dismiss_agent_flag(
    flag_id: str, body: FlagDismissBody, request: Request, user: Any = Depends(get_current_user)
) -> dict:
    """Set aside an Agent flag that reached you, directly or through a group, with a one-line `reason`. It leaves Needs you for everyone it reached, the agent sees your reason, and it stays dismissed while the agent keeps raising the same thing; if what the agent reports changes, it comes back with `back_again`. A flag that blocks the close can't be dismissed (`409 flag_blocks_close`): fix what blocks instead. Only a person can dismiss; an agent session gets `403 flags_require_person`. A flag that isn't open gets `409 flag_not_open`; one you can't see, `404 flag_not_found`."""
    person_id = _person_only(request, user)
    try:
        result = await run_in_threadpool(agent_flags.dismiss_flag, user_id=person_id, flag=flag_id, reason=body.reason)
    except agent_flags.FlagRefusal as exc:
        raise _refuse(exc) from exc
    await run_in_threadpool(
        log_safe,
        user_id=person_id,
        action="agent.flag.dismissed",
        resource=f"agent_flag:{result['id']}",
        params={"agent_id": result["agent"]["id"], "reason": body.reason},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return result


@router.post("/agent-flags/{flag_id}/undo-dismiss", response_model=FlagChangeOut)
async def undo_dismiss_agent_flag(flag_id: str, request: Request, user: Any = Depends(get_current_user)) -> dict:
    """Take back your own dismissal of an Agent flag: it is open again in Needs you for everyone it reached. Only the person who dismissed it can; anything else gets `409 flag_not_dismissed_by_you`, and an agent session `403 flags_require_person`."""
    person_id = _person_only(request, user)
    try:
        result = await run_in_threadpool(agent_flags.undo_dismiss, user_id=person_id, flag=flag_id)
    except agent_flags.FlagRefusal as exc:
        raise _refuse(exc) from exc
    await run_in_threadpool(
        log_safe,
        user_id=person_id,
        action="agent.flag.undismissed",
        resource=f"agent_flag:{result['id']}",
        params={"agent_id": result["agent"]["id"]},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return result
