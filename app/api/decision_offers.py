from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.memory_question_offers import _finished_turn_text, _interactive, _own_session
from app.auth.access import require_chat_access
from app.auth.dependencies import require_person_credential
from src.audit_helpers import log_safe
from src.company_decisions import offers
from src.company_decisions.open_items import _short
from src.company_decisions.errors import DecisionError

router = APIRouter(tags=["decisions"])


class ReadingOut(BaseModel):
    label: str
    statement: str
    source: str


class DecisionOfferOut(BaseModel):
    """Something the company knowledge has not settled, offered to the caller with the readings to choose from."""

    offer_id: str
    item_id: str | None = None
    kind: Literal["two_answers", "rule_vs_definition", "not_confirmed"]
    subject: str
    question: str
    readings: list[ReadingOut] = Field(default_factory=list)
    turn_id: str | None = None
    asked_by: str | None = Field(None, description="Who forwarded this to the caller, when someone did.")
    note: str | None = None
    outcome: Literal["settled", "answered", "disagreed", "not_sure", "asked", "not_me", "stopped", "closed"] | None = (
        None
    )
    reading: str | None = None
    waits_for_review: bool = False
    binding: bool = Field(
        False,
        description="True when the caller's answer becomes the company answer; otherwise it goes to the people who "
        "decide (decision owners, or curators for a fact).",
    )
    settles_by_agreement: bool = Field(
        False,
        description="True under Brain autopilot when the caller's answer is a vote that settles the item once both "
        "sides pick the same reading.",
    )


class SentTo(BaseModel):
    name: str
    channel: Literal["chat", "conversation"]


class DecisionOfferEnvelope(BaseModel):
    offer: DecisionOfferOut | None = None
    sent_to: SentTo | None = None


class DecisionOfferRequest(BaseModel):
    turn_id: str = Field(min_length=1, max_length=128)


class AnswerIn(BaseModel):
    reading: str = Field(min_length=1, max_length=16)
    note: str | None = Field(None, max_length=offers.NOTE_MAX)


class AskIn(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    note: str | None = Field(None, max_length=offers.NOTE_MAX)


class PersonOut(BaseModel):
    user_id: str
    name: str
    title: str | None = None
    reason: str


class PeopleOut(BaseModel):
    people: list[PersonOut]


class ShownIn(BaseModel):
    item_id: str = Field(min_length=1, max_length=64)
    session_id: str = Field(min_length=1, max_length=128)


class OpenItemOut(BaseModel):
    item_id: str
    kind: str
    subject: str
    question: str
    readings: list[ReadingOut]
    terms: list[str]
    settle_path: str


class OpenItemsOut(BaseModel):
    items: list[OpenItemOut]
    weekly_left: int


class PreferenceIn(BaseModel):
    enabled: bool


def _require_on() -> None:
    if not offers.on():
        raise HTTPException(status_code=404, detail={"error": "decision_offers_disabled"})


def _error(exc: DecisionError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"error": exc.code})


def _out(found: dict[str, Any] | None) -> DecisionOfferEnvelope:
    if not found:
        return DecisionOfferEnvelope()
    sent = found.pop("sent_to", None)
    return DecisionOfferEnvelope(offer=DecisionOfferOut(**found), sent_to=SentTo(**sent) if sent else None)


def _audit(user: dict, action: str, offer_id: str, **params: Any) -> None:
    log_safe(
        user_id=user["id"],
        action=action,
        resource=f"decision_offer:{offer_id}",
        params={"offer_id": offer_id, **params},
        result="success",
    )


@router.get("/api/chat/{chat_id}/decision-offer", response_model=DecisionOfferEnvelope)
def get_decision_offer(
    chat_id: str,
    request: Request,
    user: dict = Depends(require_person_credential),
    _chat: dict = Depends(require_chat_access),
) -> DecisionOfferEnvelope:
    """The decision card offered in the caller's own web conversation, if one was. Needs `memory_decision_offers`
    (`404 decision_offers_disabled` otherwise)."""
    _require_on()
    _own_session(request, chat_id, user)
    return _out(offers.offer_for_chat(chat_id, user))


@router.post("/api/chat/{chat_id}/decision-offer", response_model=DecisionOfferEnvelope)
def make_decision_offer(
    chat_id: str,
    body: DecisionOfferRequest,
    request: Request,
    user: dict = Depends(require_person_credential),
    _chat: dict = Depends(require_chat_access),
) -> DecisionOfferEnvelope:
    """After a turn finished in the caller's own web conversation, offer one thing the company knowledge has not
    settled that the conversation is about, if any: two statements that contradict each other, a team rule that
    differs from a definition, or a fact that never passed its check. One card per conversation, counting a question
    offer; three a week per person, counting question asks. Never in shared, channel, private, agent or API
    conversations, never something the caller taught, never to someone who turned cards off."""
    _require_on()
    repo, session = _own_session(request, chat_id, user)
    if not _interactive(session):
        return DecisionOfferEnvelope()
    text = _finished_turn_text(repo, chat_id, body.turn_id)
    if text is None:
        return _out(offers.offer_for_chat(chat_id, user))
    found = offers.offer_after_turn(user, chat_id=chat_id, turn_id=body.turn_id, text=text)
    made = bool(found and found.get("turn_id") == body.turn_id and found.get("outcome") is None)
    log_safe(
        user_id=user["id"],
        action="decision.offer_requested",
        resource=f"chat_session:{chat_id}",
        params={"offered": made, "offer_id": found.get("offer_id") if made and found else None},
        result="success",
    )
    return _out(found)


@router.get("/api/decision-offers/{offer_id}", response_model=DecisionOfferEnvelope)
def get_offer(offer_id: str, user: dict = Depends(require_person_credential)) -> DecisionOfferEnvelope:
    """One decision card of the caller's, for the settle page. `404 offer_not_found` for someone else's card."""
    _require_on()
    found = offers.get(offer_id, user)
    if found is None:
        raise HTTPException(status_code=404, detail={"error": "offer_not_found"})
    return _out(found)


@router.post("/api/decision-offers/items/{item_id}", response_model=DecisionOfferEnvelope)
def open_item_offer(item_id: str, user: dict = Depends(require_person_credential)) -> DecisionOfferEnvelope:
    """Open the card for one open item the caller may settle, for a link from Claude Code or the open items list.
    The same card comes back while it is open. `404 item_not_found` when the item is settled, gone or not for the
    caller."""
    _require_on()
    found = offers.for_link(user, item_id)
    if found is None:
        raise HTTPException(status_code=404, detail={"error": "item_not_found"})
    _audit(user, "decision.offer_opened", found["offer_id"], item_id=item_id)
    return _out(found)


@router.post("/api/decision-offers/{offer_id}/answer", response_model=DecisionOfferEnvelope)
def answer_offer(
    offer_id: str, body: AnswerIn, user: dict = Depends(require_person_credential)
) -> DecisionOfferEnvelope:
    """Answer a card with one of its readings. Two answers or a rule against a definition: the first answer records a
    company decision in the caller's name; a later different answer is sent to the area's curators. An unconfirmed
    fact: Yes confirms it and No retires it; with review approval it approves or rejects the waiting proposal.
    `409 offer_settled` once answered, `409 item_gone` when the item no longer exists."""
    _require_on()
    try:
        found = offers.answer(offer_id, user=user, reading=body.reading, note=body.note)
    except DecisionError as exc:
        raise _error(exc) from exc
    _audit(user, "decision.offer_answered", offer_id, reading=body.reading, outcome=found.get("outcome"))
    return _out(found)


@router.post("/api/decision-offers/{offer_id}/not-sure", response_model=DecisionOfferEnvelope)
def not_sure_offer(offer_id: str, user: dict = Depends(require_person_credential)) -> DecisionOfferEnvelope:
    """Say the caller does not know. The item stays open for others."""
    _require_on()
    try:
        found = offers.not_sure(offer_id, user=user)
    except DecisionError as exc:
        raise _error(exc) from exc
    _audit(user, "decision.offer_not_sure", offer_id)
    return _out(found)


@router.post("/api/decision-offers/{offer_id}/not-me", response_model=DecisionOfferEnvelope)
def not_me_offer(offer_id: str, user: dict = Depends(require_person_credential)) -> DecisionOfferEnvelope:
    """Say the item is not for the caller. It is never offered to them again."""
    _require_on()
    try:
        found = offers.not_me(offer_id, user=user)
    except DecisionError as exc:
        raise _error(exc) from exc
    _audit(user, "decision.offer_not_me", offer_id)
    return _out(found)


@router.get("/api/decision-offers/{offer_id}/people", response_model=PeopleOut)
def offer_people(offer_id: str, user: dict = Depends(require_person_credential)) -> PeopleOut:
    """Up to three people who may know, each with the reason: the metric's owner, the people who taught the fact,
    the area's curators, the person whose job covers the topic and their manager."""
    _require_on()
    try:
        found = offers.people(offer_id, user=user)
    except DecisionError as exc:
        raise _error(exc) from exc
    return PeopleOut(people=[PersonOut(user_id=p.user_id, name=p.name, title=p.title, reason=p.reason) for p in found])


@router.post("/api/decision-offers/{offer_id}/ask", response_model=DecisionOfferEnvelope)
def ask_offer(offer_id: str, body: AskIn, user: dict = Depends(require_person_credential)) -> DecisionOfferEnvelope:
    """Forward the card to a person the caller picked. They see it under their next Agnes chat answer and in the
    chat app they linked (Slack, Google Chat or Telegram); the Agnes inbox keeps a record. Nothing is sent without
    this call. `409 item_not_for_person` when the person may not see the item."""
    _require_on()
    try:
        found = offers.ask(offer_id, user=user, target_id=body.user_id, note=body.note)
    except DecisionError as exc:
        raise _error(exc) from exc
    _audit(user, "decision.offer_forwarded", offer_id, to=body.user_id)
    return _out(found)


@router.post("/api/decision-offers/stop", response_model=DecisionOfferEnvelope)
def stop_offers(
    body: PreferenceIn, offer_id: str | None = None, user: dict = Depends(require_person_credential)
) -> DecisionOfferEnvelope:
    """Turn decision cards off (or back on) for the caller, in web chat and Claude Code."""
    _require_on()
    if body.enabled:
        offers.set_wanted(user, True)
    else:
        offers.stop(offer_id, user=user)
    log_safe(
        user_id=user["id"],
        action="decision.offers_preference",
        resource=f"user:{user['id']}",
        params={"enabled": body.enabled},
        result="success",
    )
    return DecisionOfferEnvelope()


@router.get("/api/decision-offers", response_model=OpenItemsOut)
def list_open_items(
    topic: str | None = None, surface: str | None = None, user: dict = Depends(require_person_credential)
) -> OpenItemsOut:
    """The open items the caller may settle, most recent first, optionally narrowed to a topic. With
    `surface=claude_code` it answers 404 unless `memory_decision_offers_claude_code` is on, and returns nothing to a
    person who turned cards off; the Claude Code hook caches it."""
    _require_on()
    if surface == "claude_code" and not offers.claude_code_on():
        raise HTTPException(status_code=404, detail={"error": "decision_offers_claude_code_disabled"})
    from datetime import UTC, datetime

    if surface == "claude_code" and not offers.wants(user):
        return OpenItemsOut(items=[], weekly_left=0)
    items = offers.items_for(user)
    if topic:
        from src.company_decisions.open_items import match

        items = [i for i in items if match(topic, [i]) is not None]
    excluded, used = offers._budget(str(user["id"]), datetime.now(UTC))
    if surface == "claude_code":
        items = [i for i in items if i.key not in excluded]
    return OpenItemsOut(
        items=[
            OpenItemOut(
                item_id=i.public_id,
                kind=i.kind,
                subject=i.subject,
                question=i.question,
                readings=[
                    ReadingOut(label=r.label, statement=_short(r.statement), source=r.source) for r in i.readings
                ],
                terms=list(i.terms),
                settle_path=f"/settle/item/{i.public_id}",
            )
            for i in items
        ],
        weekly_left=max(0, offers.WEEKLY - used),
    )


@router.post("/api/decision-offers/claude-code/shown", response_model=DecisionOfferEnvelope)
def shown_in_claude_code(body: ShownIn, user: dict = Depends(require_person_credential)) -> DecisionOfferEnvelope:
    """Record that the Claude Code hook showed an item in a session, so the per-conversation and weekly limits count
    it. Returns nothing when the session already had one or the week's limit is reached."""
    _require_on()
    if not offers.claude_code_on():
        raise HTTPException(status_code=404, detail={"error": "decision_offers_claude_code_disabled"})
    found = offers.shown_in_claude_code(user, item_id=body.item_id, session_id=body.session_id)
    if found:
        _audit(user, "decision.offer_shown_claude_code", found["offer_id"])
    return _out(found)
