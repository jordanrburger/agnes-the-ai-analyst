from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from app.auth.access import require_admin
from app.auth.dependencies import require_person_credential
from app.auth.super_admin import can_read_transcripts, require_transcript_access
from app.services.admin_queue_notify import refreshes_admin_queue
from src.audit_helpers import log_safe
from src.corporate_memory.curation import curated_domain_ids, explicit_curated_domain_ids
from src.corporate_memory.curator_routing import routing_on
from src.corporate_memory.open_questions import (
    OpenQuestion,
    OpenQuestionError,
    answer_open_question,
    confirm_suggested_domains,
    dismiss_open_question,
    find_open_question,
    get_open_question,
    list_domain_questions,
    merge_open_questions,
    open_question_page,
    reopen_open_question,
    set_open_question_domain,
    split_open_question,
    unsplit_open_question,
)
from src.corporate_memory.question_decide import askers, decide_on, draft_answer, resolve
from src.corporate_memory.who_decides import curators_of

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/memory/open-questions", tags=["memory"], dependencies=[Depends(require_transcript_access)]
)
curated_router = APIRouter(prefix="/api/memory/curated-questions", tags=["memory"])


class OpenQuestionSampleOut(BaseModel):
    source: str
    thread_id: str
    conversation_end: str | None


class OpenQuestionTopicOut(BaseModel):
    topic_id: str
    topic_name: str | None
    conversations: int
    finding_id: str | None = Field(
        None,
        description="The open Topic Finding for recurring missing knowledge on this Topic or its Category, when "
        "Topic Findings are on. Questions in a flagged Topic sort first.",
    )


class OpenQuestionWordingOut(BaseModel):
    question_id: str
    subject: str
    status: Literal["open", "answered", "dismissed", "decided"]
    signals: int
    distinct_users: int
    conversations: int
    last_seen_at: str | None
    split: bool


class OpenQuestionSuggestionOut(BaseModel):
    question_id: str
    subject: str


class OpenQuestionGapOut(BaseModel):
    gap_id: str
    title: str


class OpenQuestionOwnerOut(BaseModel):
    user_id: str
    name: str


class OpenQuestionDomainOut(BaseModel):
    domain_id: str
    name: str
    owners: list[OpenQuestionOwnerOut]
    curators: list[OpenQuestionOwnerOut] = Field(
        default_factory=list,
        description="The domain's memory curators, listed while curator review tools are on. They review "
        "the domain's knowledge but hold no decision rights unless also listed in `owners`.",
    )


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
    wordings: list[OpenQuestionWordingOut]
    group_id: str | None
    split: bool
    domain: OpenQuestionDomainOut | None
    suggested_merges: list[OpenQuestionSuggestionOut]
    domain_suggested: bool = Field(
        False,
        description="True when no admin set `domain` and it was suggested from the source gaps found in the same "
        "conversations or from the wording of the domain and its knowledge. Only while curator routing is on.",
    )
    domain_confident: bool = Field(
        False,
        description="True when the suggested domain clears the confidence bar: it comes from source gaps in the same "
        "conversations whose domain a person set, or the wording covers at least "
        "`corporate_memory_v2.question_domain_coverage` of a domain's words and scores `question_domain_margin` "
        "times the runner-up. While question routing is on (`memory_question_routing`), such a domain reaches its "
        "curators without an admin confirming it, until one of them says Not me to the question.",
    )
    is_question: bool = Field(
        True,
        description="False when every wording states that something is missing rather than asks. Such entries are "
        "left out of the curated list and the open count while curator routing is on.",
    )
    linked_gaps: list[OpenQuestionGapOut] = Field(
        default_factory=list,
        description="Open source gaps found in the same conversations or worded alike, which would answer it. Only "
        "while curator routing is on.",
    )


class OpenQuestionListResponse(BaseModel):
    questions: list[OpenQuestionOut]
    total: int | None = Field(
        None,
        description="How many groups match before `limit` is applied. Set on `GET /api/memory/open-questions`.",
    )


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


def _person_name(info: dict[str, Any], user_id: str) -> str:
    return str(info.get("name") or info.get("email") or user_id)


def _domains(questions: list[OpenQuestion]) -> dict[str, OpenQuestionDomainOut]:
    ids = sorted({q.routed_domain_id for q in questions if q.routed_domain_id})
    if not ids:
        return {}
    from src.company_decisions.routing import SOURCE_DECISION_DOMAIN, owners_for
    from src.repositories import memory_domains_repo, users_repo

    domains: dict[str, OpenQuestionDomainOut] = {}
    for domain_id in ids:
        row = memory_domains_repo().get(domain_id)
        if row is None:
            continue
        routing = owners_for(domain_id)
        owner_ids = routing.user_ids if routing.source == SOURCE_DECISION_DOMAIN else []
        curator_ids = curators_of(domain_id)
        info = users_repo().get_info_by_ids([*owner_ids, *curator_ids])
        domains[domain_id] = OpenQuestionDomainOut(
            domain_id=domain_id,
            name=row["name"],
            owners=[
                OpenQuestionOwnerOut(user_id=user_id, name=_person_name(info.get(user_id) or {}, user_id))
                for user_id in owner_ids
            ],
            curators=[
                OpenQuestionOwnerOut(user_id=user_id, name=_person_name(info.get(user_id) or {}, user_id))
                for user_id in curator_ids
            ],
        )
    return domains


def _out(
    question: OpenQuestion,
    titles: dict[str, str] | None = None,
    domains: dict[str, OpenQuestionDomainOut] | None = None,
) -> OpenQuestionOut:
    if titles is None:
        titles = _decision_titles([question])
    if domains is None:
        domains = _domains([question])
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
        wordings=[
            OpenQuestionWordingOut(
                question_id=v.question_id,
                subject=v.subject,
                status=v.status,
                signals=v.signals,
                distinct_users=v.distinct_users,
                conversations=v.conversations,
                last_seen_at=_iso(v.last_seen_at),
                split=v.split,
            )
            for v in question.wordings
        ],
        group_id=question.group_id,
        split=question.split,
        domain=domains.get(question.routed_domain_id) if question.routed_domain_id else None,
        suggested_merges=[
            OpenQuestionSuggestionOut(question_id=question_id, subject=subject)
            for question_id, subject in question.suggested
        ],
        domain_suggested=question.domain_id is None and question.suggested_domain_id is not None,
        domain_confident=question.domain_id is None and question.suggested_domain_confident,
        is_question=question.is_question,
        linked_gaps=[OpenQuestionGapOut(gap_id=gap_id, title=title) for gap_id, title in question.linked_gaps],
    )


def _close_pending_asks() -> None:
    from src.corporate_memory.question_routing import asks_on

    if not asks_on():
        return
    try:
        from src.corporate_memory.question_inbox import close_settled_elsewhere

        close_settled_elsewhere()
    except Exception:
        logger.warning("closing the inbox asks of a settled question failed", exc_info=True)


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

    One row per group of paraphrased questions, most people first. A question gathers the `knowledge_missing`
    memory signals whose wording matches once case and spacing are ignored; questions join one group when their
    conversations share a dominant Conversation Topic and their wording overlaps, or when an admin merged them, and
    leave it when an admin splits one out. `wordings` lists every question in the group with its own counts; the
    group's `signals`, `distinct_users` and `conversations` count them together, and `question_id` and `subject`
    are the most-asked wording's. Answering, dismissing or deciding a group closes every question in it, and a
    later paraphrase joins the closed group. A closed group is open again (`reopened`) when a conversation no
    decision considered asks one of its questions after the decision. `domain` is the group's owning domain with
    the people who hold decision rights on it. On an open group, `suggested_merges` names the other open groups
    worded alike that were not grouped, also across Conversation Topics (sharing at least two content words
    and 60% of the shorter wording's, and neither negated where the other is not), at most six, closest
    first, then the open groups close in meaning (a stored bge-m3 embedding at cosine 0.75
    or more), for an admin to merge; nothing is merged until they do. While curator routing is on
    (`memory_curator_routing`), groups sort by distinct people, then conversations, then the longest waiting;
    `suggested_merges` names every other open group in the same cluster of alike wordings, then those close in
    meaning; a group with no domain
    set gets a suggested one (`domain_suggested`); `is_question` is false for an entry that states something is
    missing rather than asks; and `linked_gaps` names the open source gaps that would answer it. Pass
    `include_decided=true` to list answered, dismissed and decided groups too. `total` counts every matching group
    before `limit`, so a caller can tell a full page from the whole list. A decided group names the company decision that answered it (`decision_id`, `decision_title`).
    Admin only.
    """
    try:
        questions, total = open_question_page(include_decided=include_decided, limit=limit)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    titles = _decision_titles(questions)
    domains = _domains(questions)
    return OpenQuestionListResponse(questions=[_out(q, titles, domains) for q in questions], total=total)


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
    _close_pending_asks()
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
    _close_pending_asks()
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


class OpenQuestionAskerOut(BaseModel):
    user_id: str
    name: str
    times: int
    first_asked_at: str
    last_asked_at: str


class OpenQuestionAskersOut(BaseModel):
    named: list[OpenQuestionAskerOut]
    others: int = Field(
        ...,
        description="People who asked but are not named, because a signal of theirs is personal or meant for a "
        "team the viewer is not in.",
    )


class OpenQuestionDetailOut(BaseModel):
    question: OpenQuestionOut
    conversations: list[OpenQuestionConversationOut]
    paraphrase_group: OpenQuestionGroupOut
    askers: OpenQuestionAskersOut | None = Field(
        None,
        description="Who asked, while deciding in place (`memory_question_decide`) is on: each person the viewer may "
        "see with how many times and when they first and last asked, most times first.",
    )


def _askers(question: OpenQuestion, viewer_id: str) -> OpenQuestionAskersOut:
    from src.repositories import users_repo

    found = askers(question, viewer_id)
    info = users_repo().get_info_by_ids([a.user_id for a in found.named])
    return OpenQuestionAskersOut(
        named=[
            OpenQuestionAskerOut(
                user_id=a.user_id,
                name=_person_name(info.get(a.user_id) or {}, a.user_id),
                times=a.times,
                first_asked_at=a.first_asked_at.isoformat(),
                last_asked_at=a.last_asked_at.isoformat(),
            )
            for a in found.named
        ],
        others=found.others,
    )


@router.get("/{question_id}", response_model=OpenQuestionDetailOut)
def get_memory_open_question(
    question_id: str,
    _user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionDetailOut:
    """One open knowledge question's group with its history: the most recent conversations of every question in the
    group across signals prompt versions (newest first, at most 200; `question.conversations` is the full count)
    with the prompt version that read each and its Conversation Topic, and the Conversation Topics it recurs in.
    Any wording's id finds its group. `paraphrase_group` repeats the group's ids and counts. Admin only;
    `404 question_not_found` for an unknown id.
    """
    try:
        detail = get_open_question(question_id)
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    question = _out(detail.question)
    return OpenQuestionDetailOut(
        askers=_askers(detail.question, str(_user["id"])) if decide_on() else None,
        question=question,
        conversations=[
            OpenQuestionConversationOut(**{**row, "conversation_end": _iso(row["conversation_end"])})
            for row in detail.conversations
        ],
        paraphrase_group=OpenQuestionGroupOut(
            question_ids=sorted([question.question_id, *question.paraphrases]),
            signals=question.signals,
            distinct_users=question.distinct_users,
            conversations=question.conversations,
        ),
    )


class OpenQuestionMergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_ids: list[str] = Field(..., min_length=2, max_length=200)


class OpenQuestionDomainIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    domain_id: str | None


@router.post("/merge", response_model=OpenQuestionOut)
@refreshes_admin_queue
def merge_memory_open_questions(
    body: OpenQuestionMergeIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionOut:
    """Merge the groups of the listed open knowledge questions into one group. Admin only.

    The group keeps the most-asked question's id. A question split out earlier joins the group. Every question
    keeps its own decision; the group's status follows its latest decision, so merging an open question into an
    answered group closes it unless it was asked after the answer. `422 nothing_to_merge` when the ids name fewer
    than two groups, `404 question_not_found` for an unknown id.
    """
    try:
        question = merge_open_questions(body.question_ids, actor_id=user["id"])
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_questions_merged", question.question_id, {"question_ids": body.question_ids})
    return _out(question)


@router.put("/{question_id}/split", response_model=OpenQuestionOut)
@refreshes_admin_queue
def split_memory_open_question(
    question_id: str,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionOut:
    """Split one question out of its group, so it stands alone and is never grouped automatically again. Admin only.

    A question split out of a closed group is open again on its own. Returns the question on its own.
    """
    try:
        question = split_open_question(question_id, actor_id=user["id"])
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_question_split", question_id, {})
    return _out(question)


@router.delete("/{question_id}/split", status_code=204)
@refreshes_admin_queue
def unsplit_memory_open_question(
    question_id: str,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> Response:
    """Undo a split: the question may be grouped with its paraphrases again. Admin only."""
    try:
        unsplit_open_question(question_id, actor_id=user["id"])
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_question_unsplit", question_id, {})
    return Response(status_code=204)


class OpenQuestionDomainConfirmIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_ids: list[str] = Field(..., min_length=1, max_length=500)


class DomainConfirmOut(BaseModel):
    confirmed: int


@router.post("/domain-confirmations", response_model=DomainConfirmOut)
@refreshes_admin_queue
def confirm_memory_open_question_domains(
    body: OpenQuestionDomainConfirmIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> DomainConfirmOut:
    """Confirm the suggested domain of each listed open knowledge question's group, so its curators see it.

    A group with no domain set takes the domain suggested for it (`domain_suggested`); a group that already has a
    domain or has no suggestion is left as it is. `confirmed` counts the groups that took their suggestion. Admin
    only. `404 question_not_found` when none of the ids is known; `404 not_found` while curator routing
    (`memory_curator_routing`) is off.
    """
    if not routing_on():
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    try:
        confirmed = confirm_suggested_domains(body.question_ids, actor_id=user["id"])
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    log_safe(
        user_id=user["id"],
        action="memory.open_question_domains_confirmed",
        resource="memory_open_question:bulk",
        params={"question_ids": len(body.question_ids), "confirmed": confirmed},
        result="success",
    )
    return DomainConfirmOut(confirmed=confirmed)


@router.put("/{question_id}/domain", response_model=OpenQuestionOut)
def set_memory_open_question_domain(
    question_id: str,
    body: OpenQuestionDomainIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionOut:
    """Set the owning domain of an open knowledge question's group, or clear it with `null`. Admin only.

    The domain's decision-rights holders are shown as the group's owners, and a decision requested from the group
    goes to them. `422 unknown_domain` for a domain that does not exist.
    """
    try:
        question = set_open_question_domain(question_id, domain_id=body.domain_id, actor_id=user["id"])
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_question_domain_set", question_id, {"domain_id": body.domain_id})
    return _out(question)


def _decided_only_domains(user: dict, curated: set[str] | frozenset[str] | None) -> set[str]:
    from src.company_decisions.rights import owned_domain_ids
    from src.corporate_memory.question_routing import owners_on

    if curated is None or not owners_on():
        return set()
    owned = owned_domain_ids(user)
    return set() if owned is None else owned - set(curated)


def _reachable(user: dict, questions: list[OpenQuestion], decided: set[str]) -> list[OpenQuestion]:
    from src.corporate_memory.question_asks import meant_for_ids

    owned_only = [q for q in questions if q.routed_domain_id in decided]
    allowed = meant_for_ids(user, owned_only)
    return [q for q in questions if q.routed_domain_id not in decided or q.question_id in allowed]


@curated_router.get("", response_model=OpenQuestionListResponse)
def list_curated_open_questions(
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(require_person_credential),
) -> OpenQuestionListResponse:
    """The open knowledge questions in the domains you curate, for reading: an admin who may read conversation
    transcripts sees every question that has a domain, any other caller only the domains their curation grants name
    (curators already read their domains' conversation evidence). Same rows as `GET /api/memory/open-questions` without the conversations they came from (`samples` is
    empty) and without merge suggestions; answering, dismissing and every other change stay admin-only. A question
    with no domain set by an admin is not listed (a suggested domain does not count unless question asks are on and
    it clears the confidence bar, `domain_confident`), and while curator routing is
    on an entry that is not a question is left out. While business-owner routing is on
    (`memory_business_owner_routing`), a Decision Owner also sees the questions of the domains they hold decision
    rights on, limited to the questions that reach them. Needs a curation grant or, with business-owner routing on,
    decision rights (`403 not_a_curator`).
    """
    curated = curated_domain_ids(user) if can_read_transcripts(user["id"]) else explicit_curated_domain_ids(user)
    decided = _decided_only_domains(user, curated)
    if curated is not None and not curated and not decided:
        raise HTTPException(status_code=403, detail={"error": "not_a_curator"})
    questions = list_domain_questions(None if curated is None else set(curated) | decided, limit=limit)
    if decided:
        questions = _reachable(user, questions, decided)
    titles = _decision_titles(questions)
    domains = _domains(questions)
    return OpenQuestionListResponse(
        total=None,
        questions=[
            _out(q, titles, domains).model_copy(update={"samples": [], "suggested_merges": [], "linked_gaps": []})
            for q in questions
        ],
    )


class OpenQuestionDraftOut(BaseModel):
    answer: str | None
    destination: Literal["memory", "decision", "metric"] | None
    reason: str | None
    failure: Literal["no_model", "model_failed", "nothing_drafted"] | None = None


class OpenQuestionResolutionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: Literal["memory", "decision", "metric"]
    text: str = Field(..., min_length=1, max_length=2000)
    title: str | None = Field(None, max_length=200)
    metric_address: str | None = Field(None, max_length=500)


class OpenQuestionResolutionOut(BaseModel):
    question: OpenQuestionOut
    target: Literal["memory", "decision", "metric"]
    decision_id: str | None
    proposal_id: str | None
    notified: int


def _require_decide() -> None:
    if not decide_on():
        raise HTTPException(status_code=404, detail={"error": "not_found"})


DRAFT_LIMIT = "20/hour"


def _under_draft_limit(user_id: str) -> None:
    from limits import parse

    from app.auth.rate_limit import limiter

    if limiter.enabled and not limiter.limiter.hit(parse(DRAFT_LIMIT), "open_question_draft", user_id):
        raise HTTPException(status_code=429, detail={"error": "rate_limited"}, headers={"Retry-After": "60"})


@router.post("/{question_id}/draft", response_model=OpenQuestionDraftOut)
def draft_memory_open_question_answer(
    question_id: str,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionDraftOut:
    """Ask Agnes to draft an answer to an open knowledge question, with the destination it suggests. Admin only.

    One model call reads only the group's wordings, its Conversation Topics, its domain and how many people asked;
    no conversation text is sent; its cost is recorded under purpose `open_question_draft` for the caller, who
    may draft 20 times an hour (`429 rate_limited`). `destination` is `decision` for a business call or rule, `metric` for how a
    number is defined and `memory` for a fact, with a one-sentence `reason`; the admin still picks. Nothing is
    stored. On no configured model or a failed call `answer` is null and `failure` says why. `409 question_decided`
    for a closed question. `404 not_found` while deciding in place (`memory_question_decide`) is off.
    """
    _require_decide()
    _under_draft_limit(str(user["id"]))
    try:
        question = find_open_question(question_id)
        domain = _domains([question]).get(question.routed_domain_id or "")
        drafted = draft_answer(question, domain_name=domain.name if domain else None, user_id=str(user["id"]))
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(user, "memory.open_question_draft", question_id, {"drafted": drafted.answer is not None})
    return OpenQuestionDraftOut(
        answer=drafted.answer,
        destination=drafted.destination,
        reason=drafted.reason,
        failure=drafted.failure,
    )


@router.post("/{question_id}/resolution", response_model=OpenQuestionResolutionOut)
@refreshes_admin_queue
def resolve_memory_open_question(
    question_id: str,
    body: OpenQuestionResolutionIn,
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> OpenQuestionResolutionOut:
    """Decide an open knowledge question in one step and tell the people who asked. Admin only.

    `target` says where the approved `text` goes. `memory`: the answer path, a memory signal that reaches review as
    a proposal with its checks. `decision`: a company decision in the caller's name in the question's domain
    (`title` defaults to the question), which closes the question as decided; it needs decision rights on that
    domain (`403 decision_rights_required`). `metric`: a note appended to the existing metric at `metric_address`,
    proposed for semantic review (`409 feature_disabled` while annotations are off), and the question closes as
    answered. For `decision` and `metric`, every person who asked, except the caller, is notified now with their own
    wording when they can see the result; `notified` counts them. For `memory` nobody is notified yet: the askers are
    told when the proposal is applied, by a reviewer or by policy, and never if it is rejected. `409 question_decided` for a closed question or one being decided at the same
    moment. `404 not_found` while deciding in place (`memory_question_decide`) is off.
    """
    _require_decide()
    try:
        resolution = resolve(
            question_id,
            user=user,
            target=body.target,
            text=body.text,
            title=body.title,
            metric_address=body.metric_address,
        )
    except OpenQuestionError as exc:
        raise _error(exc) from exc
    _audit(
        user,
        "memory.open_question_resolved",
        question_id,
        {
            "target": resolution.target,
            "decision_id": resolution.decision_id,
            "proposal_id": resolution.proposal_id,
            "notified": resolution.notified,
        },
    )
    _close_pending_asks()
    return OpenQuestionResolutionOut(
        question=_out(resolution.question),
        target=resolution.target,
        decision_id=resolution.decision_id,
        proposal_id=resolution.proposal_id,
        notified=resolution.notified,
    )


improvements_router = APIRouter(
    prefix="/api/memory/improvements", tags=["memory"], dependencies=[Depends(require_transcript_access)]
)


class ImprovedDecisionOut(BaseModel):
    decision_id: str
    title: str
    statement: str
    domain_name: str | None
    decided_by_name: str | None
    confirmed_at: str | None
    status: str = Field(..., description="The decision's status now: `active`, `superseded` or `retired`.")


class ImprovedItemOut(BaseModel):
    proposal_id: str
    target_kind: str
    subject: str
    statement: str | None
    decided_at: str | None


class ImprovedQuestionOut(BaseModel):
    question_id: str
    subject: str
    status: str = Field(..., description="`answered` or `decided`.")
    people: int
    conversations: int
    closed_at: str
    decision_title: str | None
    reopened: bool = Field(False, description="True when the question was asked again after this closure.")


class ImprovementsOut(BaseModel):
    since: str
    until: str
    decisions: list[ImprovedDecisionOut]
    items: list[ImprovedItemOut]
    questions: list[ImprovedQuestionOut]
    questions_not_listed: int
    markdown: str


@improvements_router.get("", response_model=ImprovementsOut)
def get_memory_improvements(
    since: datetime | None = Query(None, description="Start of the period; defaults to seven days before `until`."),
    until: datetime | None = Query(None, description="End of the period, exclusive; defaults to now."),
    user: dict = Depends(require_admin),
    _person: dict = Depends(require_person_credential),
) -> ImprovementsOut:
    """The Improvement Summary: what was improved in a period, for release notes. Admin only.

    Company decisions confirmed in the period, company-wide memory items and semantic-layer proposals approved in
    it (most supported first), and open knowledge questions answered or decided in it with how many people asked
    (most first). A question whose wording names a person, pay, health, a client or another sensitive subject is
    counted in `questions_not_listed` instead of listed. At most 100 of each. `markdown` is the same summary ready
    to paste. Admins with transcript access only, like the open questions it lists. The period is at most 92 days (`422 period_too_long`, `422 empty_period`). `404 not_found` while
    deciding in place (`memory_question_decide`) is off.
    """
    from src.corporate_memory.improvements import PeriodError, improvements, period, to_markdown

    _require_decide()
    try:
        start, end = period(since, until)
    except PeriodError as exc:
        raise HTTPException(status_code=422, detail={"error": exc.code}) from exc
    found = improvements(start, end)
    log_safe(
        user_id=user["id"],
        action="memory.improvements_read",
        resource="memory_improvements",
        params={"decisions": len(found.decisions), "items": len(found.items), "questions": len(found.questions)},
        result="success",
    )
    return ImprovementsOut(
        since=start.isoformat(),
        until=end.isoformat(),
        decisions=[
            ImprovedDecisionOut(
                decision_id=row["id"],
                title=row["title"],
                statement=row["statement"],
                domain_name=row.get("domain_name"),
                decided_by_name=row.get("decided_by_name"),
                confirmed_at=_iso(row.get("confirmed_at")),
                status=row["status"],
            )
            for row in found.decisions
        ],
        items=[
            ImprovedItemOut(
                proposal_id=row["id"],
                target_kind=row["target_kind"],
                subject=row["subject"],
                statement=row.get("statement"),
                decided_at=_iso(row.get("decided_at")),
            )
            for row in found.items
        ],
        questions=[
            ImprovedQuestionOut(
                question_id=q.question_id,
                subject=q.subject,
                status=q.status,
                people=q.people,
                conversations=q.conversations,
                closed_at=q.closed_at.isoformat(),
                decision_title=q.decision_title,
                reopened=q.reopened,
            )
            for q in found.questions
        ],
        questions_not_listed=found.questions_not_listed,
        markdown=to_markdown(found),
    )
