from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any, Literal, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

from app.api.certified_queries import readable_certified_queries
from app.api.metric_catalog import build_catalog
from app.auth.access import require_admin
from app.auth.dependencies import _get_db, require_human_credential
from app.instance_config import get_metric_governance_enabled
from app.switches import switch_value
from src.audit_helpers import log_safe
from src.brain_score import service
from src.brain_score.service import UNSET, BrainScoreRefusal
from src.repositories import brain_score_repo

T = TypeVar("T")

ID_MAX = 256
DEFINITIONS_SHOWN = 20
_PATH_KINDS = ("certified_query", "metric")
_UNKNOWN_DEFINITION = "Pick a certified query or metric that exists."


def _require_brain_score() -> None:
    if not switch_value("brain_score"):
        raise HTTPException(
            status_code=404,
            detail={"error": "brain_score_disabled", "message": "Brain Score is switched off on this instance."},
        )


def _require_postgres() -> None:
    brain_score_repo()


router = APIRouter(
    prefix="/api/admin/brain-score",
    tags=["brain-score"],
    dependencies=[Depends(require_admin), Depends(_require_brain_score), Depends(_require_postgres)],
)


def _refusal(exc: BrainScoreRefusal, where: str) -> HTTPException:
    if exc.field:
        loc: list[str] = [where, *exc.field.split(".")]
        if exc.persona_id and exc.persona_id not in loc:
            loc.append(exc.persona_id)
        return HTTPException(status_code=422, detail=[{"loc": loc, "msg": exc.message, "type": exc.code}])
    detail = {"error": exc.code, "message": exc.message}
    if exc.persona_id:
        detail["persona_id"] = exc.persona_id
    if exc.run_id:
        detail["run_id"] = exc.run_id
    return HTTPException(status_code=exc.status, detail=detail)


def _served(action: Callable[[], T], where: str = "body") -> T:
    try:
        return action()
    except BrainScoreRefusal as exc:
        raise _refusal(exc, where) from None


class BrainScoreSetCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(max_length=service.TITLE_MAX)


class BrainScoreSetRenameIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, max_length=service.TITLE_MAX)


class BrainScoreTrustedPathIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["certified_query", "metric"]
    id: str = Field(min_length=1, max_length=ID_MAX)

    @model_validator(mode="before")
    @classmethod
    def _known_shape(cls, value: Any) -> Any:
        if not isinstance(value, dict) or set(value) != {"kind", "id"}:
            raise PydanticCustomError("unknown_definition", _UNKNOWN_DEFINITION)
        ident = value["id"]
        if value["kind"] not in _PATH_KINDS or not isinstance(ident, str) or not ident or len(ident) > ID_MAX:
            raise PydanticCustomError("unknown_definition", _UNKNOWN_DEFINITION)
        return value


PersonaId = Annotated[str, Field(min_length=1, max_length=ID_MAX)]
ExpectedText = Annotated[str, Field(max_length=service.EXPECTED_MAX)]


class BrainScoreQuestionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(max_length=service.QUESTION_MAX)
    expected_text: str | None = Field(default=None, max_length=service.EXPECTED_MAX)
    per_persona: dict[PersonaId, ExpectedText] = Field(default_factory=dict, max_length=service.MAX_PERSONAS)
    persona_ids: list[PersonaId] = Field(max_length=service.MAX_PERSONAS)
    trusted_path: BrainScoreTrustedPathIn | None = None


class BrainScoreQuestionCreateIn(BrainScoreQuestionIn):
    repeats: int = Field(default=1, ge=service.REPEATS_MIN, le=service.REPEATS_MAX)


class BrainScoreQuestionEditIn(BrainScoreQuestionIn):
    repeats: int | None = Field(default=None, ge=service.REPEATS_MIN, le=service.REPEATS_MAX)
    versions: dict[PersonaId, int] = Field(default_factory=dict, max_length=service.MAX_PERSONAS)
    remove_persona_ids: list[PersonaId] = Field(default_factory=list, max_length=service.MAX_PERSONAS)


class BrainScoreReorderIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[Annotated[str, Field(max_length=ID_MAX)]] = Field(max_length=service.MAX_QUESTIONS)


class BrainScorePersonaIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str = Field(min_length=1, max_length=ID_MAX)
    label: str | None = Field(default=None, max_length=service.LABEL_MAX)


class BrainScoreSetOut(BaseModel):
    id: str
    title: str
    pinned: bool
    archived_at: datetime | None
    created_by: str
    created_at: datetime
    updated_at: datetime


class BrainScoreAttentionOut(BaseModel):
    leaks: int
    open_drifts: int


class BrainScoreSetAttentionOut(BrainScoreAttentionOut):
    incomplete: bool


class BrainScoreSummaryOut(BaseModel):
    set_id: str
    title: str
    score: int | None
    change: int | None
    needs_attention: BrainScoreAttentionOut


class BrainScoreSetRowOut(BaseModel):
    id: str
    title: str
    question_count: int
    persona_count: int
    score: int | None
    change: int | None
    complete: bool
    access: list[int] | None
    needs_attention: BrainScoreSetAttentionOut
    last_run_at: datetime | None
    last_run_cost_usd: float | None
    pinned: bool
    archived_at: datetime | None


class BrainScoreSetListOut(BaseModel):
    data: list[BrainScoreSetRowOut]
    has_more: bool
    next_cursor: str | None


class BrainScoreTrustedPathOut(BaseModel):
    kind: Literal["certified_query", "metric"]
    id: str
    name: str


class BrainScoreExpectationOut(BaseModel):
    persona_id: str
    version: int
    expected_text: str | None = None
    checks_summary: str | None = None
    content_hidden: bool | None = None


class BrainScoreQuestionOut(BaseModel):
    id: str
    position: int
    question: str
    repeats: int
    trusted_path: BrainScoreTrustedPathOut | None
    expectations: list[BrainScoreExpectationOut]


class BrainScorePersonaOut(BaseModel):
    id: str
    user_id: str
    label: str | None
    reach_note: str | None
    may_view: bool
    run_blocked_reason: str | None


class BrainScoreCostOut(BaseModel):
    next_estimate_usd: float | None
    next_answers: int | None
    per_answer_usd: float | None
    budget_usd: float
    last_run_usd: float | None
    month_usd: float | None


class BrainScoreCoverageOut(BaseModel):
    done: int
    ended: int = 0
    planned: int


class BrainScoreRunOut(BaseModel):
    id: str
    set_id: str
    status: str
    stop_reason: str | None
    score: int | None
    change: int | None
    complete: bool
    coverage: BrainScoreCoverageOut
    leaks: int
    open_drifts: int
    cost_usd: float | None
    budget_usd: float | None
    estimate_usd: float | None
    started_at: datetime | None
    finished_at: datetime | None
    started_by: str
    started_by_name: str | None


class BrainScoreSetDetailOut(BaseModel):
    set: BrainScoreSetOut
    questions: list[BrainScoreQuestionOut]
    personas: list[BrainScorePersonaOut]
    cost: BrainScoreCostOut
    runs: list[BrainScoreRunOut]


class BrainScorePersonOut(BaseModel):
    user_id: str
    name: str | None
    email: str | None


class BrainScorePeopleListOut(BaseModel):
    data: list[BrainScorePersonOut]
    has_more: bool
    next_cursor: str | None


class BrainScoreDefinitionOut(BaseModel):
    kind: Literal["certified_query", "metric"]
    id: str
    name: str


class BrainScoreDefinitionListOut(BaseModel):
    data: list[BrainScoreDefinitionOut]
    has_more: bool
    next_cursor: str | None
    approved_only: bool


def _path_sent(body: BrainScoreQuestionIn) -> dict | None:
    return body.trusted_path.model_dump() if body.trusted_path else None


@router.get("/summary", response_model=BrainScoreSummaryOut | None)
def get_summary(admin: dict = Depends(require_admin)):
    """The headline set's title, score, change and what needs attention (the Brain menu line).

    The headline set is the pinned set; with none pinned, the set with the most recently finished run, else the
    oldest set. Null when there is no unarchived set.
    """
    return service.summary(admin)


@router.get("/sets", response_model=BrainScoreSetListOut)
def list_sets(archived: bool = False, admin: dict = Depends(require_admin)):
    """Every Brain Score set (archived ones with `archived=true`), each with its newest run's score."""
    rows = service.list_sets(admin, archived=archived)
    return {"data": rows, "has_more": False, "next_cursor": None}


@router.post("/sets", response_model=BrainScoreSetOut, status_code=201)
def create_set(body: BrainScoreSetCreateIn, admin: dict = Depends(require_admin)):
    """Create an empty Brain Score set."""
    created = _served(lambda: service.create_set(admin, body.title))
    log_safe(
        user_id=admin["id"],
        action="brain_score_set.create",
        resource=f"brain_score_set:{created['id']}",
        result="success",
    )
    return created


@router.get("/sets/{set_id}", response_model=BrainScoreSetDetailOut, response_model_exclude_unset=True)
def get_set(set_id: str, admin: dict = Depends(require_admin)):
    """One set with its questions, personas, cost and newest runs.

    An expected answer of a persona the caller may not view as carries `content_hidden` and no content fields.
    """
    return _served(lambda: service.set_detail(admin, set_id))


@router.patch("/sets/{set_id}", response_model=BrainScoreSetOut)
def rename_set(set_id: str, body: BrainScoreSetRenameIn, admin: dict = Depends(require_admin)):
    """Rename a set; an archived set refuses with 409 `set_archived`."""
    if body.title is None:
        return _served(lambda: service.get_writable_set(admin, set_id))
    title = body.title
    return _served(lambda: service.rename_set(admin, set_id, title))


@router.post("/sets/{set_id}/archive", response_model=BrainScoreSetOut)
def archive_set(set_id: str, admin: dict = Depends(require_admin)):
    """Archive a set; it keeps its history and can be unarchived."""
    return _served(lambda: service.archive_set(admin, set_id))


@router.post("/sets/{set_id}/unarchive", response_model=BrainScoreSetOut)
def unarchive_set(set_id: str, admin: dict = Depends(require_admin)):
    """Bring an archived set back."""
    return _served(lambda: service.unarchive_set(admin, set_id))


@router.post("/sets/{set_id}/pin", response_model=BrainScoreSetOut)
def pin_set(set_id: str, admin: dict = Depends(require_admin)):
    """Pin a set: its score is the one the Brain menu shows."""
    return _served(lambda: service.pin_set(admin, set_id))


@router.post(
    "/sets/{set_id}/questions",
    response_model=BrainScoreQuestionOut,
    response_model_exclude_unset=True,
    status_code=201,
)
def add_question(set_id: str, body: BrainScoreQuestionCreateIn, admin: dict = Depends(require_admin)):
    """Add a question with its expected answer for each persona who asks it; checks are derived on save."""
    created = _served(
        lambda: service.add_question(
            admin,
            set_id,
            question=body.question,
            expected_text=body.expected_text,
            per_persona=body.per_persona,
            persona_ids=body.persona_ids,
            trusted_path=_path_sent(body),
            repeats=body.repeats,
        )
    )
    log_safe(
        user_id=admin["id"],
        action="brain_score_question.create",
        resource=f"brain_score_question:{created['id']}",
        params={
            "set_id": set_id,
            "persona_count": len(created["expectations"]),
            "trusted_path_kind": body.trusted_path.kind if body.trusted_path else None,
        },
        result="success",
    )
    return created


@router.post("/sets/{set_id}/questions/reorder", status_code=204, response_class=Response)
def reorder_questions(set_id: str, body: BrainScoreReorderIn, admin: dict = Depends(require_admin)):
    """Put the set's questions in a new order; `ids` lists every question exactly once."""
    _served(lambda: service.reorder_questions(admin, set_id, body.ids))
    return Response(status_code=204)


@router.patch("/questions/{question_id}", response_model=BrainScoreQuestionOut, response_model_exclude_unset=True)
def edit_question(question_id: str, body: BrainScoreQuestionEditIn, admin: dict = Depends(require_admin)):
    """Edit a question and its expected answers.

    `persona_ids` adds or keeps people who ask; a person leaves the question only when listed in
    `remove_persona_ids`, so a person missing from an older form is never removed.
    Send `versions` for each expected answer you change; a newer save answers 409 `expectation_changed`.
    A missing `trusted_path` keeps it, null clears it. Expected answers of personas you may not view as stay untouched,
    so rewording the question while one of them has an expected answer answers 403 `hidden_expectations`.
    """
    trusted_path = _path_sent(body) if "trusted_path" in body.model_fields_set else UNSET
    return _served(
        lambda: service.edit_question(
            admin,
            question_id,
            question=body.question,
            expected_text=body.expected_text,
            per_persona=body.per_persona,
            persona_ids=body.persona_ids,
            trusted_path=trusted_path,
            repeats=body.repeats,
            versions=body.versions,
            remove_persona_ids=body.remove_persona_ids,
        )
    )


@router.delete("/questions/{question_id}", status_code=204, response_class=Response)
def remove_question(question_id: str, admin: dict = Depends(require_admin)):
    """Remove a question from its set (archived, so past runs keep it)."""
    _served(lambda: service.remove_question(admin, question_id))
    return Response(status_code=204)


@router.post("/sets/{set_id}/personas", response_model=BrainScorePersonaOut, status_code=201)
def add_persona(
    set_id: str,
    body: BrainScorePersonaIn,
    admin: dict = Depends(require_admin),
    _human: dict = Depends(require_human_credential),
):
    """Add a person whose access a run uses; 403 `persona_not_permitted` unless the caller may view as them."""
    created = _served(lambda: service.add_persona(admin, set_id, body.user_id, body.label))
    log_safe(
        user_id=admin["id"],
        action="brain_score_persona.add",
        resource=f"brain_score_persona:{created['id']}",
        params={"set_id": set_id},
        result="success",
    )
    return created


@router.delete("/personas/{persona_id}", status_code=204, response_class=Response)
def remove_persona(persona_id: str, admin: dict = Depends(require_admin)):
    """Remove a persona from its set; their expected answers stay for past runs."""
    _served(lambda: service.remove_persona(admin, persona_id))
    return Response(status_code=204)


@router.get("/people", response_model=BrainScorePeopleListOut)
def find_people(q: str = Query("", max_length=service.QUERY_MAX), admin: dict = Depends(require_admin)):
    """Active people the caller may view as, matching `q` by name or email (at most 20; the persona picker)."""
    people, has_more = _served(lambda: service.find_people(admin, q), where="query")
    return {"data": people, "has_more": has_more, "next_cursor": None}


@router.get("/definitions", response_model=BrainScoreDefinitionListOut)
def find_definitions(
    request: Request,
    q: str = Query("", max_length=service.QUERY_MAX),
    exact: bool = Query(False),
    admin: dict = Depends(require_admin),
    conn: Any = Depends(_get_db),
):
    """Definitions matching `q` for the Should use picker, at most 20.

    With metric governance on (`approved_only`), only approved metrics and certified queries are
    listed; with it off, every readable metric is. With `exact=true` only definitions named exactly
    `q` (ignoring case) are listed, filtered before the cut.
    """
    governed = get_metric_governance_enabled()
    search = None if exact else (q or None)
    catalog = build_catalog(
        request,
        admin,
        conn,
        category=None,
        view="summary",
        include=set(),
        q=search,
        domain=None,
        source=None,
        owner=None,
        state="approved" if governed else None,
        preset=None,
    )
    found = [
        {"kind": "metric", "id": m["id"], "name": m.get("display_name") or m.get("name") or m["id"]}
        for m in catalog["metrics"]
    ]
    if governed:
        found += [
            {"kind": "certified_query", "id": query["id"], "name": query["title"]}
            for query, _ in readable_certified_queries(admin, conn, q=search, state="certified")
        ]
    if exact:
        found = [d for d in found if d["name"].casefold() == q.strip().casefold()]
    found.sort(key=lambda d: (d["name"].casefold(), d["kind"], d["id"]))
    return {
        "data": found[:DEFINITIONS_SHOWN],
        "has_more": len(found) > DEFINITIONS_SHOWN,
        "next_cursor": None,
        "approved_only": governed,
    }


class BrainScoreStoryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[dict[str, Any]] = Field(max_length=30)


class BrainScoreStoryPersonaOut(BaseModel):
    id: str
    label: str | None = None


class BrainScoreStoryStepOut(BaseModel):
    position: int
    kind: Literal["chat", "brain"]
    persona: BrainScoreStoryPersonaOut | None = None
    messages: list[dict[str, str]] | None = None
    to: str | None = None
    checks: list[dict[str, Any]] = []


class BrainScoreStoryOut(BaseModel):
    set_id: str
    digest: str
    updated_by: str
    updated_at: datetime
    steps: list[BrainScoreStoryStepOut]


def _story_or_404(set_id: str) -> dict:
    from src.brain_score import story

    found = story.read_story(set_id)
    if found is None:
        raise BrainScoreRefusal(404, "story_not_found", "This set has no story.")
    return found


@router.get("/sets/{set_id}/story", response_model=BrainScoreStoryOut, response_model_exclude_none=True)
def get_story(set_id: str, admin: dict = Depends(require_admin)):
    """The set's story: the chats its personas say and the Brain steps a run plays before the questions.

    404 `story_not_found` when the set has none.
    """
    return _served(lambda: _story_or_404(set_id))


@router.put("/sets/{set_id}/story", response_model=BrainScoreStoryOut, response_model_exclude_none=True)
def set_story(set_id: str, body: BrainScoreStoryIn, admin: dict = Depends(require_admin)):
    """Replace the set's story.

    Each step is `{"chat": {"persona", "messages": [{"role", "content"}]}}` or `{"brain": {"to"}}`, with optional
    `checks`. A persona is named by its id or label and must be one of the set's. A story starts with a chat; a
    brain step runs the Brain over the chats since the previous one, up to `to` (`analyse`, `capture`, `propose`,
    `judge`, `store` or `page`, default `store`), and a story that ends on a chat gets one. A check is one of
    `proposal`, `held`, `stored`, `support`, `decision_request`, `card` or `page`. An invalid story answers 422
    `invalid_story` with the path of the first problem.
    """
    from src.brain_score import story

    document = body.model_dump()
    return _served(lambda: story.save_story(admin, set_id, document))


@router.delete("/sets/{set_id}/story", status_code=204, response_class=Response)
def remove_story(set_id: str, admin: dict = Depends(require_admin)):
    """Remove the set's story; its runs ask only the questions again."""
    from src.brain_score import story

    if not _served(lambda: story.remove_story(admin, set_id)):
        raise _refusal(BrainScoreRefusal(404, "story_not_found", "This set has no story."), "path")
    return Response(status_code=204)
