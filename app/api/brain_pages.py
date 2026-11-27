from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.memory_review import MemoryEvaluationSummaryOut, NeedsPerson
from app.artifacts.access import require_artifact_level
from app.auth.dependencies import get_current_user, require_person_credential


def _require_brain_pages(_user: dict = Depends(get_current_user)) -> None:
    from src.brain_pages.sync import enabled

    if not enabled():
        raise HTTPException(status_code=404, detail="Not Found")


router = APIRouter(prefix="/api/brain-pages", tags=["brain-pages"])


class BrainPageSuggestionOut(BaseModel):
    proposal_id: str
    item_id: str | None
    action: str
    proposed_statement: str | None
    current_statement: str | None
    check_state: str
    evaluation: MemoryEvaluationSummaryOut | None = Field(
        None, description="The proposal's latest check evaluation, as Review shows it; null before any check ran."
    )
    needs_person: NeedsPerson | None = Field(
        None, description="Why its checks wait for a person, as Review's `needs_person`; null otherwise."
    )


class BrainPageSuggestionsOut(BaseModel):
    suggestions: list[BrainPageSuggestionOut]


class BrainSourceOut(BaseModel):
    who: str | None
    when: datetime | None
    their_words: str | None = Field(
        None, description="What they said; null unless the caller curates the item or is an admin."
    )
    conversation_url: str | None = Field(
        None, description="Where the caller may open the conversation; null when they may not."
    )


class BrainSourceCardOut(BaseModel):
    sources: list[BrainSourceOut]
    review_url: str | None = Field(
        None, description="The item in Review; only for an admin or a curator of one of the item's domains."
    )


class BrainSentenceOut(BaseModel):
    id: str
    text: str


class BrainSentencesOut(BaseModel):
    sentences: list[BrainSentenceOut] = Field(description="The page's sentences in page order.")


SENTENCE_ID = re.compile(r"^bs_[0-9a-f]{16}$")


@router.get("/pages/{artifact_id}/sentences", response_model=BrainSentencesOut)
def page_sentences(
    request: Request,
    revision: int | None = Query(None, ge=1),
    _on: None = Depends(_require_brain_pages),
    found: tuple = Depends(require_artifact_level("read")),
) -> BrainSentencesOut:
    from src.brain_pages.access import version_shown
    from src.brain_pages.cards import page_sentences as sentences_of

    require_person_credential(request, found[0])
    rows = sentences_of(found[1], revision) if version_shown(found[0], found[1], revision) else None
    if rows is None:
        raise HTTPException(status_code=404, detail="Not Found")
    return BrainSentencesOut.model_validate({"sentences": rows})


@router.get("/pages/{artifact_id}/sentences/{sentence_id}", response_model=BrainSourceCardOut)
def source_card(
    request: Request,
    sentence_id: str,
    revision: int | None = Query(None, ge=1),
    _on: None = Depends(_require_brain_pages),
    found: tuple = Depends(require_artifact_level("read")),
) -> BrainSourceCardOut:
    from src.brain_pages.access import version_shown
    from src.brain_pages.cards import source_card as card_for

    person = require_person_credential(request, found[0])
    shown = SENTENCE_ID.match(sentence_id) and version_shown(found[0], found[1], revision)
    card = card_for(person, found[1], sentence_id, revision) if shown else None
    if card is None:
        raise HTTPException(status_code=404, detail="Not Found")
    return BrainSourceCardOut.model_validate(card)


def _decider(user: dict) -> Any:
    from app.api.memory_review import proposal_reviewer

    try:
        return proposal_reviewer(user)
    except HTTPException:
        return None


@router.get("/pages/{artifact_id}/suggestions", response_model=BrainPageSuggestionsOut)
def page_suggestions(
    request: Request,
    _on: None = Depends(_require_brain_pages),
    found: tuple = Depends(require_artifact_level("read")),
) -> BrainPageSuggestionsOut:
    from app.auth.system_users import is_brain_artifact
    from src.brain_pages.panel import page_suggestions as suggestions_for

    user = require_person_credential(request, found[0])
    artifact = found[1]
    if not is_brain_artifact(artifact):
        raise HTTPException(status_code=404, detail="Not Found")
    reviewer = _decider(user)
    rows = suggestions_for(str(artifact["id"]), reviewer.may_decide if reviewer is not None else lambda _row: False)
    if rows is None:
        return BrainPageSuggestionsOut(suggestions=[])
    return BrainPageSuggestionsOut.model_validate({"suggestions": _with_checks(rows)})


def _with_checks(rows: list[dict]) -> list[dict]:
    from app.api.memory_review import _evaluation, _needs_person
    from src.brain_pages.load import org_reader
    from src.repositories import improvement_proposals_repo, memory_checks_repo

    ids = [str(r["proposal_id"]) for r in rows]
    if not ids:
        return rows
    evaluations = memory_checks_repo().latest_evaluations(ids, reader=org_reader())
    payloads = {
        str(p["id"]): p.get("payload") or {} for p in improvement_proposals_repo().by_ids(ids, reader=org_reader())
    }
    return [
        {
            **r,
            "evaluation": _evaluation(evaluations.get(str(r["proposal_id"]))),
            "needs_person": _needs_person(payloads.get(str(r["proposal_id"]), {})),
        }
        for r in rows
    ]
