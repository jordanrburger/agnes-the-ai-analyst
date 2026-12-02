from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.company_decisions import (
    CompanyDecisionRef,
    CompanyDecisionSourceRef,
    domain_names,
    require_company_decisions,
)
from app.auth.dependencies import get_current_user, require_person_credential
from app.auth.session_binding import request_chat_session_id
from app.cursor import MAX_OFFSET
from src.audit_helpers import client_kind_from_user, identity_for_audit, log_safe
from src.company_decisions import memory_conflicts
from src.company_decisions import requests as service
from src.company_decisions.errors import DecisionError
from src.company_decisions.rights import holds_person_credential
from src.company_decisions.routing import owners_for
from src.repositories import company_decisions_repo, decision_requests_repo, users_repo
from src.repositories.decision_requests_pg import DRAFT, OPEN

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/decision-requests", tags=["decisions"], dependencies=[Depends(require_company_decisions)]
)

ListStatus = Literal["draft", "open", "decided", "declined", "withdrawn", "all"]
Scope = Literal["mine", "routed", "all"]
Outcome = Literal["created", "voted", "already_voted", "drafted"]


class DecisionReading(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = Field(min_length=1, max_length=120)
    statement: str = Field(min_length=1, max_length=1000)
    implies: str | None = Field(default=None, max_length=1000)


class DecisionRequestIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str | None = Field(default=None, max_length=500)
    context: str | None = Field(default=None, max_length=4000)
    readings: list[DecisionReading] = Field(default_factory=list, max_length=5)
    domain_id: str | None = None
    open_question_id: str | None = Field(default=None, max_length=64)
    review_decision_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def _question_or_open_question(self) -> DecisionRequestIn:
        if not self.open_question_id and not (self.question or "").strip():
            raise ValueError("give a question, or the open_question_id it comes from")
        return self


class DecisionRequestPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    context: str | None = Field(default=None, max_length=4000)
    readings: list[DecisionReading] | None = Field(default=None, max_length=5)
    domain_id: str | None = None


class DecisionRequestDecideIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    link_decision_id: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    statement: str | None = Field(default=None, min_length=1, max_length=2000)
    rationale: str | None = Field(default=None, max_length=4000)
    decided_by_user_id: str | None = None
    decided_at: datetime | None = None
    review_by: date | None = None
    source_refs: list[CompanyDecisionSourceRef] = Field(default_factory=list, max_length=18)
    contradicted_item_ids: list[str] = Field(default_factory=list, max_length=20)
    memory_conflict_choice: Literal["new", "current"] | None = None

    @model_validator(mode="after")
    def _record_or_link(self) -> DecisionRequestDecideIn:
        conflict = self.memory_conflict_choice is not None
        stated = bool((self.statement or "").strip()) or conflict
        recording = (bool((self.title or "").strip()) or (conflict and not self.link_decision_id)) and stated
        if bool(self.link_decision_id) == recording:
            raise ValueError("give either link_decision_id, or a title and statement for a new decision")
        return self


class DecisionRequestCloseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(min_length=1, max_length=1000)


class MemoryConflictSideOut(BaseModel):
    choice: Literal["new", "current"]
    label: str
    statement: str
    said_by: list[str]
    said_at: str | None
    item_id: str | None = None
    url: str | None = None
    also: list[str] = Field(default_factory=list)


class MemoryConflictOut(BaseModel):
    subject: str
    question: str
    current: MemoryConflictSideOut
    new: MemoryConflictSideOut


class DecisionRequestOut(BaseModel):
    id: str
    question: str
    context: str | None
    readings: list[dict[str, Any]]
    domain_id: str | None
    domain_name: str | None
    origin: str
    origin_ref: str | None
    status: str
    pending_decision_id: str | None
    requested_by: str | None
    requested_by_name: str | None
    requested_at: datetime
    requested_via: str
    confirmed_at: datetime | None
    decision_id: str | None
    decision: CompanyDecisionRef | None
    decided_at: datetime | None
    linked_by: str | None
    closed_by: str | None
    closed_at: datetime | None
    close_note: str | None
    votes: int
    voted: bool
    unowned: bool
    decider_names: list[str]
    decider_ids: list[str]
    can_decide: bool
    can_confirm: bool
    can_withdraw: bool
    passed_by: str | None = Field(
        None,
        description="The curator who asked the domain's Decision Owners to decide this, with their reason in "
        "`context`; such requests list first for the Decision Owners while business-owner routing is on.",
    )
    passed_at: datetime | None = None
    conflict: MemoryConflictOut | None = Field(
        None,
        description="For a contradiction in the Brain (origin `memory_conflict`), read one at a time: the statement "
        "the Brain holds now and the new one, each with who said it and when.",
    )


class DecisionRequestListOut(BaseModel):
    items: list[DecisionRequestOut]
    has_more: bool


class DecisionRequestFiledOut(BaseModel):
    outcome: Outcome
    request: DecisionRequestOut


class DecisionRequestDecidedOut(BaseModel):
    request: DecisionRequestOut
    decision_id: str
    decision_status: str


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except DecisionError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from exc


def _caller(request: Request, user: Any) -> service.Caller:
    person = holds_person_credential(user, getattr(request.state, "token_payload", None))
    if person:
        via = "cli" if client_kind_from_user(user) == "cli" else "web"
    else:
        via = "chat" if request_chat_session_id(request, user) else "mcp"
    return service.caller_for(user, person_credential=person, via=via)


def _asker_name(info: dict[str, Any] | None, admin: bool = True) -> str | None:
    if info is None:
        return None
    return info.get("name") or (info.get("email") if admin else "A colleague")


def _outs(caller: service.Caller, rows: list[dict[str, Any]]) -> list[DecisionRequestOut]:
    repo = decision_requests_repo()
    ids = [r["id"] for r in rows]
    counts = repo.vote_counts(ids)
    voted = repo.voted_by(ids, caller.person_id or "")
    decisions = company_decisions_repo().get_many(r["decision_id"] for r in rows if r.get("decision_id"))
    routing = {domain_id: owners_for(domain_id) for domain_id in {r["domain_id"] for r in rows}}
    names = domain_names(r["domain_id"] for r in rows)
    open_domains = {r["domain_id"] for r in rows if r["status"] == OPEN and r["domain_id"]}
    owner_ids = {i for d in open_domains if not routing[d].unowned for i in routing[d].user_ids}
    owner_info = users_repo().get_info_by_ids(sorted(owner_ids))
    routed = {
        d: (
            sorted(filter(None, (_asker_name(owner_info.get(i), caller.admin) for i in routing[d].user_ids))),
            sorted(routing[d].user_ids),
        )
        for d in open_domains
        if not routing[d].unowned
    }
    askers = users_repo().get_info_by_ids([r["requested_by"] for r in rows if r.get("requested_by")])
    out: list[DecisionRequestOut] = []
    for row in rows:
        hidden = not service.can_see(caller, row, {caller.person_id} if row["id"] in voted else set())
        row = service.redacted(row) if hidden else memory_conflicts.present(row)
        decision = decisions.get(row["decision_id"]) if row.get("decision_id") else None
        mine = caller.person_id is not None and caller.person_id == row["requested_by"]
        fields = {k: row[k] for k in DecisionRequestOut.model_fields if k in row}
        out.append(
            DecisionRequestOut(
                **fields,
                domain_name=names.get(row["domain_id"]) if row["domain_id"] else None,
                requested_by_name=None if hidden else _asker_name(askers.get(row["requested_by"]), caller.admin),
                decision=None if decision is None else CompanyDecisionRef(id=decision["id"], title=decision["title"]),
                votes=counts.get(row["id"], 0),
                voted=row["id"] in voted,
                unowned=routing[row["domain_id"]].unowned,
                decider_names=[] if hidden or row["status"] != OPEN else routed.get(row["domain_id"], ([], []))[0],
                decider_ids=[] if hidden or row["status"] != OPEN else routed.get(row["domain_id"], ([], []))[1],
                can_decide=service.can_decide(caller, row) and row["pending_decision_id"] is None,
                can_confirm=caller.person_credential and mine and row["status"] == DRAFT,
                can_withdraw=caller.person_credential
                and row["status"] == OPEN
                and row["pending_decision_id"] is None
                and (mine or caller.admin),
            )
        )
    return out


def _out(caller: service.Caller, row: dict[str, Any]) -> DecisionRequestOut:
    return _outs(caller, [row])[0]


def _audit(user: Any, action: str, row: dict[str, Any], **params: Any) -> None:
    user_id, _email = identity_for_audit(user)
    log_safe(
        user_id=user_id,
        action=action,
        resource=f"decision_request:{row['id']}"[:256],
        params={
            "status": row["status"],
            "domain_id": row["domain_id"],
            "origin": row["origin"],
            "requested_by": row["requested_by"],
            **params,
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )


@router.get("", response_model=DecisionRequestListOut)
def list_decision_requests(
    request: Request,
    scope: Scope = "mine",
    status: ListStatus | None = None,
    domain_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: Any = Depends(get_current_user),
) -> DecisionRequestListOut:
    """List decision requests: `mine` (filed or voted on, drafts included), `routed` (in domains you decide for) or `all` (admins).

    Without `status`, `mine` lists open requests and drafts, and the other scopes list open requests. An agent or
    connector credential sees only its person's own requests in domains it can reach.
    """
    caller = _caller(request, user)
    rows, more = _run(
        service.list_requests,
        caller,
        scope=scope,
        status=status,
        domain_id=domain_id,
        q=q,
        limit=limit,
        offset=offset,
    )
    return DecisionRequestListOut(items=_outs(caller, rows), has_more=more)


@router.post("", response_model=DecisionRequestFiledOut, status_code=201)
def file_decision_request(
    body: DecisionRequestIn, request: Request, user: Any = Depends(get_current_user)
) -> DecisionRequestFiledOut:
    """Ask for a company decision. A person's request opens and goes to the people who decide for its domain.

    An open request for the same question gets your vote instead (`outcome: voted`). Filed by an agent or a
    connector, the request is a draft that only your person sees until they confirm it. `open_question_id`
    (admins) files it from an Open Knowledge Question.
    """
    caller = _caller(request, user)
    row, outcome = _run(service.file_request, caller, body.model_dump(mode="json"))
    _audit(user, "decision_request.file", row, outcome=outcome, via=caller.via)
    return DecisionRequestFiledOut(outcome=outcome, request=_out(caller, row))


@router.get("/{request_id}", response_model=DecisionRequestOut)
def get_decision_request(
    request_id: str, request: Request, user: Any = Depends(get_current_user)
) -> DecisionRequestOut:
    """Read one decision request. A request you cannot see answers 404."""
    caller = _caller(request, user)
    row = _run(service.get_request, caller, request_id)
    out = _out(caller, row)
    if out.origin_ref is None:
        return out
    try:
        found = memory_conflicts.sides(row, user)
    except Exception:
        logger.warning("decision request %s: conflict sides unavailable", request_id, exc_info=True)
        found = None
    return out if found is None else out.model_copy(update={"conflict": MemoryConflictOut.model_validate(found)})


@router.post("/{request_id}/confirmation", response_model=DecisionRequestFiledOut)
def confirm_decision_request(
    request_id: str, request: Request, user: dict = Depends(require_person_credential)
) -> DecisionRequestFiledOut:
    """Confirm a decision request your agent drafted. It opens, or adds your vote to an open request for the same question."""
    caller = _caller(request, user)
    row, outcome = _run(service.confirm_request, caller, request_id)
    _audit(user, "decision_request.confirm", row, draft_id=request_id, outcome=outcome)
    return DecisionRequestFiledOut(outcome=outcome, request=_out(caller, row))


@router.delete("/{request_id}", status_code=204)
def discard_decision_request(
    request_id: str, request: Request, user: dict = Depends(require_person_credential)
) -> Response:
    """Discard a decision request your agent drafted. Only a draft can be discarded."""
    caller = _caller(request, user)
    row = _run(service.discard_draft, caller, request_id)
    _audit(user, "decision_request.discard", row)
    return Response(status_code=204)


@router.post("/{request_id}/votes", response_model=DecisionRequestOut)
def vote_decision_request(
    request_id: str, request: Request, user: dict = Depends(require_person_credential)
) -> DecisionRequestOut:
    """Add your vote to an open decision request you can see. Voting twice changes nothing."""
    caller = _caller(request, user)
    row, added = _run(service.vote_request, caller, request_id)
    if added:
        _audit(user, "decision_request.vote", row)
    return _out(caller, row)


@router.patch("/{request_id}", response_model=DecisionRequestOut)
def update_decision_request(
    request_id: str, body: DecisionRequestPatch, request: Request, user: dict = Depends(require_person_credential)
) -> DecisionRequestOut:
    """Edit an open request's context or readings (its requester), or move it to another domain (owners of both domains)."""
    caller = _caller(request, user)
    fields = body.model_dump(mode="json", include=body.model_fields_set)
    row = _run(service.update_request, caller, request_id, fields)
    if fields:
        _audit(user, "decision_request.update", row, fields=sorted(fields))
    return _out(caller, row)


def _audit_memory_change(user: Any, row: dict[str, Any], choice: str, decision_id: str) -> None:
    from sqlalchemy.exc import SQLAlchemyError

    from src.company_decisions.memory_conflicts import CHOICE_NEW
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import RequiresPostgresBackend, improvement_proposals_repo

    user_id, _email = identity_for_audit(user)
    try:
        proposal = improvement_proposals_repo().get(row["origin_ref"], reader=MemoryReader.organisation()) or {}
    except (SQLAlchemyError, RequiresPostgresBackend):
        proposal = {}
    log_safe(
        user_id=user_id,
        action="memory.proposal_decide",
        resource=f"improvement_proposal:{row['origin_ref']}",
        params={
            "decision": "approve" if choice == CHOICE_NEW else "reject",
            "action": proposal.get("action"),
            "via": "decision_request",
            "request_id": row["id"],
            "decision_id": decision_id,
        },
        result="success",
        client_kind=client_kind_from_user(user),
    )


@router.post("/{request_id}/decision", response_model=DecisionRequestDecidedOut)
def decide_decision_request(
    request_id: str, body: DecisionRequestDecideIn, request: Request, user: dict = Depends(require_person_credential)
) -> DecisionRequestDecidedOut:
    """Answer a request with a company decision: record a new one, or link an active one (`link_decision_id`).

    A decision recorded for another decider stays pending, and the request stays open until they confirm it.
    A request that comes from a contradiction in the Brain also needs `memory_conflict_choice`: `new` makes the new
    statement replace what the Brain says now, `current` keeps it and rejects the change. The decision's statement is
    the chosen one (leave `statement` out, or give the same text), and its title is the subject when `title` is left
    out. Such a request is decided by its decider themselves with a new decision, never recorded on someone else's
    behalf or answered by a linked decision.
    """
    caller = _caller(request, user)
    payload = body.model_dump(exclude_none=True)
    row, decision = _run(service.decide_request, caller, request_id, payload)
    action = "decision_request.link" if body.link_decision_id else "decision_request.decide"
    conflict = (
        {"memory_conflict_choice": body.memory_conflict_choice, "proposal_id": row["origin_ref"]}
        if body.memory_conflict_choice
        else {}
    )
    _audit(user, action, row, decision_id=decision["id"], decision_status=decision["status"], **conflict)
    if body.memory_conflict_choice:
        _audit_memory_change(user, row, body.memory_conflict_choice, decision["id"])
        from src.corporate_memory.promotion import settle_promotions_quietly

        settle_promotions_quietly()
    return DecisionRequestDecidedOut(
        request=_out(caller, row), decision_id=decision["id"], decision_status=decision["status"]
    )


@router.post("/{request_id}/declination", response_model=DecisionRequestOut)
def decline_decision_request(
    request_id: str, body: DecisionRequestCloseIn, request: Request, user: dict = Depends(require_person_credential)
) -> DecisionRequestOut:
    """Close a request without a decision, saying why (for example "no decision needed" or "not ours")."""
    caller = _caller(request, user)
    row = _run(service.decline_request, caller, request_id, body.note)
    _audit(user, "decision_request.decline", row)
    return _out(caller, row)


@router.post("/{request_id}/withdrawal", response_model=DecisionRequestOut)
def withdraw_decision_request(
    request_id: str, body: DecisionRequestCloseIn, request: Request, user: dict = Depends(require_person_credential)
) -> DecisionRequestOut:
    """Withdraw an open request you filed. Admins can withdraw any request."""
    caller = _caller(request, user)
    row = _run(service.withdraw_request, caller, request_id, body.note)
    _audit(user, "decision_request.withdraw", row)
    return _out(caller, row)
