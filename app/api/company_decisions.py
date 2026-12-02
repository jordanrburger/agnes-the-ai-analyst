from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.auth.dependencies import get_current_user, require_person_credential
from app.auth.session_binding import request_chat_session_id
from app.cursor import MAX_OFFSET
from app.instance_config import get_knowledge_enabled
from src.audit_helpers import client_kind_from_user, identity_for_audit, log_safe
from src.company_decisions import service
from src.company_decisions.contradictions import settled_items
from src.company_decisions.delivery import bundle_for
from src.company_decisions.errors import DecisionError
from src.company_decisions.rights import holds_person_credential, owned_domain_ids, owns, user_holds_rights
from src.company_decisions.usage import record_delivered, record_retrieved
from src.memory_rules import WRITER_PULL
from src.repositories import memory_domains_repo, users_repo
from src.repositories.company_decision_usage_pg import SOURCE_ANALYST, SOURCE_API, SOURCE_CHAT
from src.repositories.company_decisions_pg import ACTIVE


def require_company_decisions(user: Any = Depends(get_current_user)) -> None:
    from app.instance_config import get_company_decisions_enabled

    if not get_company_decisions_enabled():
        raise HTTPException(
            status_code=404,
            detail={"code": "feature_disabled", "message": "the company decision log is turned off on this instance"},
        )


router = APIRouter(prefix="/api/decisions", tags=["decisions"], dependencies=[Depends(require_company_decisions)])

RefType = Literal[
    "open_question",
    "decision_request",
    "decision_offer",
    "memory_item",
    "memory_proposal",
    "artifact_decision",
    "conversation",
    "url",
]
ListStatus = Literal["active", "pending", "superseded", "retired", "rejected", "all"]


class CompanyDecisionSourceRef(BaseModel):
    type: RefType
    id: str = Field(min_length=1, max_length=500)


def _reject_blank_title(value: str) -> str:
    if not value.strip():
        raise ValueError("title cannot be blank")
    return value


class CompanyDecisionIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    statement: str = Field(min_length=1, max_length=2000)
    rationale: str | None = Field(default=None, max_length=4000)
    domain_id: str | None = None
    decided_by_user_id: str | None = None
    decided_at: datetime | None = None
    review_by: date | None = None
    source_refs: list[CompanyDecisionSourceRef] = Field(default_factory=list, max_length=20)
    contradicted_item_ids: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, value: str) -> str:
        return _reject_blank_title(value)


class CompanyDecisionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=200)
    rationale: str | None = Field(default=None, max_length=4000)
    review_by: date | None = None

    @field_validator("title")
    @classmethod
    def _title_not_null(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("title cannot be null")
        return _reject_blank_title(value)


class CompanyDecisionRetireIn(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


class CompanyDecisionRejectIn(BaseModel):
    note: str = Field(min_length=1, max_length=1000)


class CompanyDecisionReaffirmIn(BaseModel):
    review_by: date | None = None


class CompanyDecisionRef(BaseModel):
    id: str
    title: str


class CompanyDecisionSettled(BaseModel):
    id: str
    title: str


class CompanyDecisionOut(BaseModel):
    id: str
    title: str
    statement: str
    rationale: str | None
    domain_id: str | None
    domain_name: str | None
    status: str
    binding: bool
    decided_by_user_id: str | None
    decided_by_name: str
    decided_at: datetime
    recorded_by: str | None
    recorded_at: datetime
    confirmed_at: datetime | None
    rejected_at: datetime | None
    rejected_by: str | None
    reject_note: str | None
    supersedes_id: str | None
    supersedes: CompanyDecisionRef | None
    superseded_at: datetime | None
    retired_at: datetime | None
    retired_by: str | None
    retire_reason: str | None
    review_by: date | None
    review_overdue: bool
    reaffirmed_at: datetime | None
    reaffirmed_by: str | None
    request_id: str | None
    question_key: str | None
    source_refs: list[CompanyDecisionSourceRef]
    settles_count: int
    settles: list[CompanyDecisionSettled]
    can_manage: bool
    can_confirm: bool


class CompanyDecisionBundleEntry(BaseModel):
    id: str
    title: str
    statement: str
    domain_id: str | None
    domain: str | None
    decided_by_name: str
    decided_at: str
    review_overdue: bool


class CompanyDecisionBundleOut(BaseModel):
    decisions: list[CompanyDecisionBundleEntry]
    index: list[CompanyDecisionRef]
    unlisted: int
    budget_tokens: int


class DecisionDomainOut(BaseModel):
    id: str
    name: str


class CompanyDecisionListOut(BaseModel):
    items: list[CompanyDecisionOut]
    has_more: bool
    decision_domain_ids: list[str] | None
    decision_domains: list[DecisionDomainOut] | None


def _decision_domains(owned: set[str] | None) -> list[DecisionDomainOut] | None:
    if owned is None:
        return None
    repo = memory_domains_repo()
    rows = [repo.get(d) for d in owned]
    return sorted((DecisionDomainOut(id=r["id"], name=r["name"]) for r in rows if r is not None), key=lambda d: d.name)


def domain_names(domain_ids: Any) -> dict[str, str]:
    repo = memory_domains_repo()
    found = {d: repo.get(d) for d in {d for d in domain_ids if d}}
    return {d: r["name"] for d, r in found.items() if r is not None}


class _Extras:
    def __init__(self, rows: list[dict[str, Any]], owned: set[str] | None, user: Any) -> None:
        self.names = domain_names(r["domain_id"] for r in rows)
        self.settles = settled_items(user, rows, owned) if get_knowledge_enabled() else {}


def _out(
    row: dict[str, Any],
    owned: set[str] | None,
    user: Any,
    predecessors: dict[str, dict[str, Any]] | None = None,
    person_credential: bool = True,
    extras: _Extras | None = None,
) -> CompanyDecisionOut:
    if predecessors is None:
        predecessors = service.visible_predecessors(user, [row], person_credential=person_credential)
    if extras is None:
        extras = _Extras([row], owned, user)
    predecessor = predecessors.get(row["id"])
    today = datetime.now(UTC).date()
    overdue = row["status"] == ACTIVE and row["review_by"] is not None and row["review_by"] < today
    fields = {k: row[k] for k in CompanyDecisionOut.model_fields if k in row}
    return CompanyDecisionOut(
        **fields,
        supersedes=None
        if predecessor is None
        else CompanyDecisionRef(id=predecessor["id"], title=predecessor["title"]),
        domain_name=extras.names.get(row["domain_id"]) if row["domain_id"] else None,
        settles_count=extras.settles.get(row["id"], {}).get("count", 0),
        settles=[CompanyDecisionSettled(**item) for item in extras.settles.get(row["id"], {}).get("items", [])],
        binding=row["status"] == ACTIVE,
        review_overdue=overdue,
        can_manage=owns(owned, row["domain_id"]),
        can_confirm=service.may_confirm(user, row, owned),
    )


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except DecisionError as exc:
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from exc


def _person_credential(request: Request, user: Any) -> bool:
    return holds_person_credential(user, getattr(request.state, "token_payload", None))


def _managed(user: Any, person_credential: bool) -> set[str] | None:
    return owned_domain_ids(user) if person_credential else set()


def _audit(user: dict, action: str, row: dict[str, Any], **params: Any) -> None:
    log_safe(
        user_id=user.get("id"),
        action=action,
        resource=f"decision:{row['id']}"[:256],
        params={"status": row["status"], "domain_id": row["domain_id"], **_parties(row), **params},
        result="success",
        client_kind=client_kind_from_user(user),
    )


def _parties(row: dict[str, Any]) -> dict[str, Any]:
    return {"recorded_by": row["recorded_by"], "decided_by_user_id": row["decided_by_user_id"]}


def _record_retrieval(request: Request, user: Any, decision_id: str) -> None:
    from app.auth.scoring_identity import is_scoring_caller

    if is_scoring_caller(user):
        return
    user_id, _email = identity_for_audit(user)
    chat_session_id = request_chat_session_id(request, user)
    source, thread_id = (SOURCE_CHAT, chat_session_id) if chat_session_id else (SOURCE_API, "")
    record_retrieved([decision_id], user_id=user_id, source=source, thread_id=thread_id)


@router.get("", response_model=CompanyDecisionListOut)
def list_decisions(
    request: Request,
    status: ListStatus = "active",
    domain_id: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=MAX_OFFSET),
    user: Any = Depends(get_current_user),
) -> CompanyDecisionListOut:
    """List company decisions you can see: active ones in domains you receive, and every status in domains you own.

    An agent or connector credential sees active decisions only, whatever its person could see.
    """
    person_credential = _person_credential(request, user)
    rows, more = _run(
        service.list_decisions,
        user,
        person_credential=person_credential,
        status=status,
        domain_id=domain_id,
        q=q,
        limit=limit,
        offset=offset,
    )
    owned = _managed(user, person_credential)
    domains = _decision_domains(owned)
    predecessors = service.visible_predecessors(user, rows, person_credential=person_credential)
    extras = _Extras(rows, owned, user)
    return CompanyDecisionListOut(
        items=[_out(r, owned, user, predecessors, extras=extras) for r in rows],
        has_more=more,
        decision_domain_ids=None if domains is None else sorted(d.id for d in domains),
        decision_domains=domains,
    )


class DecisionPerson(BaseModel):
    id: str
    name: str | None
    email: str


class DecisionPeopleOut(BaseModel):
    people: list[DecisionPerson]


def require_decision_rights(request: Request, user: Any = Depends(get_current_user)) -> Any:
    person_credential = _person_credential(request, user)
    owned = _managed(user, person_credential)
    if not person_credential or (owned is not None and not owned):
        raise HTTPException(status_code=403, detail={"code": "decision_rights_required"})
    return user


@router.get("/people", response_model=DecisionPeopleOut)
def search_decision_people(
    q: str = Query(max_length=200),
    domain_id: str | None = Query(default=None, max_length=64),
    user: Any = Depends(require_decision_rights),
) -> DecisionPeopleOut:
    """Type-ahead behind the "Decided by" picker: active people by name or email. Only people who hold decision rights, or admins, may ask. With `domain_id`, only people who hold decision rights for that area are offered."""
    from app.api._people_search import _check_rate

    query = q.strip()
    if not 2 <= len(query) <= 64:
        raise HTTPException(status_code=422, detail={"code": "invalid_query", "message": "q must be 2-64 characters"})
    _check_rate("decision_people", str(user.get("id")))
    found = users_repo().search_people(query, exclude_user_id="", limit=10 if domain_id is None else 50)
    if domain_id is not None:
        found = [p for p in found if user_holds_rights(p["user_id"], domain_id)][:10]
    return DecisionPeopleOut(
        people=[DecisionPerson(id=p["user_id"], name=p.get("name"), email=p["email"]) for p in found]
    )


@router.get("/bundle", response_model=CompanyDecisionBundleOut)
def get_decision_bundle(user: Any = Depends(get_current_user)) -> CompanyDecisionBundleOut:
    """The active company decisions delivered to the caller's agents: full entries within the token budget, then an index.

    What `agnes pull` writes to `.claude/rules/km_decisions.md`. Empty while the Postgres app-state backend is not in use.
    """
    from app.auth.scoring_identity import is_scoring_caller

    bundle = bundle_for(user, writer=WRITER_PULL)
    user_id, _email = identity_for_audit(user)
    if not is_scoring_caller(user):
        record_delivered(bundle.ids(), user_id=user_id, source=SOURCE_ANALYST)
    log_safe(
        user_id=user_id,
        action="decision.bundle_download",
        resource="decision:bundle",
        params={"count_full": len(bundle.decisions), "count_index": len(bundle.index), "unlisted": bundle.unlisted},
        result="success",
        client_kind=client_kind_from_user(user),
    )
    return CompanyDecisionBundleOut(**bundle.payload())


@router.get("/{decision_id}", response_model=CompanyDecisionOut)
def get_decision(decision_id: str, request: Request, user: Any = Depends(get_current_user)) -> CompanyDecisionOut:
    """Read one company decision. A decision you cannot see answers 404.

    An agent or connector credential sees active decisions only, whatever its person could see.
    """
    person_credential = _person_credential(request, user)
    row = _run(service.get_decision, user, decision_id, person_credential=person_credential)
    _record_retrieval(request, user, row["id"])
    return _out(row, _managed(user, person_credential), user, person_credential=person_credential)


@router.post("", response_model=CompanyDecisionOut, status_code=201)
def record_decision(body: CompanyDecisionIn, user: dict = Depends(require_person_credential)) -> CompanyDecisionOut:
    """Record a company decision. Naming another decider makes it pending until that person confirms it."""
    try:
        row, _ = service.record(user, body.model_dump())
    except DecisionError as exc:
        detail = {"code": exc.code}
        if exc.code == "decision_rights_required":
            if body.domain_id is None:
                detail.update(
                    message="Only admins can record organization-wide company decisions.",
                    hint="Ask an admin to record this decision.",
                )
            else:
                detail.update(
                    message="Only admins and people with decision rights for the selected memory domain can record there.",
                    hint="Ask an admin to grant you decision rights for that domain, or ask someone with those rights to record the decision.",
                )
        raise HTTPException(status_code=exc.status, detail=detail) from exc
    _audit(user, "decision.record", row)
    return _out(row, owned_domain_ids(user), user)


@router.patch("/{decision_id}", response_model=CompanyDecisionOut)
def edit_decision(
    decision_id: str, body: CompanyDecisionPatch, user: dict = Depends(require_person_credential)
) -> CompanyDecisionOut:
    """Edit an active decision's title, rationale or review date. What was decided changes only by superseding it.

    A pending decision cannot be edited: withdraw it and record it again.
    """
    fields = body.model_dump(include=body.model_fields_set)
    row = _run(service.edit, user, decision_id, fields)
    if fields:
        _audit(user, "decision.update", row, fields=sorted(fields))
    return _out(row, owned_domain_ids(user), user)


@router.post("/{decision_id}/supersession", response_model=CompanyDecisionOut, status_code=201)
def supersede_decision(
    decision_id: str, body: CompanyDecisionIn, user: dict = Depends(require_person_credential)
) -> CompanyDecisionOut:
    """Record a decision that replaces this one; it takes effect at once, or on confirmation when another person decided it."""
    payload = body.model_dump()
    if "domain_id" not in body.model_fields_set:
        del payload["domain_id"]
    row, rejected_ids = _run(service.record, user, payload, supersedes_id=decision_id)
    _audit(user, "decision.supersede", row, supersedes_id=decision_id, rejected_successor_ids=rejected_ids)
    return _out(row, owned_domain_ids(user), user)


@router.post("/{decision_id}/retirement", response_model=CompanyDecisionOut)
def retire_decision(
    decision_id: str, body: CompanyDecisionRetireIn, user: dict = Depends(require_person_credential)
) -> CompanyDecisionOut:
    """End a decision without a replacement. Any pending replacement of it is rejected."""
    row, rejected_ids = _run(service.retire, user, decision_id, body.reason)
    _audit(user, "decision.retire", row, rejected_successor_ids=rejected_ids)
    return _out(row, owned_domain_ids(user), user)


@router.post("/{decision_id}/reaffirmation", response_model=CompanyDecisionOut)
def reaffirm_decision(
    decision_id: str, body: CompanyDecisionReaffirmIn, user: dict = Depends(require_person_credential)
) -> CompanyDecisionOut:
    """Confirm a decision still holds and set its next review date."""
    row = _run(service.reaffirm, user, decision_id, body.review_by)
    _audit(user, "decision.reaffirm", row)
    return _out(row, owned_domain_ids(user), user)


@router.post("/{decision_id}/confirmation", response_model=CompanyDecisionOut)
def confirm_decision(decision_id: str, user: dict = Depends(require_person_credential)) -> CompanyDecisionOut:
    """Confirm a decision recorded in your name. Only the named decider can confirm it."""
    try:
        row = service.confirm(user, decision_id)
    except DecisionError as exc:
        if exc.refused is not None:
            _audit(user, "decision.reject", exc.refused, auto=True, reason=exc.code)
        raise HTTPException(status_code=exc.status, detail={"code": exc.code}) from exc
    _audit(user, "decision.confirm", row)
    return _out(row, owned_domain_ids(user), user)


@router.post("/{decision_id}/rejection", response_model=CompanyDecisionOut)
def reject_decision(
    decision_id: str, body: CompanyDecisionRejectIn, user: dict = Depends(require_person_credential)
) -> CompanyDecisionOut:
    """Reject a pending decision recorded in your name, or withdraw one you recorded."""
    row = _run(service.reject, user, decision_id, body.note)
    _audit(user, "decision.reject", row)
    return _out(row, owned_domain_ids(user), user)
