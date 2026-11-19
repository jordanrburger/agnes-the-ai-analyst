from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.auth.dependencies import require_person_credential
from src.audit_helpers import log_safe
from src.corporate_memory import question_inbox
from src.corporate_memory.open_questions import OpenQuestionError
from src.corporate_memory.question_routing import asks_on

router = APIRouter(prefix="/api/memory/question-asks", tags=["memory"])

AskOutcome = Literal["answered", "not_me", "dismissed", "expired", "escalated"]


class QuestionAskLookalikeOut(BaseModel):
    question_id: str
    subject: str


class QuestionAskOut(BaseModel):
    ask_id: str
    question_id: str
    subject: str = Field(..., description="The question as people asked it.")
    reason: str | None = Field(
        None,
        description="Why you were asked: `metric_owner`, `teacher` (you taught or corrected the assistant on the "
        "same Conversation Topic), `curator`, `decision_owner` (you hold the decision rights of its domain) or "
        "`admin`.",
    )
    asked_at: str | None
    outcome: AskOutcome | None = Field(
        None,
        description="Empty while the ask waits for you. `escalated` when you asked the domain's Decision Owners "
        "to decide it.",
    )
    outcome_at: str | None
    distinct_users: int | None = Field(None, description="How many people asked the question; empty once settled.")
    can_ask_decision_owners: bool = Field(
        False,
        description="Whether you may ask the Decision Owners of the question's domain to decide it "
        "(`POST /api/memory/question-asks/{ask_id}/decision-owners`): you curate its domain, the ask waits for you, "
        "and business-owner routing and company decisions are on.",
    )
    lookalikes: list[QuestionAskLookalikeOut] = Field(
        default_factory=list,
        description="Other open questions worded alike. Name the ones that are the same question in "
        "`merge_question_ids` when you answer and they are merged first, so one answer closes them all.",
    )


class QuestionAskPassedOut(QuestionAskOut):
    decision_request_id: str = Field(..., description="The Decision Request the domain's Decision Owners decide.")


class QuestionAskListResponse(BaseModel):
    asks: list[QuestionAskOut]


class QuestionAskAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(..., min_length=1, max_length=2000)
    merge_question_ids: list[str] = Field(default_factory=list, max_length=20)


class QuestionAskPassOnIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(..., min_length=1, max_length=280, description="Why the Decision Owners should decide it.")


class QuestionAskDismissIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(None, max_length=2000)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def _out(row: dict[str, Any], question: Any = None, *, can_pass_on: bool = False) -> QuestionAskOut:
    return QuestionAskOut(
        can_ask_decision_owners=can_pass_on,
        ask_id=str(row["id"]),
        question_id=str(row["question_id"]),
        subject=str(row["subject"]),
        reason=row.get("routed_as"),
        asked_at=_iso(row.get("asked_at")),
        outcome=row.get("outcome"),
        outcome_at=_iso(row.get("outcome_at")),
        distinct_users=question.distinct_users if question is not None else None,
        lookalikes=[
            QuestionAskLookalikeOut(question_id=question_id, subject=subject)
            for question_id, subject in (question.suggested if question is not None else [])
        ],
    )


def _require_on() -> None:
    if not asks_on():
        raise HTTPException(status_code=404, detail={"error": "not_found"})


def _error(exc: OpenQuestionError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code})


def _audit(user: dict, action: str, ask_id: str, params: dict[str, Any]) -> None:
    log_safe(
        user_id=user["id"],
        action=action,
        resource=f"memory_question_ask:{ask_id}",
        params=params,
        result="success",
    )


@router.get("", response_model=QuestionAskListResponse)
def list_my_question_asks(user: dict = Depends(require_person_credential)) -> QuestionAskListResponse:
    """The open knowledge questions you were asked because you may know the answer, waiting for you, newest
    first. Needs question asks on (`memory_question_routing`, `404 not_found` otherwise)."""
    _require_on()
    return QuestionAskListResponse(asks=[_out(row) for row in question_inbox.my_asks(user)])


@router.get("/{ask_id}", response_model=QuestionAskOut)
def get_my_question_ask(ask_id: str, user: dict = Depends(require_person_credential)) -> QuestionAskOut:
    """One question you were asked, with its look-alikes while it waits. Only the person asked can read it
    (`404 ask_not_found` for anyone else)."""
    _require_on()
    try:
        row, question = question_inbox.ask_detail(ask_id, user=user)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    return _out(row, question, can_pass_on=question_inbox.may_pass_on(user, row, question))


@router.post("/{ask_id}/answer", response_model=QuestionAskOut)
def answer_my_question_ask(
    ask_id: str, body: QuestionAskAnswerIn, user: dict = Depends(require_person_credential)
) -> QuestionAskOut:
    """Answer a question you were asked. The look-alikes named in `merge_question_ids` are merged into it first
    (each must be one of the ask's look-alikes, `422 not_a_suggested_merge` otherwise), so the answer closes them
    all. The answer is recorded as a memory signal and reaches review as a proposal, with the usual checks and
    approval policy; nothing is written to memory here. `409 ask_settled` once the ask is answered, passed on,
    dismissed or expired."""
    _require_on()
    try:
        row = question_inbox.answer(ask_id, user=user, text=body.answer, merge_question_ids=body.merge_question_ids)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(
        user,
        "memory.question_ask_answered",
        ask_id,
        {"answer_signal_id": row.get("answer_signal_id"), "merged": len(body.merge_question_ids)},
    )
    return _out(row)


@router.post("/{ask_id}/not-me", response_model=QuestionAskOut)
def pass_my_question_ask(ask_id: str, user: dict = Depends(require_person_credential)) -> QuestionAskOut:
    """Say you are not the person to answer. You are not asked this question again, and it goes to the next
    person likely to know: a metric owner, someone who taught on its topic, its domain's curators, then admins."""
    _require_on()
    try:
        row = question_inbox.not_me(ask_id, user_id=user["id"])
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.question_ask_passed", ask_id, {})
    return _out(row)


@router.post("/{ask_id}/dismissal", response_model=QuestionAskOut)
def dismiss_my_question_ask(
    ask_id: str, body: QuestionAskDismissIn, user: dict = Depends(require_person_credential)
) -> QuestionAskOut:
    """Dismiss the question as not a real question or not worth keeping. It closes for everyone, as an admin's
    dismissal does, and an admin can reopen it."""
    _require_on()
    try:
        row = question_inbox.dismiss(ask_id, user=user, note=body.note)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.question_ask_dismissed", ask_id, {})
    return _out(row)


@router.post("/{ask_id}/decision-owners", response_model=QuestionAskPassedOut)
def pass_my_question_ask_to_owners(
    ask_id: str, body: QuestionAskPassOnIn, user: dict = Depends(require_person_credential)
) -> QuestionAskPassedOut:
    """Ask the Decision Owners of the question's domain to decide a question you were asked as one of its curators,
    with a short reason. It becomes a Decision Request routed to them (or joins the one already open for it), shown
    first in their list, and nobody else is asked it while that request is open. An open request with no domain moves
    to the question's domain and gets the reason added; one in another domain answers `409 request_routed_elsewhere`.
    Only a curator of the question's domain (`403 not_a_curator`); `409 ask_settled` once the ask is settled. Needs question asks and business-owner
    routing on (`memory_question_routing`, `memory_business_owner_routing`) and company decisions on,
    `404 not_found` otherwise."""
    _require_on()
    try:
        row, request = question_inbox.pass_on(ask_id, user=user, reason=body.reason)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(
        user,
        "memory.question_ask_passed_to_owners",
        ask_id,
        {"decision_request_id": request["id"], "domain_id": request["domain_id"], "reason": request["context"]},
    )
    return QuestionAskPassedOut(**_out(row).model_dump(), decision_request_id=str(request["id"]))
