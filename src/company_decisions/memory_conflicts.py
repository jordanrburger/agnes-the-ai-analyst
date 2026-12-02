from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy.engine import Connection

from src.company_decisions.errors import DecisionError

logger = logging.getLogger(__name__)

CHOICE_NEW = "new"
CHOICE_CURRENT = "current"
CHOICES = (CHOICE_NEW, CHOICE_CURRENT)
MAX_ITEM_READINGS = 4
MAX_DECISION_STATEMENT = 2000
REQUESTED_VIA = "chat"


def request_domain(domain_sets: Sequence[Sequence[str]]) -> str | None:
    distinct = {tuple(sorted(set(ds))) for ds in domain_sets}
    if len(distinct) != 1:
        return None
    only = next(iter(distinct))
    return only[0] if len(only) == 1 else None


def _clip(text: Any, limit: int) -> str:
    collapsed = " ".join(str(text or "").split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "…"


NEW_LABEL = "New statement"
CURRENT_LABEL = "In the Brain now"
NEW_IMPLIES = "The Brain changes to say this."
CURRENT_IMPLIES = "The Brain keeps what it says now; the new statement is dropped."
_LEGACY_QUESTION = re.compile(
    r"^Which is right about “(?P<subject>.*)”: corporate memory, or the newer statement\?$", re.S
)
_LEGACY_CURRENT = "In corporate memory now: "


def question_for(subject: str) -> str:
    return _clip(f"Which is right about “{subject}”?", 500)


def _readings(proposal: dict[str, Any], items: Sequence[dict[str, Any]]) -> list[dict[str, str]]:
    payload = proposal.get("payload") or {}
    readings = [
        {
            "label": NEW_LABEL,
            "statement": _clip(payload.get("statement"), 1000),
            "implies": NEW_IMPLIES,
            "choice": CHOICE_NEW,
        }
    ]
    for item in items[:MAX_ITEM_READINGS]:
        label = CURRENT_LABEL if len(items) == 1 else f"{CURRENT_LABEL}: {item.get('title') or item['id']}"
        readings.append(
            {
                "label": _clip(label, 120),
                "statement": _clip(item.get("statement"), 1000),
                "implies": CURRENT_IMPLIES,
                "choice": CHOICE_CURRENT,
            }
        )
    return readings


def _context(count: int) -> str:
    what = "what the Brain says" if count == 1 else f"{count} statements in the Brain"
    return (
        f"A new statement contradicts {what}. Until this is settled, agents get the Brain's version marked as "
        "disputed. Pick the one that is right: the new statement replaces what the Brain says now, or the Brain "
        "keeps it and the new statement is dropped."
    )


def _present_reading(reading: dict[str, Any], count: int) -> dict[str, Any]:
    label = str(reading.get("label") or "")
    if label == "The newer statement":
        return {**reading, "label": NEW_LABEL, "implies": NEW_IMPLIES, "choice": CHOICE_NEW}
    if label.startswith(_LEGACY_CURRENT):
        title = label[len(_LEGACY_CURRENT) :]
        shown = CURRENT_LABEL if count == 1 else _clip(f"{CURRENT_LABEL}: {title}", 120)
        return {**reading, "label": shown, "implies": CURRENT_IMPLIES, "choice": CHOICE_CURRENT}
    return reading


def present(row: dict[str, Any]) -> dict[str, Any]:
    from src.repositories.decision_requests_pg import ORIGIN_MEMORY_CONFLICT

    if row.get("origin") != ORIGIN_MEMORY_CONFLICT:
        return row
    legacy = _LEGACY_QUESTION.match(str(row.get("question") or ""))
    if legacy is None:
        return row
    readings = list(row.get("readings") or [])
    count = max(len(readings) - 1, 1)
    return {
        **row,
        "question": question_for(legacy.group("subject")),
        "context": _context(count),
        "readings": [_present_reading(dict(r), count) for r in readings],
    }


def _names(user_ids: Sequence[str]) -> list[str]:
    from src.repositories import users_repo

    info = users_repo().get_info_by_ids(list(dict.fromkeys(i for i in user_ids if i)))
    return [str(info[i].get("name") or "A colleague") for i in user_ids if i in info]


def _brain_url(item_id: str, viewer: Any) -> str | None:
    from app.instance_config import get_knowledge_enabled
    from src.brain_pages.sync import enabled, page_url_for_item

    try:
        if enabled():
            found = page_url_for_item(item_id, viewer)
            if found:
                return found
    except Exception:
        logger.warning("decision request: Brain page link for item %s unavailable", item_id, exc_info=True)
    return f"/knowledge/memory?sel={item_id}" if get_knowledge_enabled() else None


def _when(value: Any) -> str | None:
    return value.isoformat() if hasattr(value, "isoformat") else (str(value) if value else None)


def sides(request: dict[str, Any], viewer: Any) -> dict[str, Any] | None:
    from src.corporate_memory.conflict_reports import other_versions
    from src.repositories import memory_items_repo
    from src.repositories.decision_requests_pg import ORIGIN_MEMORY_CONFLICT, OPEN
    from src.corporate_memory.scope import MemoryReader

    if request.get("origin") != ORIGIN_MEMORY_CONFLICT or request.get("status") != OPEN:
        return None
    try:
        proposal, items, target = _settleable(request)
    except DecisionError:
        return None
    target_id = str(target["id"])
    payload = proposal.get("payload") or {}
    authors = [str(proposal["created_by"])] if proposal.get("created_by") else []
    authors += [str(p) for p in payload.get("evidence_people") or proposal.get("evidence_people") or [] if p]
    authors += [
        str(e["user_id"]) for e in proposal.get("evidence") or [] if e.get("user_id") and e.get("withdrawn_at") is None
    ]
    teachers = memory_items_repo().teachers([target_id], reader=MemoryReader.organisation())
    others = [i for i in items if str(i["id"]) != target_id and i.get("status") == "active"]
    subject = _clip(target.get("title") or proposal.get("subject") or request.get("question"), 300)
    return {
        "subject": subject,
        "question": question_for(subject),
        "current": {
            "choice": CHOICE_CURRENT,
            "label": CURRENT_LABEL,
            "statement": str(target.get("statement") or ""),
            "said_by": _names(sorted(teachers.get(target_id, frozenset()))),
            "said_at": _when(target.get("updated_at") or target.get("created_at")),
            "item_id": target_id,
            "url": _brain_url(target_id, viewer),
            "also": [_clip(i.get("statement"), 1000) for i in others],
        },
        "new": {
            "choice": CHOICE_NEW,
            "label": NEW_LABEL,
            "statement": str(payload.get("statement") or ""),
            "said_by": _names(list(dict.fromkeys(authors))),
            "said_at": _when(proposal.get("created_at")),
            "also": [_clip(v, 1000) for v in other_versions(payload)],
        },
    }


def autopilot() -> bool:
    from src.company_decisions.open_items import autopilot as on

    return on()


def _row(proposal: dict[str, Any]) -> dict[str, Any] | None:
    from src.corporate_memory.conflict_owner import (
        contradicted_item_ids,
        item_domains,
        organisation_wide,
        reached_item_ids,
    )
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import memory_items_repo
    from src.repositories.decision_requests_pg import ORIGIN_MEMORY_CONFLICT, new_request_id

    named = contradicted_item_ids(proposal)
    items_repo = memory_items_repo()
    found = (items_repo.get(n, reader=MemoryReader.organisation()) for n in named)
    items = [i for i in found if i is not None and i.get("status") == "active"]
    reached = [items_repo.get(n, reader=MemoryReader.organisation()) for n in reached_item_ids(proposal)]
    if not items or not organisation_wide(proposal, [i for i in reached if i is not None]):
        return None
    domains = item_domains([i["id"] for i in items])
    domain_sets = [domains.get(i["id"], []) for i in items]
    domain_sets.append(list((proposal.get("payload") or {}).get("domain_ids") or []))
    subject = _clip(items[0].get("title") or proposal.get("subject"), 300)
    return {
        "id": new_request_id(),
        "question": question_for(subject),
        "question_key": question_key_for(proposal["id"]),
        "context": _context(len(items)),
        "readings": _readings(proposal, items),
        "domain_id": None if autopilot() else request_domain(domain_sets),
        "origin": ORIGIN_MEMORY_CONFLICT,
        "origin_ref": proposal["id"],
        "requested_by": None,
        "requested_via": REQUESTED_VIA,
    }


def _fileable(proposal: dict[str, Any] | None) -> bool:
    from src.corporate_memory.conflict_owner import is_conflict
    from src.corporate_memory.conflict_reports import SCREENED_KEY
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    payload = (proposal or {}).get("payload") or {}
    return (
        proposal is not None
        and proposal.get("status") in OPEN_STATUSES
        and payload.get("admin_only") is not True
        and is_conflict(proposal)
        and (bool(payload.get(SCREENED_KEY)) or not autopilot())
    )


def question_key_for(proposal_id: str) -> str:
    from src.repositories import decision_requests_repo

    return decision_requests_repo().question_key(f"memory conflict {proposal_id}")


def file_for_proposal(proposal_id: str) -> dict[str, Any] | None:
    from app.instance_config import get_company_decisions_enabled
    from src.company_decisions import request_notify
    from src.company_decisions.routing import owners_for
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import decision_requests_repo, improvement_proposals_repo, memory_items_repo

    try:
        if not get_company_decisions_enabled():
            return None
        requests = decision_requests_repo()
        already = requests.find_open_for_key(question_key_for(proposal_id))
        if already is not None:
            return already
        proposals = improvement_proposals_repo()
        proposal = proposals.get(proposal_id, reader=MemoryReader.organisation())
        if not _fileable(proposal):
            return None
        row = _row(proposal)
        if row is None:
            return None
        with memory_items_repo().transaction() as conn:
            requests.lock_memory_conflict(conn, proposal_id)
            if not _fileable(proposals.lock(proposal_id, conn=conn)):
                return None
            filed, created, _voted = requests.file_open_within(conn, row)
        if created:
            request_notify.routed(filed, owners_for(filed["domain_id"]).user_ids, None)
            if autopilot():
                from src.brain_pages.sync import request_sync

                request_sync()
        return filed
    except Exception:
        logger.exception("decision request for memory conflict %s could not be filed", proposal_id)
        return None


def check_choice(request: dict[str, Any], choice: str | None) -> None:
    from src.repositories.decision_requests_pg import ORIGIN_MEMORY_CONFLICT

    if request["origin"] != ORIGIN_MEMORY_CONFLICT:
        if choice is not None:
            raise DecisionError("not_a_memory_conflict", 422)
        return
    if choice not in CHOICES:
        raise DecisionError("memory_conflict_choice_required", 422)


def _settleable(
    request: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    from src.corporate_memory.conflict_owner import contradicted_item_ids, organisation_wide
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo, memory_items_repo
    from src.repositories.improvement_proposals_pg import OPEN_STATUSES

    proposal = improvement_proposals_repo().get(request.get("origin_ref") or "", reader=MemoryReader.organisation())
    if proposal is None or proposal.get("status") not in OPEN_STATUSES:
        raise DecisionError("memory_conflict_proposal_not_open", 409)
    items_repo = memory_items_repo()
    found = (items_repo.get(i, reader=MemoryReader.organisation()) for i in contradicted_item_ids(proposal))
    items = [i for i in found if i is not None]
    target = items_repo.get(proposal.get("target_id") or "", reader=MemoryReader.organisation())
    if target is None or target.get("status") != "active":
        raise DecisionError("memory_conflict_target_not_active", 409)
    if not organisation_wide(proposal, [*items, target]):
        raise DecisionError("memory_conflict_not_organisation_wide", 409)
    return proposal, items, target


def chosen_statement(request: dict[str, Any], choice: str) -> tuple[str, str]:
    proposal, _items, target = _settleable(request)
    chosen = (proposal.get("payload") or {}).get("statement") if choice == CHOICE_NEW else target.get("statement")
    statement = str(chosen or "")
    if not statement.strip():
        raise DecisionError("memory_conflict_statement_empty", 422)
    return statement, _clip(target.get("title") or proposal.get("subject") or request.get("question"), 200)


def decision_payload(request: dict[str, Any], choice: str, payload: dict[str, Any]) -> dict[str, Any]:
    chosen, subject = chosen_statement(request, choice)
    if len(chosen.strip()) > MAX_DECISION_STATEMENT:
        raise DecisionError("memory_conflict_statement_too_long", 422)
    given = " ".join(str(payload.get("statement") or "").split())
    if given and given != " ".join(chosen.split()):
        raise DecisionError("memory_conflict_statement_mismatch", 422)
    title = " ".join(str(payload.get("title") or "").split()) or subject
    return {**payload, "statement": chosen, "title": title}


def _require_item_rights(request: dict[str, Any], owned: set[str] | None, conn: Connection) -> None:
    from src.corporate_memory.conflict_owner import contradicted_item_ids, item_domains
    from src.corporate_memory.scope import MemoryReader
    from src.repositories import improvement_proposals_repo

    if owned is None:
        return
    proposal = improvement_proposals_repo().get(request["origin_ref"], reader=MemoryReader.organisation()) or {}
    named = contradicted_item_ids(proposal)
    domains = item_domains(named, conn=conn)
    if not named or any(not domains.get(i) or not set(domains[i]) <= owned for i in named):
        raise DecisionError("memory_conflict_not_a_curator", 403)


def resolver(
    request: dict[str, Any], choice: str, actor_id: str, owned: set[str] | None
) -> Callable[[Connection, str], None]:
    from src.corporate_memory.review import ReviewError, decide

    def resolve(conn: Connection, decision_id: str) -> None:
        _require_item_rights(request, owned, conn)
        try:
            decide(
                request["origin_ref"],
                decision="approve" if choice == CHOICE_NEW else "reject",
                actor_id=actor_id,
                note=f"Decided through decision request {request['id']} ({decision_id}).",
                curated=owned,
                within=conn,
            )
        except ReviewError as exc:
            raise DecisionError(f"memory_conflict_{exc.code}", exc.status) from exc

    return resolve
