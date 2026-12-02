from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from src.company_decisions.errors import DecisionError
from src.company_decisions.open_items import (
    NOT_CONFIRMED,
    RULE_VS_DEFINITION,
    TWO_ANSWERS,
    OpenItem,
    Reading,
    _short,
    autopilot,
    collect,
    match,
)
from src.repositories import decision_offers_repo

logger = logging.getLogger(__name__)

SWITCH = "memory_decision_offers"
CLAUDE_CODE_SWITCH = "memory_decision_offers_claude_code"
WEB = "web"
CLAUDE_CODE = "claude_code"
LINK = "link"
WEEKLY = 3
WINDOW = timedelta(days=7)
NOTE_MAX = 500
READING_MAX = 1000
FULL_WORDING_MAX = 3000
PEOPLE_MAX = 3
SETTLED = "settled"
DISAGREED = "disagreed"
NOT_SURE = "not_sure"
ASKED = "asked"
NOT_ME = "not_me"
STOPPED = "stopped"
CLOSED = "closed"
ANSWERED = "answered"
ASK_EXPIRES = timedelta(days=14)


@dataclass(frozen=True)
class Person:
    user_id: str
    name: str
    title: str | None
    reason: str


def on() -> bool:
    from app.switches import switch_value

    return (
        bool(switch_value("corporate_memory_v2"))
        and bool(switch_value("company_decisions"))
        and (bool(switch_value(SWITCH)) or autopilot())
    )


def claude_code_on() -> bool:
    from app.switches import switch_value

    return on() and bool(switch_value(CLAUDE_CODE_SWITCH))


def wants(user: Mapping[str, Any]) -> bool:
    from src.repositories import user_preferences_repo

    return bool(user_preferences_repo().get_decision_offers(str(user["id"])))


def set_wanted(user: Mapping[str, Any], enabled: bool) -> bool:
    from src.repositories import user_preferences_repo

    return bool(user_preferences_repo().set_decision_offers(str(user["id"]), enabled))


def _settled_keys() -> set[str]:
    return decision_offers_repo().settled_keys()


def _budget(user_id: str, now: datetime) -> tuple[set[str], int]:
    from src.repositories import memory_question_asks_repo

    since = now - WINDOW
    excluded: set[str] = set()
    used = 0
    for row in decision_offers_repo().history(user_id):
        if row["outcome"] in (NOT_ME, STOPPED, SETTLED, ANSWERED, DISAGREED):
            excluded.add(row["item_key"])
        if row["outcome"] is None and row["surface"] in (WEB, CLAUDE_CODE):
            excluded.add(row["item_key"])
        if row["offered_at"] >= since:
            excluded.add(row["item_key"])
            if row["surface"] in (WEB, CLAUDE_CODE) and not row.get("asked_by"):
                used += 1
    used += sum(1 for row in memory_question_asks_repo().history(user_id) if row["asked_at"] >= since)
    return excluded, used


def items_for(user: Mapping[str, Any]) -> list[OpenItem]:
    return collect(user, settled_keys=_settled_keys())


def eligible(user: Mapping[str, Any], *, now: datetime | None = None) -> list[OpenItem]:
    excluded, used = _budget(str(user["id"]), now or datetime.now(UTC))
    if used >= WEEKLY:
        return []
    return [item for item in items_for(user) if item.key not in excluded]


def _item(user: Mapping[str, Any], key: str) -> OpenItem | None:
    return next((item for item in collect(user, parties_only=False) if item.key == key), None)


def _by_public_id(user: Mapping[str, Any], public_id: str) -> OpenItem | None:
    return next((item for item in items_for(user) if item.public_id == public_id), None)


def _admin(user_id: str) -> bool:
    from app.auth.elevation import admin_reach

    return bool(admin_reach(user_id))


def _curated(user_id: str) -> set[str] | None:
    from src.corporate_memory.who_decides import curated_domains_by_person

    if _admin(user_id):
        return None
    return set(curated_domains_by_person().get(user_id, frozenset()))


def _domains_of(item: OpenItem) -> tuple[str, ...]:
    return item.domain_ids or ((item.domain_id,) if item.domain_id else ())


def binding(user: Mapping[str, Any], item: OpenItem) -> bool:
    user_id = str(user["id"])
    if autopilot():
        return user_id in item.owner_ids or _admin(user_id)
    domains = _domains_of(item)
    if item.kind == NOT_CONFIRMED:
        curated = _curated(user_id)
        return curated is None or (bool(domains) and all(d in curated for d in domains))
    from src.company_decisions.rights import user_holds_rights

    if not domains:
        return user_holds_rights(user_id, None)
    return all(user_holds_rights(user_id, d) for d in domains)


def deciders(item: OpenItem) -> list[str]:
    if item.kind == NOT_CONFIRMED:
        from src.corporate_memory.who_decides import curators_of

        curators = curators_of(item.domain_id) if item.domain_id else []
        if curators:
            return curators
        from app.notifications import admin_recipients

        return sorted({str(r["id"]) for r in admin_recipients()})
    from src.company_decisions.routing import owners_for

    return list(owners_for(_live_domain(item.domain_id)).user_ids)


def _live_domain(domain_id: str | None) -> str | None:
    from src.repositories import memory_domains_repo

    if domain_id is None or autopilot() or memory_domains_repo().get(domain_id) is None:
        return None
    return domain_id


def view(row: Mapping[str, Any] | None, user: Mapping[str, Any]) -> dict[str, Any] | None:
    if row is None:
        return None
    item = _item(user, str(row["item_key"]))
    if item is None and row["outcome"] is None:
        return None
    asked_by = None
    if row.get("asked_by"):
        from src.repositories import users_repo

        asker = users_repo().get_by_id(row["asked_by"]) or {}
        asked_by = asker.get("name") or asker.get("email")
    return {
        "offer_id": row["id"],
        "item_id": item.public_id if item else None,
        "kind": row["item_kind"],
        "subject": row["subject"],
        "question": item.question if item else row["subject"],
        "readings": [{"label": r.label, "statement": _short(r.statement), "source": r.source} for r in item.readings]
        if item
        else [],
        "turn_id": row.get("turn_id"),
        "asked_by": asked_by,
        "note": row.get("note"),
        "outcome": row["outcome"],
        "reading": row.get("reading"),
        "waits_for_review": bool(item and item.waits_for_review),
        "binding": bool(item is not None and row["outcome"] is None and binding(user, item)),
        "settles_by_agreement": bool(item is not None and item.sides and autopilot()),
    }


def _embedder() -> Any:
    from src.corporate_memory.retrieval import default_embedder

    return default_embedder()


def offer_after_turn(
    user: Mapping[str, Any], *, chat_id: str, turn_id: str, text: str, now: datetime | None = None
) -> dict[str, Any] | None:
    from src.repositories import memory_question_asks_repo

    repo = decision_offers_repo()
    existing = repo.for_conversation(WEB, chat_id)
    if existing is not None:
        return view(existing, user)
    if memory_question_asks_repo().for_chat(chat_id) is not None or not wants(user):
        return None
    asked = _bring_ask(user, surface=WEB, chat_id=chat_id, turn_id=turn_id, now=now)
    if asked is not None:
        return asked
    waiting = _bring_open(user, text, surface=WEB, chat_id=chat_id, turn_id=turn_id)
    if waiting is not None:
        return waiting
    candidates = eligible(user, now=now)
    found = match(text, candidates, embed=_embedder()) if candidates else None
    if found is None:
        return None
    item, how = found
    row = repo.record(
        item_key=item.key,
        item_kind=item.kind,
        subject=item.subject,
        user_id=str(user["id"]),
        surface=WEB,
        chat_id=chat_id,
        turn_id=turn_id,
        match=how,
    )
    return view(row or repo.for_conversation(WEB, chat_id), user)


def _bring_ask(
    user: Mapping[str, Any], *, surface: str, chat_id: str, turn_id: str | None, now: datetime | None = None
) -> dict[str, Any] | None:
    repo = decision_offers_repo()
    user_id = str(user["id"])
    cutoff = (now or datetime.now(UTC)) - ASK_EXPIRES
    for row in repo.open_asks(user_id):
        if row["offered_at"] < cutoff:
            if repo.settle(row["id"], user_id=user_id, outcome=CLOSED) is not None:
                _close_ask(row, user, f"{_person_name(user)} didn't answer in two weeks, so Agnes closed the question.")
            continue
        if row["surface"] != LINK:
            continue
        if _item(user, str(row["item_key"])) is None:
            if repo.settle(row["id"], user_id=user_id, outcome=CLOSED) is not None:
                _close_ask(row, user, "Someone settled it before they answered.")
            continue
        moved = repo.move_to_conversation(row["id"], user_id=user_id, surface=surface, chat_id=chat_id, turn_id=turn_id)
        return view(moved, user) if moved is not None else None
    return None


def _bring_open(
    user: Mapping[str, Any], text: str, *, surface: str, chat_id: str, turn_id: str
) -> dict[str, Any] | None:
    repo = decision_offers_repo()
    rows = [r for r in repo.open_in_conversations(str(user["id"])) if r["chat_id"] != chat_id]
    if not rows:
        return None
    items = {item.key: item for item in items_for(user)}
    waiting = [items[str(r["item_key"])] for r in rows if str(r["item_key"]) in items]
    found = match(text, waiting, embed=_embedder()) if waiting else None
    if found is None:
        return None
    row = next(r for r in rows if r["item_key"] == found[0].key)
    moved = repo.move_to_conversation(
        row["id"], user_id=str(user["id"]), surface=surface, chat_id=chat_id, turn_id=turn_id, match=found[1]
    )
    return view(moved, user) if moved is not None else None


def offer_for_chat(chat_id: str, user: Mapping[str, Any]) -> dict[str, Any] | None:
    return view(decision_offers_repo().for_conversation(WEB, chat_id), user)


def shown_in_claude_code(user: Mapping[str, Any], *, item_id: str, session_id: str) -> dict[str, Any] | None:
    repo = decision_offers_repo()
    existing = repo.for_conversation(CLAUDE_CODE, session_id)
    if existing is not None:
        return view(existing, user) if existing["user_id"] == str(user["id"]) else None
    item = next((i for i in eligible(user) if i.public_id == item_id), None)
    if item is None:
        return None
    row = repo.record(
        item_key=item.key,
        item_kind=item.kind,
        subject=item.subject,
        user_id=str(user["id"]),
        surface=CLAUDE_CODE,
        chat_id=session_id,
        match="term",
    )
    return view(row or repo.for_conversation(CLAUDE_CODE, session_id), user)


def for_link(user: Mapping[str, Any], item_id: str) -> dict[str, Any] | None:
    repo = decision_offers_repo()
    item = _by_public_id(user, item_id)
    if item is None:
        return None
    row = repo.open_for_user_item(str(user["id"]), item.key)
    if row is None:
        row = repo.record(
            item_key=item.key, item_kind=item.kind, subject=item.subject, user_id=str(user["id"]), surface=LINK
        )
    return view(row, user)


def get(offer_id: str, user: Mapping[str, Any]) -> dict[str, Any] | None:
    row = decision_offers_repo().get(offer_id)
    if row is None or row["user_id"] != str(user["id"]):
        return None
    return view(row, user)


def _own_open(offer_id: str, user_id: str) -> dict[str, Any]:
    row = decision_offers_repo().get(offer_id)
    if row is None or row["user_id"] != user_id:
        raise DecisionError("offer_not_found", 404)
    if row["outcome"] is not None:
        raise DecisionError("offer_settled", 409)
    return row


def _settle(offer_id: str, user_id: str, outcome: str, **fields: Any) -> dict[str, Any]:
    settled = decision_offers_repo().settle(offer_id, user_id=user_id, outcome=outcome, **fields)
    if settled is None:
        raise DecisionError("offer_settled", 409)
    return settled


def _person_name(user: Mapping[str, Any]) -> str:
    return str(user.get("name") or user.get("email") or "A colleague")


def _decision_row(
    user: Mapping[str, Any],
    item: OpenItem,
    chosen: Any,
    offer_id: str,
    how: str | None = None,
    by: str | None = None,
) -> dict[str, Any]:
    from src.repositories.company_decisions_pg import ACTIVE, new_decision_id

    now = datetime.now(UTC)
    others = "; ".join(f"{r.label}: {r.statement}" for r in item.readings if r.label != chosen.label)
    refs = [{"type": "decision_offer", "id": offer_id}]
    refs += [{"type": "memory_item", "id": i} for i in item.item_ids]
    if item.proposal_id:
        refs.append({"type": "memory_proposal", "id": item.proposal_id})
    return {
        "id": new_decision_id(),
        "title": item.subject[:200],
        "statement": chosen.statement,
        "rationale": f"{how or f'Settled in a conversation by {_person_name(user)}.'} Not chosen: {others}"[:2000],
        "domain_id": item.domain_id,
        "status": ACTIVE,
        "decided_by_user_id": str(user["id"]),
        "decided_by_name": by or _person_name(user),
        "decided_at": now,
        "recorded_by": str(user["id"]),
        "confirmed_at": now,
        "supersedes_id": None,
        "review_by": None,
        "source_refs": refs,
    }


def _retire(user: Mapping[str, Any], item_ids: list[str], note: str) -> None:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    items = memory_items_repo()
    with items.transaction() as conn:
        statuses = items.lock_items(item_ids, conn=conn)
        for item_id in item_ids:
            current = items.get(item_id, conn=conn, reader=MemoryReader.organisation()) or {}
            if statuses.get(item_id) == "active" and current.get("status") == "active":
                items.retire(item_id, by=str(user["id"]), note=note, conn=conn)


def _record_decision(
    user: Mapping[str, Any], item: OpenItem, chosen: Any, offer_id: str, how: str | None = None, by: str | None = None
) -> str:
    from src.company_decisions.contradictions import propose_retirements
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import company_decisions_repo, memory_items_repo

    created = company_decisions_repo().insert(_decision_row(user, item, chosen, offer_id, how, by))
    losing = list(item.item_ids) if item.kind == RULE_VS_DEFINITION and chosen.label == "A" else []
    if losing and autopilot():
        _retire(user, losing, f"Retired by the company decision {created['id']}.")
    elif losing:
        reader = MemoryReader.organisation()
        rows = [r for r in (memory_items_repo().get(i, reader=reader) for i in losing) if r]
        propose_retirements(created, rows, str(user["id"]))
    return str(created["id"])


def _decide_proposal(user: Mapping[str, Any], item: OpenItem, approve: bool, note: str | None) -> dict[str, Any]:
    from src.corporate_memory.review import ReviewError, decide

    try:
        return decide(
            str(item.proposal_id),
            decision="approve" if approve else "reject",
            actor_id=str(user["id"]),
            note=note or ("Confirmed in a conversation" if approve else "Rejected in a conversation"),
            curated=None if autopilot() else _curated(str(user["id"])),
            expected_statement=item.expected_statement,
        )
    except ReviewError as exc:
        raise DecisionError(exc.code, exc.status) from exc


def _verify(approved: Mapping[str, Any]) -> None:
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo

    item_id = str(approved["id"])
    items = memory_items_repo()
    with items.transaction() as conn:
        items.lock_items([item_id], conn=conn)
        current = items.get(item_id, conn=conn, reader=MemoryReader.organisation()) or {}
        if current.get("revision") == approved.get("revision") and current.get("status") == "active":
            items.set_verification(item_id, "verified", conn=conn)


def _confirm_item(user: Mapping[str, Any], item: OpenItem, right: bool, note: str | None) -> str:
    from src.repositories import memory_items_repo

    items = memory_items_repo()
    item_id = item.item_ids[0]
    with items.transaction() as conn:
        if right:
            items.set_verification(item_id, "verified", conn=conn)
        else:
            items.retire(item_id, by=str(user["id"]), note=note or "Rejected in a conversation", conn=conn)
    return item_id


def _apply(
    user: Mapping[str, Any],
    item: OpenItem,
    chosen: Any,
    offer_id: str,
    note: str | None,
    how: str | None = None,
    by: str | None = None,
) -> str:
    if item.kind == NOT_CONFIRMED:
        right = chosen.label == "yes"
        if item.waits_for_review:
            decided = _decide_proposal(user, item, right, note)
            created = decided.get("item") or {}
            if right and created.get("id") and created.get("revision") is not None:
                _verify(created)
            return str(item.proposal_id)
        return _confirm_item(user, item, right, note)
    decision_id = _record_decision(user, item, chosen, offer_id, how, by)
    if item.proposal_id and not (item.kind == RULE_VS_DEFINITION and item.item_ids):
        try:
            decided = _decide_proposal(user, item, chosen.label == "B", note)
        except Exception:
            logger.warning("decision-offer: proposal %s left for review", item.proposal_id, exc_info=True)
        else:
            if autopilot() and item.kind == TWO_ANSWERS and chosen.label == "B":
                kept = str((decided.get("item") or {}).get("id") or "")
                losers = [i for i in item.item_ids if i != kept]
                if losers:
                    _retire(user, losers, f"Retired by the company decision {decision_id}.")
    if autopilot():
        _after_settle()
    return decision_id


def _after_settle() -> None:
    from src.brain_pages.sync import request_sync

    request_sync()


def _party_answers(item: OpenItem, user_id: str, reading: str) -> dict[str, str]:
    parties = {p for _, people in item.sides for p in people}
    latest = {
        str(row["user_id"]): str(row["reading"])
        for row in decision_offers_repo().answered_for_item(item.key)
        if row.get("reading") and str(row["user_id"]) in parties
    }
    if user_id in parties:
        latest[user_id] = reading
    return latest


def agreed_reading(item: OpenItem, answers: Mapping[str, str]) -> str | None:
    picked = set(answers.values())
    if not item.sides or len(picked) != 1:
        return None
    reading = next(iter(picked))
    for label, people in item.sides:
        if people and not people & answers.keys():
            return None
        if not people and reading != label:
            return None
    return reading


def _agreed_names(answers: Mapping[str, str]) -> list[str]:
    from src.repositories import users_repo

    users = users_repo()
    return [str((users.get_by_id(u) or {}).get("name") or "a colleague") for u in sorted(answers)]


def _agreed_by(names: list[str]) -> str:
    people = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    return f"{people}, by agreement"


def _settle_by_agreement(
    row: Mapping[str, Any], user: Mapping[str, Any], item: OpenItem, chosen: Any, note: str | None
) -> dict[str, Any] | None:
    answers = _party_answers(item, str(user["id"]), chosen.label)
    if agreed_reading(item, answers) != chosen.label:
        return None
    offer_id = str(row["id"])
    names = _agreed_names(answers)
    how = f"Both sides agreed in conversations with Agnes: {', '.join(names)}."
    result = _apply(user, item, chosen, offer_id, note, how=how, by=_agreed_by(names))
    settled = _settle(offer_id, str(user["id"]), SETTLED, reading=chosen.label, result_ref=result)
    _close_open_request(user, item, result)
    _close_ask(row, user, f"{chosen.statement} That is now the company answer.", f"/decisions/{result}")
    return view(settled, user) or {}


def _tell(user_id: str, payload: dict[str, Any]) -> None:
    from app.notifications import publish_notification

    try:
        publish_notification(user_id, payload)
    except Exception:
        logger.warning("decision-offer: notification %s failed", payload.get("kind"), exc_info=True)


def _request_key(item: OpenItem, *, review_of: str | None = None) -> str:
    from src.repositories import decision_requests_repo

    if review_of is not None:
        return decision_requests_repo().question_key(f"decision offer review {review_of}")
    return decision_requests_repo().question_key(f"decision offer {item.key}")


def _file_request(
    user: Mapping[str, Any],
    item: OpenItem,
    *,
    context: str,
    origin: str,
    origin_ref: str | None = None,
    domain_id: str | None = None,
    question: str | None = None,
) -> dict[str, Any]:
    from src.company_decisions import request_notify
    from src.company_decisions.routing import owners_for
    from src.repositories import decision_requests_repo
    from src.repositories.decision_requests_pg import new_request_id

    row = {
        "id": new_request_id(),
        "question": (question or item.question)[:500],
        "question_key": _request_key(item, review_of=origin_ref),
        "context": context[:4000],
        "readings": [
            {"label": r.label, "statement": r.statement[:READING_MAX], "implies": r.source} for r in item.readings
        ],
        "domain_id": _live_domain(domain_id if origin_ref is not None else item.domain_id),
        "origin": origin,
        "origin_ref": origin_ref,
        "requested_by": str(user["id"]),
        "requested_via": "web",
    }
    filed, created, _voted = decision_requests_repo().file_open(row)
    if created:
        request_notify.routed(filed, owners_for(filed["domain_id"]).user_ids, str(user["id"]))
    return filed


def _answer_request(user: Mapping[str, Any], item: OpenItem, chosen: Any, note: str | None) -> str:
    from src.repositories.decision_requests_pg import ORIGIN_PERSON

    if item.kind == TWO_ANSWERS and item.proposal_id and _sees_whole_conflict(item):
        from src.company_decisions.memory_conflicts import file_for_proposal
        from src.repositories import decision_requests_repo
        from src.repositories.decision_requests_pg import CONTEXT_MAX, RequestStateError

        conflict = file_for_proposal(item.proposal_id)
        if conflict is not None and _shows_card_statements(conflict, item):
            requests = decision_requests_repo()
            try:
                requests.vote(str(conflict["id"]), str(user["id"]), "web")
                base = _with_full_wording(str(conflict.get("context") or ""), item)
                context = _with_tally(base, str(conflict["id"]), item.key, user, chosen.label)
                requests.update_text(str(conflict["id"]), {"context": context[:CONTEXT_MAX]})
            except RequestStateError:
                logger.warning("decision-offer: answer on %s not recorded", conflict["id"], exc_info=True)
            return str(conflict["id"])

    from src.repositories import decision_requests_repo
    from src.repositories.decision_requests_pg import CONTEXT_MAX, RequestStateError

    context = _with_full_wording("Raised from decision cards in conversations with Agnes.", item)
    if note:
        context += f" {_person_name(user)}'s note: “{note}”"
    filed = _file_request(user, item, context=context, origin=ORIGIN_PERSON)
    try:
        tally = _with_tally(str(filed.get("context") or context), str(filed["id"]), item.key, user, chosen.label)
        decision_requests_repo().update_text(str(filed["id"]), {"context": tally[:CONTEXT_MAX]})
    except RequestStateError:
        logger.warning("decision-offer: answer on %s not recorded", filed["id"], exc_info=True)
    return str(filed["id"])


TALLY = "\n\nAnswers in conversations with Agnes:"
TALLY_NAMES = 8


def _with_full_wording(context: str, item: OpenItem) -> str:
    head, tally, rest = context.partition(TALLY)
    long = [r for r in item.readings if len(r.statement) > READING_MAX]
    share = FULL_WORDING_MAX // max(1, len(long))
    for reading in long:
        prefix = f"\n\nFull wording of {reading.label}: "
        if prefix in head:
            continue
        room = share - len(prefix)
        text = reading.statement if len(reading.statement) <= room else reading.statement[: room - 1] + "…"
        head += prefix + text
    return head + tally + rest


def _with_tally(context: str, request_id: str, item_key: str, user: Mapping[str, Any], label: str) -> str:
    from src.repositories import users_repo

    users = users_repo()
    latest: dict[str, str] = {}
    for row in decision_offers_repo().answers_for(request_id, item_key):
        if row.get("reading"):
            latest[str(row["user_id"])] = str(row["reading"])
    latest[str(user["id"])] = label
    by_label: dict[str, list[str]] = {}
    for user_id, reading in latest.items():
        found = users.get_by_id(user_id) or {}
        by_label.setdefault(reading, []).append(str(found.get("name") or found.get("email") or "Someone"))
    lines = []
    for reading, names in sorted(by_label.items()):
        shown = ", ".join(names[:TALLY_NAMES])
        more = f" and {len(names) - TALLY_NAMES} more" if len(names) > TALLY_NAMES else ""
        lines.append(f"{reading} ({len(names)}): {shown}{more}")
    return context.split(TALLY)[0].rstrip() + TALLY + "\n" + "\n".join(lines)


def _shows_card_statements(request: Mapping[str, Any], item: OpenItem) -> bool:
    from src.company_decisions.memory_conflicts import _clip

    newer = next((r.statement for r in item.readings if r.label == "B"), "")
    shown = [str(r.get("statement") or "") for r in request.get("readings") or []]
    return bool(shown) and shown[0] == _clip(newer, 1000)


def _sees_whole_conflict(item: OpenItem) -> bool:
    from src.corporate_memory.conflict_owner import contradicted_item_ids
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    proposal = improvement_proposals_repo().get(str(item.proposal_id), reader=MemoryReader.organisation())
    return proposal is not None and set(contradicted_item_ids(proposal)) <= set(item.item_ids)


def _fact_url(item: OpenItem) -> str:
    if item.waits_for_review and item.proposal_id:
        return f"/admin/improvement/proposals/{item.proposal_id}"
    return f"/knowledge/memory?sel={item.item_ids[0]}" if item.item_ids else "/knowledge/memory"


def _pass_fact_on(user: Mapping[str, Any], item: OpenItem, chosen: Any, offer_id: str, note: str | None) -> None:
    verdict = "right" if chosen.label == "yes" else "wrong"
    body = f"{_person_name(user)} says this is {verdict}: {item.subject}"
    if note:
        body += f" Their note: “{note}”"
    for person in deciders(item):
        if person == str(user["id"]):
            continue
        _tell(
            person,
            {
                "kind": "decision_offer_fact_check",
                "title": f"Check a fact: {item.subject}"[:200],
                "body": body[:500],
                "event_key": f"decision_offer_fact_check:{offer_id}",
                "url": _fact_url(item),
            },
        )


def _contest(
    user: Mapping[str, Any], item: OpenItem, chosen: Any, earlier: Mapping[str, Any], offer_id: str
) -> str | None:
    from src.repositories import company_decisions_repo
    from src.repositories.decision_requests_pg import ORIGIN_DECISION_REVIEW

    if item.kind == NOT_CONFIRMED:
        _pass_fact_on(user, item, chosen, offer_id, None)
        return None
    decision_id = str(earlier.get("result_ref") or "")
    decision = company_decisions_repo().get(decision_id) if decision_id else None
    if decision is None:
        return None
    context = (
        f"This was decided in a conversation as {earlier.get('reading')}. "
        f"{_person_name(user)} answered {chosen.label} later: {chosen.statement}"
    )
    filed = _file_request(
        user,
        item,
        context=context,
        origin=ORIGIN_DECISION_REVIEW,
        origin_ref=decision_id,
        domain_id=decision.get("domain_id"),
        question=f"People disagree with the decision on {item.subject}. Should it change?",
    )
    return str(filed["id"])


def _close_open_request(user: Mapping[str, Any], item: OpenItem, decision_id: str) -> None:
    from src.company_decisions import request_notify
    from src.repositories import decision_requests_repo
    from src.repositories.decision_requests_pg import ORIGIN_PERSON, RequestStateError

    repo = decision_requests_repo()
    found = repo.find_open_for_key(_request_key(item))
    if found is None or found["origin"] != ORIGIN_PERSON:
        return
    try:
        closed, decision = repo.decide(
            found["id"],
            decision_row=None,
            link_decision_id=decision_id,
            actor_id=str(user["id"]),
            upsert_question=lambda _conn, _decision_id: None,
        )
    except RequestStateError:
        logger.warning("decision-offer: request %s left open", found["id"], exc_info=True)
        return
    request_notify.resolved(closed, decision, str(user["id"]))


def _close_ask(row: Mapping[str, Any], user: Mapping[str, Any], body: str, url: str = "/decisions") -> None:
    from app.notifications import resolve_notifications

    if not row.get("asked_by"):
        return
    resolve_notifications(f"decision_offer_asked:{row['id']}", "Answered")
    _tell(
        str(row["asked_by"]),
        {
            "kind": "decision_offer_answered",
            "title": f"{_person_name(user)} answered: {row['subject']}"[:200],
            "body": body[:500],
            "event_key": f"decision_offer_answered:{row['id']}",
            "url": url,
        },
    )


def _gone_item(row: Mapping[str, Any]) -> OpenItem:
    return OpenItem(
        key=str(row["item_key"]),
        kind=str(row["item_kind"]),
        subject=str(row["subject"]),
        question=str(row["subject"]),
        readings=(),
    )


def answer(offer_id: str, *, user: Mapping[str, Any], reading: str, note: str | None = None) -> dict[str, Any]:
    if note and len(note) > NOTE_MAX:
        raise DecisionError("note_too_long", 422)
    row = _own_open(offer_id, str(user["id"]))
    with decision_offers_repo().item_lock(str(row["item_key"])) as locked:
        if not locked:
            raise DecisionError("answer_in_progress", 409)
        return _answer(row, user=user, reading=reading, note=note)


def _answer(row: Mapping[str, Any], *, user: Mapping[str, Any], reading: str, note: str | None) -> dict[str, Any]:
    offer_id = str(row["id"])
    user_id = str(user["id"])
    _own_open(offer_id, user_id)
    item = _item(user, str(row["item_key"]))
    repo = decision_offers_repo()
    earlier = next((r for r in repo.item_outcomes(str(row["item_key"])) if r["outcome"] == SETTLED), None)
    if item is None and earlier is None:
        raise DecisionError("item_gone", 409)
    labels = {r.label: r for r in item.readings} if item else {}
    if item is not None and reading not in labels:
        raise DecisionError("unknown_reading", 422)
    if earlier is not None:
        if earlier.get("reading") == reading:
            settled = _settle(offer_id, user_id, SETTLED, reading=reading, result_ref=earlier.get("result_ref"))
        else:
            contested = item or _gone_item(row)
            chosen = labels.get(reading) or Reading(reading, f"answer {reading}", "")
            review = _contest(user, contested, chosen, earlier, offer_id)
            settled = _settle(offer_id, user_id, DISAGREED, reading=reading, result_ref=review)
        _close_ask(row, user, f"They answered {reading}. It was settled before, as {earlier.get('reading')}.")
        return view(settled, user) or {}
    assert item is not None
    chosen = labels[reading]
    if binding(user, item):
        result = _apply(user, item, chosen, offer_id, note)
        settled = _settle(offer_id, user_id, SETTLED, reading=reading, result_ref=result)
        if item.kind != NOT_CONFIRMED:
            _close_open_request(user, item, result)
        url = _fact_url(item) if item.kind == NOT_CONFIRMED else f"/decisions/{result}"
        _close_ask(row, user, f"{chosen.statement} That is now the company answer.", url)
        return view(settled, user) or {}
    if item.kind == NOT_CONFIRMED:
        _pass_fact_on(user, item, chosen, offer_id, note)
        settled = _settle(offer_id, user_id, ANSWERED, reading=reading)
        _close_ask(row, user, f"They said: {chosen.statement}. Agnes passed it to the people who check this knowledge.")
        return view(settled, user) or {}
    if autopilot():
        agreed = _settle_by_agreement(row, user, item, chosen, note)
        if agreed is not None:
            return agreed
    request_id = _answer_request(user, item, chosen, note)
    settled = _settle(offer_id, user_id, ANSWERED, reading=reading, result_ref=request_id)
    _close_ask(
        row,
        user,
        f"They answered {reading}: {chosen.statement} It waits for the people who decide this.",
        f"/decisions/requests/{request_id}",
    )
    return view(settled, user) or {}


def not_sure(offer_id: str, *, user: Mapping[str, Any]) -> dict[str, Any]:
    row = _own_open(offer_id, str(user["id"]))
    settled = _settle(offer_id, str(user["id"]), NOT_SURE)
    _close_ask(row, user, "They weren't sure. You can ask someone else.")
    return view(settled, user) or {}


def not_me(offer_id: str, *, user: Mapping[str, Any]) -> dict[str, Any]:
    row = _own_open(offer_id, str(user["id"]))
    settled = _settle(offer_id, str(user["id"]), NOT_ME)
    _close_ask(row, user, "They said it isn't theirs to answer. You can ask someone else.")
    return view(settled, user) or {}


def stop(offer_id: str | None, *, user: Mapping[str, Any]) -> None:
    if offer_id:
        row = decision_offers_repo().get(offer_id)
        if row is not None and row["user_id"] == str(user["id"]) and row["outcome"] is None:
            if decision_offers_repo().settle(offer_id, user_id=str(user["id"]), outcome=STOPPED) is not None:
                _close_ask(row, user, "They turned off these questions. You can ask someone else.")
    set_wanted(user, False)


def _candidate_ids(item: OpenItem, caller: Mapping[str, Any]) -> list[tuple[str, str]]:
    from src.corporate_memory.who_decides import curators_of
    from src.semantic.metric_owner_routes import live_owners

    found: list[tuple[str, str]] = []
    owners = live_owners()
    for metric_id, owner in owners.items():
        if any(term in metric_id.casefold() for term in item.mentions) or metric_id.casefold() in item.mentions:
            found.append((owner, f"Owns the metric {metric_id}"))
    if item.domain_id:
        found += [(c, "Curates this area's knowledge") for c in curators_of(item.domain_id)]
    found += _responsible(item, caller)
    reason = "Looks after this knowledge" if item.kind == NOT_CONFIRMED else "Decides questions like this"
    found += [(p, reason) for p in deciders(item)]
    return [(p, why) for p, why in found if p not in item.author_ids]


def _responsible(item: OpenItem, caller: Mapping[str, Any]) -> list[tuple[str, str]]:
    topic = item.mentions[0] if item.mentions else item.subject
    try:
        from src.people.route import route

        result = route(topic, dict(caller), agents_visible=False)
    except Exception:
        logger.warning("decision-offer: directory route failed", exc_info=True)
        return []
    out: list[tuple[str, str]] = []
    best = result.get("answers_for") or {}
    person = best.get("person") or {}
    if person.get("user_id"):
        out.append((str(person["user_id"]), str(best.get("why") or "Their job covers this")[:120]))
    for step in result.get("escalation") or []:
        ref = step.get("person") or step
        if ref.get("user_id"):
            out.append((str(ref["user_id"]), "Leads the people who own this"))
    return out


def people(offer_id: str, *, user: Mapping[str, Any]) -> list[Person]:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    row = _own_open(offer_id, str(user["id"]))
    item = _item(user, str(row["item_key"]))
    if item is None:
        raise DecisionError("item_gone", 409)
    users = users_repo()
    seen: set[str] = {str(user["id"])}
    out: list[Person] = []
    for user_id, reason in _candidate_ids(item, user):
        if user_id in seen:
            continue
        seen.add(user_id)
        found = users.get_by_id(user_id)
        if not found or not is_person(found) or found.get("active") is False:
            continue
        if _item(found, item.key) is None:
            continue
        out.append(Person(user_id, str(found.get("name") or found.get("email")), _title_of(found), reason))
        if len(out) >= PEOPLE_MAX:
            break
    return out


def _title_of(user: Mapping[str, Any]) -> str | None:
    try:
        from src.directory.resolve import person as directory_person

        person = directory_person(str(user.get("email") or ""))
    except Exception:
        return None
    return (person or {}).get("title")


def _send_outside(target: Mapping[str, Any], text: str) -> str:
    from src.artifacts.share_notify import send_user_chat

    return "chat" if send_user_chat(str(target["id"]), text) == "sent" else "conversation"


def _absolute(path: str) -> str:
    try:
        from app.auth.public_url import pinned_public_base_url, shareable_origin

        origin = shareable_origin() or pinned_public_base_url()
    except Exception:
        origin = None
    return f"{origin.rstrip('/')}{path}" if origin else path


def ask(offer_id: str, *, user: Mapping[str, Any], target_id: str, note: str | None = None) -> dict[str, Any]:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    if note and len(note) > NOTE_MAX:
        raise DecisionError("note_too_long", 422)
    user_id = str(user["id"])
    row = _own_open(offer_id, user_id)
    target = users_repo().get_by_id(target_id)
    if not target or not is_person(target) or target.get("active") is False or target_id == user_id:
        raise DecisionError("person_not_found", 404)
    item = _item(target, str(row["item_key"]))
    if item is None:
        raise DecisionError("item_not_for_person", 409)
    repo = decision_offers_repo()
    forwarded = repo.record(
        item_key=item.key,
        item_kind=item.kind,
        subject=item.subject,
        user_id=target_id,
        surface=LINK,
        asked_by=user_id,
        note=(note or None),
    )
    if forwarded is None:
        raise DecisionError("offer_not_recorded", 409)
    path = f"/settle/{forwarded['id']}"
    readings = " ".join(f"{r.label}: {r.statement}" for r in item.readings)
    text = f"{_person_name(user)} asks you to decide: {item.subject}. {readings}"
    if note:
        text += f" Note: “{note}”"
    _tell(
        target_id,
        {
            "kind": "decision_offer_asked",
            "title": f"Please decide: {item.subject}"[:200],
            "body": text[:500],
            "event_key": f"decision_offer_asked:{forwarded['id']}",
            "url": path,
        },
    )
    channel = _send_outside(target, f"{text} {_absolute(path)}")
    settled = _settle(offer_id, user_id, ASKED, result_ref=forwarded["id"])
    out = view(settled, user) or {}
    out["sent_to"] = {"name": str(target.get("name") or target.get("email")), "channel": channel}
    return out


def loop_health(*, since: datetime) -> dict[str, Any] | None:
    if not on():
        return None
    repo = decision_offers_repo()
    counts = repo.counts_since(since)
    counts["median_hours_to_settled"] = repo.median_hours_to_settle(since)
    return counts
