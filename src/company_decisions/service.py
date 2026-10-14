from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.company_decisions import notify
from src.company_decisions.errors import DecisionError
from src.company_decisions.rights import owned_domain_ids, owns, person_id, reaches, user_holds_rights
from src.corporate_memory.delivery import audience_for
from src.repositories import company_decisions_repo, memory_domains_repo, users_repo
from src.repositories.company_decisions_pg import (
    ACTIVE,
    PENDING,
    REJECTED,
    STATUSES,
    DecisionStateError,
    new_decision_id,
)
from src.service_accounts import is_person

_FUTURE_SLACK = timedelta(minutes=5)


def _translated(exc: DecisionStateError) -> DecisionError:
    return DecisionError(exc.code, 404 if exc.code == "decision_not_found" else 409)


def _state(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except DecisionStateError as exc:
        raise _translated(exc) from exc


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def can_see(user: Any, row: dict[str, Any]) -> bool:
    if owns(owned_domain_ids(user), row["domain_id"]):
        return True
    if row["status"] in (PENDING, REJECTED):
        pid = person_id(user)
        return pid is not None and pid in (row["recorded_by"], row["decided_by_user_id"])
    return row["status"] == ACTIVE and reaches(audience_for(user), row["domain_id"])


def get_decision(user: Any, decision_id: str) -> dict[str, Any]:
    row = company_decisions_repo().get(decision_id)
    if row is None or not can_see(user, row):
        raise DecisionError("decision_not_found", 404)
    return row


def list_decisions(
    user: Any, *, status: str, domain_id: str | None, q: str | None, limit: int, offset: int
) -> tuple[list[dict[str, Any]], bool]:
    statuses = list(STATUSES) if status == "all" else [status]
    owned = owned_domain_ids(user)
    audience = audience_for(user)
    rows = company_decisions_repo().list_visible(
        statuses=statuses,
        domain_id=domain_id,
        q=q,
        limit=limit + 1,
        offset=offset,
        admin=owned is None,
        reach_domain_ids=audience.domain_ids,
        reach_domainless=not audience.restricted,
        owned_domain_ids=owned or set(),
        party_user_id=person_id(user),
    )
    return rows[:limit], len(rows) > limit


def _owner_row(user: Any, decision_id: str) -> dict[str, Any]:
    row = get_decision(user, decision_id)
    if not owns(owned_domain_ids(user), row["domain_id"]):
        raise DecisionError("decision_rights_required", 403)
    return row


def record(user: Any, payload: dict[str, Any], *, supersedes_id: str | None = None) -> tuple[dict[str, Any], list[str]]:
    actor = person_id(user)
    owned = owned_domain_ids(user)
    predecessor = get_decision(user, supersedes_id) if supersedes_id is not None else None
    if predecessor is not None and "domain_id" not in payload:
        domain_id = predecessor["domain_id"]
    else:
        domain_id = payload.get("domain_id")
    if domain_id is not None and memory_domains_repo().get(domain_id) is None:
        raise DecisionError("unknown_domain", 422)
    if actor is None or not owns(owned, domain_id):
        raise DecisionError("decision_rights_required", 403)
    if predecessor is not None and not owns(owned, predecessor["domain_id"]):
        raise DecisionError("decision_rights_required", 403)
    decider_id = payload.get("decided_by_user_id") or actor
    decider = users_repo().get_by_id(decider_id)
    if decider is None or not is_person(decider) or not decider.get("active", True):
        raise DecisionError("unknown_decider", 422)
    on_behalf = decider_id != actor
    if on_behalf and not user_holds_rights(decider_id, domain_id):
        raise DecisionError("decider_lacks_decision_rights", 422)
    now = datetime.now(UTC)
    decided_at = _aware(payload.get("decided_at") or now)
    if decided_at > now + _FUTURE_SLACK:
        raise DecisionError("decided_at_in_future", 422)
    row = {
        "id": new_decision_id(),
        "title": payload["title"].strip(),
        "statement": payload["statement"].strip(),
        "rationale": payload.get("rationale"),
        "domain_id": domain_id,
        "status": PENDING if on_behalf else ACTIVE,
        "decided_by_user_id": decider_id,
        "decided_by_name": decider.get("name") or decider["email"],
        "decided_at": decided_at,
        "recorded_by": actor,
        "confirmed_at": None if on_behalf else now,
        "supersedes_id": supersedes_id,
        "review_by": payload.get("review_by"),
        "source_refs": [{"type": r["type"], "id": r["id"]} for r in payload.get("source_refs") or []],
    }
    repo = company_decisions_repo()
    rejected: list[dict[str, Any]] = []
    if supersedes_id is None:
        created = repo.insert(row)
    elif on_behalf:
        created = _state(repo.insert_pending_successor, row)
    else:
        created, rejected = _state(repo.insert_superseding, row)
    if on_behalf:
        notify.confirmation_requested(created)
    for r in rejected:
        notify.rejected(r, actor)
    return created, [r["id"] for r in rejected]


def confirm(user: Any, decision_id: str) -> dict[str, Any]:
    row = get_decision(user, decision_id)
    actor = person_id(user)
    if actor is None or row["decided_by_user_id"] != actor:
        raise DecisionError("not_the_decider", 403)
    if not owns(owned_domain_ids(user), row["domain_id"]):
        raise DecisionError("decision_rights_required", 403)
    repo = company_decisions_repo()
    try:
        confirmed = repo.confirm(decision_id)
    except DecisionStateError as exc:
        if exc.code == "predecessor_not_active":
            refused = repo.get(decision_id)
            if refused is not None:
                notify.rejected(refused, actor)
        raise _translated(exc) from exc
    notify.settled(confirmed, "Confirmed")
    return confirmed


def reject(user: Any, decision_id: str, note: str) -> dict[str, Any]:
    row = get_decision(user, decision_id)
    actor = person_id(user)
    if actor is None or actor not in (row["decided_by_user_id"], row["recorded_by"]):
        raise DecisionError("not_a_party", 403)
    rejected = _state(company_decisions_repo().reject, decision_id, actor_id=actor, note=note)
    notify.rejected(rejected, actor, "Withdrawn" if actor == rejected["recorded_by"] else "Not confirmed")
    return rejected


def retire(user: Any, decision_id: str, reason: str) -> tuple[dict[str, Any], list[str]]:
    _owner_row(user, decision_id)
    actor = person_id(user)
    retired, rejected = _state(company_decisions_repo().retire, decision_id, actor_id=actor, reason=reason)
    notify.retired(retired, actor)
    for r in rejected:
        notify.rejected(r, actor)
    return retired, [r["id"] for r in rejected]


def reaffirm(user: Any, decision_id: str, review_by: date | None) -> dict[str, Any]:
    _owner_row(user, decision_id)
    return _state(company_decisions_repo().reaffirm, decision_id, actor_id=person_id(user), review_by=review_by)


def edit(user: Any, decision_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    row = _owner_row(user, decision_id)
    if not fields:
        return row
    if "title" in fields:
        fields = {**fields, "title": fields["title"].strip()}
    return _state(company_decisions_repo().update_fields, decision_id, fields)
