from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import require_admin
from app.auth.dependencies import require_person_credential
from app.services.admin_queue_notify import refreshes_admin_queue
from src.audit_helpers import log_safe
from src.corporate_memory.open_questions import (
    OpenQuestion,
    OpenQuestionError,
    answer_open_question,
    dismiss_open_question,
    get_open_question,
    list_open_questions,
    reopen_open_question,
)

router = APIRouter(prefix="/api/memory/open-questions", tags=["memory"])


class OpenQuestionSampleOut(BaseModel):
    source: str
    thread_id: str
    conversation_end: str | None


class OpenQuestionTopicOut(BaseModel):
    topic_id: str
    topic_name: str | None
    conversations: int


class OpenQuestionOut(BaseModel):
    question_id: str
    subject: str
    status: Literal["open", "answered", "dismissed", "decided"]
    reopened: bool
    signals: int
    distinct_users: int
    conversations: int
    versions: dict[str, int]
    topics: list[OpenQuestionTopicOut]
    paraphrases: list[str]
    first_seen_at: str | None
    last_seen_at: str | None
    samples: list[OpenQuestionSampleOut]
    decided_by: str | None
    decided_at: str | None
    answer_signal_id: str | None
    note: str | None
    decision_id: str | None
    decision_title: str | None


class OpenQuestionListResponse(BaseModel):
    questions: list[OpenQuestionOut]


class OpenQuestionAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(..., min_length=1, max_length=4000)


class OpenQuestionDismissIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(None, max_length=2000)


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else value


def _decision_titles(questions: list[OpenQuestion]) -> dict[str, str]:
    ids = [q.decision_id for q in questions if q.decision_id]
    if not ids:
        return {}
    from src.repositories import company_decisions_repo

    return {decision_id: row["title"] for decision_id, row in company_decisions_repo().get_many(ids).items()}


def _out(question: OpenQuestion, titles: dict[str, str] | None = None) -> OpenQuestionOut:
    if titles is None:
        titles = _decision_titles([question])
    return OpenQuestionOut(
        question_id=question.question_id,
        subject=question.subject,
        status=question.status,
        reopened=question.reopened,
        signals=question.signals,
        distinct_users=question.distinct_users,
        conversations=question.conversations,
        versions=question.versions,
        topics=[OpenQuestionTopicOut(**topic) for topic in question.topics],
        paraphrases=question.paraphrases,
        first_seen_at=_iso(question.first_seen_at),
        last_seen_at=_iso(question.last_seen_at),
        samples=[
            OpenQuestionSampleOut(
                source=str(s.get("source") or ""),
                thread_id=str(s.get("thread_id") or ""),
                conversation_end=_iso(s.get("conversation_end")),
            )
            for s in question.samples
        ],
        decided_by=question.decided_by,
        decided_at=_iso(question.decided_at),
        answer_signal_id=question.answer_signal_id,
        note=question.note,
        decision_id=question.decision_id,
        decision_title=titles.get(question.decision_id) if question.decision_id else None,
    )


def _error(exc: OpenQuestionError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code})


def _audit(user: dict, action: str, question_id: str, params: dict[str, Any]) -> None:
    log_safe(
        user_id=user["id"],
        action=action,
        resource=f"memory_open_question:{question_id}",
        params=params,
        result="success",
    )


@router.get("", response_model=OpenQuestionListResponse)
def list_memory_open_questions(
    include_decided: bool = Query(False),
    limit: int = Query(50, ge=1, le=200),
    _user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionListResponse:
    """Open knowledge questions: what people needed the organisation to have decided, and it had not.

    Each question gathers the `knowledge_missing` memory signals whose wording matches once case and spacing are
    ignored, most-asked first. An answered, dismissed or decided
    question is open again (`reopened`) when a conversation the decision did not consider asks it. Pass
    `include_decided=true` to list answered, dismissed and decided questions too. A decided question names the
    company decision that answered it (`decision_id`, `decision_title`). Admin only.
    """
    try:
        questions = list_open_questions(include_decided=include_decided, limit=limit)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    titles = _decision_titles(questions)
    return OpenQuestionListResponse(questions=[_out(q, titles) for q in questions])


@router.post("/{question_id}/answer", response_model=OpenQuestionOut)
@refreshes_admin_queue
def answer_memory_open_question(
    question_id: str,
    body: OpenQuestionAnswerIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionOut:
    """Answer an open knowledge question. Admin only.

    The answer is recorded as a memory signal (origin `open_question`) and a direct improvement run is queued, so
    it reaches review as an improvement proposal like any taught fact; nothing is written to memory here. Contact
    details in the answer are masked before it is stored. A question that is already answered or dismissed answers
    `409 question_decided` until it is reopened.
    """
    try:
        question = answer_open_question(question_id, answer=body.answer, actor_id=user["id"])
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_question_answered", question_id, {"answer_signal_id": question.answer_signal_id})
    return _out(question)


@router.put("/{question_id}/dismissal", response_model=OpenQuestionOut)
@refreshes_admin_queue
def dismiss_memory_open_question(
    question_id: str,
    body: OpenQuestionDismissIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionOut:
    """Dismiss an open knowledge question, with an optional note. Admin only.

    It comes back as open when a conversation the dismissal did not consider asks it again.
    """
    try:
        question = dismiss_open_question(question_id, actor_id=user["id"], note=body.note)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_question_dismissed", question_id, {"note": body.note})
    return _out(question)


@router.delete("/{question_id}/dismissal", status_code=204)
@refreshes_admin_queue
def reopen_memory_open_question(
    question_id: str,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> Response:
    """Reopen an answered or dismissed open knowledge question. Admin only."""
    try:
        reopen_open_question(question_id)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_question_reopened", question_id, {})
    return Response(status_code=204)


class OpenQuestionConversationOut(BaseModel):
    source: str
    thread_id: str
    conversation_end: str | None
    prompt_version: int
    topic_id: str | None
    topic_name: str | None


class OpenQuestionGroupOut(BaseModel):
    question_ids: list[str]
    signals: int
    distinct_users: int
    conversations: int


class OpenQuestionDetailOut(BaseModel):
    question: OpenQuestionOut
    conversations: list[OpenQuestionConversationOut]
    paraphrase_group: OpenQuestionGroupOut


@router.get("/{question_id}", response_model=OpenQuestionDetailOut)
def get_memory_open_question(
    question_id: str,
    _user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionDetailOut:
    """One open knowledge question with its history: its most recent conversations across signals prompt versions
    (newest first, at most 200; `question.conversations` is the full count) with the prompt version that read
    each and its Conversation Topic, the
    Conversation Topics it recurs in, and the paraphrases it is merged with. Paraphrases are questions whose
    conversations share a dominant Conversation Topic and whose wording overlaps; `paraphrase_group` counts the
    whole group. Admin only; `404 question_not_found` for an unknown id.
    """
    try:
        detail = get_open_question(question_id)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    question = _out(detail.question)
    return OpenQuestionDetailOut(
        question=question,
        conversations=[
            OpenQuestionConversationOut(**{**row, "conversation_end": _iso(row["conversation_end"])})
            for row in detail.conversations
        ],
        paraphrase_group=OpenQuestionGroupOut(
            question_ids=sorted([question.question_id, *question.paraphrases]),
            signals=detail.group_signals,
            distinct_users=detail.group_distinct_users,
            conversations=detail.group_conversations,
        ),
    )
