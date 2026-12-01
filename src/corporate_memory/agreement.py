from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from src.corporate_memory.scope import MemoryReader

logger = logging.getLogger(__name__)

AGREEMENT_KEY = "settled_by_agreement"
MIN_PEOPLE = 2
CONFLICT_SCAN = 1000
HIDDEN_EVIDENCE = ("withdrawal", "recheck")


@dataclass
class Version:
    statement: str
    proposal_ids: list[str] = field(default_factory=list)
    people: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Outcome:
    item_id: str
    applied: str
    closed: tuple[str, ...]
    people: int
    stored: int
    note: str


def _norm(text: Any) -> str:
    return " ".join(str(text or "").split()).casefold()


def _reader() -> MemoryReader:
    return MemoryReader.organisation()


def _conflicts_on(item_id: str) -> list[dict]:
    from src.corporate_memory.conflict_owner import is_conflict
    from src.repositories import improvement_proposals_repo

    rows = improvement_proposals_repo().open_for_item(item_id, reader=_reader())
    return sorted(
        (r for r in rows if is_conflict(r) and str(r.get("target_id") or "") == item_id),
        key=lambda r: (str(r.get("created_at") or ""), str(r["id"])),
    )


def _evidence_people(proposal_ids: list[str]) -> dict[str, set[str]]:
    from src.brain_pages.load import EVIDENCE_LIMIT
    from src.repositories import improvement_proposals_repo

    found: dict[str, set[str]] = {p: set() for p in proposal_ids}
    if not proposal_ids:
        return found
    rows = improvement_proposals_repo().evidence_for_proposals(proposal_ids, limit=EVIDENCE_LIMIT, reader=_reader())
    for row in rows:
        if row.get("withdrawn_at") is not None or row.get("evidence_kind") in HIDDEN_EVIDENCE:
            continue
        if row.get("user_id"):
            found.setdefault(str(row["proposal_id"]), set()).add(str(row["user_id"]))
    return found


def tally(item_id: str) -> tuple[set[str], list[Version]]:
    from src.corporate_memory.autopilot import AUTOPILOT_ACTOR

    proposals = _conflicts_on(item_id)
    people = _evidence_people([str(p["id"]) for p in proposals])
    versions: dict[str, Version] = {}
    for proposal in proposals:
        statement = str((proposal.get("payload") or {}).get("statement") or "")
        key = _norm(statement)
        if not key:
            continue
        version = versions.setdefault(key, Version(statement))
        version.proposal_ids.append(str(proposal["id"]))
        version.people |= people.get(str(proposal["id"]), set())
    newer = set().union(*(v.people for v in versions.values())) if versions else set()
    stored = {p for p in _stored_people(item_id) if p != AUTOPILOT_ACTOR} - newer
    return stored, list(versions.values())


def _stored_people(item_id: str) -> set[str]:
    from src.repositories import memory_items_repo

    revisions = memory_items_repo().list_revisions(item_id, reader=_reader())
    proposal_ids = [str(r["proposal_id"]) for r in revisions if r.get("proposal_id")]
    said = _evidence_people(proposal_ids)
    people: set[str] = set().union(*said.values()) if said else set()
    people |= {str(r["created_by"]) for r in revisions if not r.get("proposal_id") and r.get("created_by")}
    return people


def winner(stored: set[str], versions: list[Version]) -> Version | None:
    ranked = sorted(versions, key=lambda v: len(v.people), reverse=True)
    if not ranked:
        return None
    best = ranked[0]
    if len(best.people) < MIN_PEOPLE or len(best.people) <= len(stored):
        return None
    if len(ranked) > 1 and len(ranked[1].people) >= len(best.people):
        return None
    return best


def people_settled(item_id: str) -> bool:
    from src.corporate_memory.autopilot import AUTOPILOT_ACTOR
    from src.repositories import decision_requests_repo, improvement_proposals_repo
    from src.repositories.decision_requests_pg import DECIDED

    decided = decision_requests_repo().memory_conflicts(statuses=[DECIDED], since=None, limit=CONFLICT_SCAN)
    origins = [str(r["origin_ref"]) for r in decided if r.get("origin_ref")]
    if not origins:
        return False
    proposals = improvement_proposals_repo().by_ids(origins, reader=_reader())
    return any(
        str(p.get("target_id") or "") == item_id and str(p.get("decided_by") or "") != AUTOPILOT_ACTOR
        for p in proposals
    )


def _people_word(count: int) -> str:
    return "1 person" if count == 1 else f"{count} people"


def settle_by_agreement(item_id: str) -> Outcome | None:
    from src.corporate_memory.autopilot import AUTOPILOT_ACTOR, autopilot_on
    from src.corporate_memory.review import ReviewError, decide
    from src.repositories import improvement_proposals_repo, memory_items_repo

    if not autopilot_on() or not item_id:
        return None
    item = memory_items_repo().get(item_id, reader=_reader())
    if item is None or item.get("status") != "active" or people_settled(item_id):
        return None
    stored, versions = tally(item_id)
    chosen = winner(stored, versions)
    if chosen is None:
        return None
    note = (
        f"{_people_word(len(chosen.people))} independently said this, in their own conversations; "
        f"what the Brain said came from {_people_word(len(stored))}."
    )
    proposals = improvement_proposals_repo()
    applied = chosen.proposal_ids[0]
    proposals.set_payload_value(
        applied, AGREEMENT_KEY, {"people": len(chosen.people), "stored": len(stored), "note": note}
    )
    try:
        decide(applied, decision="approve", actor_id=AUTOPILOT_ACTOR, note=note, policy_decision="auto")
    except ReviewError as exc:
        proposals.set_payload_value(applied, AGREEMENT_KEY, None)
        logger.info("brain agreement: %s on item %s not applied: %s", applied, item_id, exc.code)
        return None
    closed: list[str] = []
    others = [p for v in versions for p in v.proposal_ids if p != applied]
    for proposal_id in others:
        same = proposal_id in chosen.proposal_ids
        reason = (
            "The same version was applied by agreement."
            if same
            else f"Another version was applied by agreement: {_people_word(len(chosen.people))} said it."
        )
        proposals.set_payload_value(proposal_id, AGREEMENT_KEY, {"lost_to": applied, "note": reason})
        try:
            decide(proposal_id, decision="reject", actor_id=AUTOPILOT_ACTOR, note=reason, policy_decision="auto")
            closed.append(proposal_id)
        except ReviewError as exc:
            logger.info("brain agreement: %s not closed: %s", proposal_id, exc.code)
    logger.info(
        "brain agreement: item %s now says %r (%d people against %d); closed %d other versions",
        item_id,
        chosen.statement,
        len(chosen.people),
        len(stored),
        len(closed),
    )
    return Outcome(item_id, applied, tuple(closed), len(chosen.people), len(stored), note)
