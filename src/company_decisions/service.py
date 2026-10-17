from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from src.company_decisions import notify
from src.company_decisions.contradictions import propose_retirements, qualifying_items
from src.company_decisions.errors import DecisionError
from src.company_decisions.request_links import (
    announce_answered,
    follow_replacement,
    request_closer,
    request_reopener,
)
from src.company_decisions.rights import can_see, owned_domain_ids, owns, person_id, user_holds_rights, visibility
from src.repositories import company_decisions_repo, memory_domains_repo, users_repo
from src.repositories.company_decisions_pg import ACTIVE, PENDING, STATUSES, DecisionStateError, new_decision_id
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


def get_decision(user: Any, decision_id: str, *, person_credential: bool) -> dict[str, Any]:
    row = company_decisions_repo().get(decision_id)
    if row is None or not can_see(visibility(user, person_credential=person_credential), row):
        raise DecisionError("decision_not_found", 404)
    return row


def can_see_row(user: Any, row: dict[str, Any], *, person_credential: bool) -> bool:
    return can_see(visibility(user, person_credential=person_credential), row)


def visible_predecessors(user: Any, rows: list[dict[str, Any]], *, person_credential: bool) -> dict[str, dict[str, Any]]:
    view = visibility(user, person_credential=person_credential)
    predecessor_ids = {row["supersedes_id"] for row in rows if row.get("supersedes_id")}
    fetched = company_decisions_repo().get_many(predecessor_ids)
    found = {
        predecessor_id: predecessor if can_see(view, predecessor) else None
        for predecessor_id, predecessor in fetched.items()
    }
    return {
        row["id"]: found[row["supersedes_id"]]
        for row in rows
        if found.get(row.get("supersedes_id")) is not None
    }


def _person_row(user: Any, decision_id: str) -> dict[str, Any]:
    return get_decision(user, decision_id, person_credential=True)


def list_decisions(
    user: Any,
    *,
    person_credential: bool,
    status: str,
    domain_id: str | None,
    q: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], bool]:
    statuses = list(STATUSES) if status == "all" else [status]
    view = visibility(user, person_credential=person_credential)
    rows = company_decisions_repo().list_visible(
        statuses=statuses,
        domain_id=domain_id,
        q=q,
        limit=limit + 1,
        offset=offset,
        admin=view.owned is None,
        reach_domain_ids=view.audience.domain_ids,
        reach_domainless=not view.audience.restricted,
        owned_domain_ids=view.owned or set(),
        party_user_id=view.party_user_id,
    )
    return rows[:limit], len(rows) > limit


def _owner_row(user: Any, decision_id: str) -> dict[str, Any]:
    row = _person_row(user, decision_id)
    if not owns(owned_domain_ids(user), row["domain_id"]):
        raise DecisionError("decision_rights_required", 403)
    return row


def prepare_record(
    user: Any, payload: dict[str, Any], *, supersedes_id: str | None = None
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    actor = person_id(user)
    owned = owned_domain_ids(user)
    predecessor = _person_row(user, supersedes_id) if supersedes_id is not None else None
    if predecessor is not None and "domain_id" not in payload:
        domain_id = predecessor["domain_id"]
    else:
        domain_id = payload.get("domain_id")
    if actor is None or not owns(owned, domain_id):
        raise DecisionError("decision_rights_required", 403)
    if domain_id is not None and memory_domains_repo().get(domain_id) is None:
        raise DecisionError("unknown_domain", 422)
    if predecessor is not None and not owns(owned, predecessor["domain_id"]):
        raise DecisionError("decision_rights_required", 403)
    decider_id = payload.get("decided_by_user_id") or actor
    decider = users_repo().get_by_id(decider_id)
    if decider is None or not is_person(decider) or not decider.get("active", True):
        raise DecisionError("unknown_decider", 422)
    on_behalf = decider_id != actor
    if on_behalf and not user_holds_rights(decider_id, domain_id):
        raise DecisionError("decider_lacks_decision_rights", 422)
    if on_behalf and predecessor is not None and not user_holds_rights(decider_id, predecessor["domain_id"]):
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
    if on_behalf and payload.get("contradicted_item_ids"):
        raise DecisionError("contradicted_items_by_decider_only", 422)
    return row, predecessor


def record(user: Any, payload: dict[str, Any], *, supersedes_id: str | None = None) -> tuple[dict[str, Any], list[str]]:
    row, _predecessor = prepare_record(user, payload, supersedes_id=supersedes_id)
    actor = person_id(user)
    on_behalf = row["status"] == PENDING
    contradicted = qualifying_items(user, row["domain_id"], payload.get("contradicted_item_ids") or [])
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
    else:
        propose_retirements(created, contradicted, actor)
        if supersedes_id is not None:
            follow_replacement(supersedes_id, created["id"])
    for r in rejected:
        notify.rejected(r, actor)
    return created, [r["id"] for r in rejected]


def _confirm_refusal(user: Any, row: dict[str, Any], owned: set[str] | None) -> str | None:
    actor = person_id(user)
    if actor is None or row["decided_by_user_id"] != actor:
        return "not_the_decider"
    if not owns(owned, row["domain_id"]):
        return "decision_rights_required"
    if row["supersedes_id"] is not None:
        predecessor = company_decisions_repo().get(row["supersedes_id"])
        if predecessor is not None and not owns(owned, predecessor["domain_id"]):
            return "decision_rights_required"
    return None


def may_confirm(user: Any, row: dict[str, Any], owned: set[str] | None) -> bool:
    return row["status"] == PENDING and _confirm_refusal(user, row, owned) is None


def confirm(user: Any, decision_id: str) -> dict[str, Any]:
    row = _person_row(user, decision_id)
    actor = person_id(user)
    refusal = _confirm_refusal(user, row, owned_domain_ids(user))
    if refusal is not None:
        raise DecisionError(refusal, 403)
    repo = company_decisions_repo()
    try:
        confirmed = repo.confirm(decision_id, then=request_closer(row))
    except DecisionStateError as exc:
        if exc.code != "predecessor_not_active":
            raise _translated(exc) from exc
        refused = repo.get(decision_id)
        if refused is not None:
            notify.rejected(refused, actor)
        raise DecisionError(exc.code, 409, refused=refused) from exc
    notify.settled(confirmed, "Confirmed")
    if confirmed.get("supersedes_id"):
        follow_replacement(confirmed["supersedes_id"], confirmed["id"])
    announce_answered(confirmed, actor)
    return confirmed


def reject(user: Any, decision_id: str, note: str) -> dict[str, Any]:
    row = _person_row(user, decision_id)
    actor = person_id(user)
    if actor is None or actor not in (row["decided_by_user_id"], row["recorded_by"]):
        raise DecisionError("not_a_party", 403)
    rejected = _state(
        company_decisions_repo().reject, decision_id, actor_id=actor, note=note, then=request_reopener()
    )
    notify.rejected(rejected, actor, "Withdrawn" if actor == rejected["recorded_by"] else "Not confirmed")
    return rejected


def retire(user: Any, decision_id: str, reason: str) -> tuple[dict[str, Any], list[str]]:
    _owner_row(user, decision_id)
    actor = person_id(user)
    retired, rejected = _state(company_decisions_repo().retire, decision_id, actor_id=actor, reason=reason)
    follow_replacement(decision_id, None)
    notify.retired(retired, actor)
    for r in rejected:
        notify.rejected(r, actor)
    return retired, [r["id"] for r in rejected]


def reaffirm(user: Any, decision_id: str, review_by: date | None) -> dict[str, Any]:
    _owner_row(user, decision_id)
    return _state(company_decisions_repo().reaffirm, decision_id, actor_id=person_id(user), review_by=review_by)


def edit(user: Any, decision_id: str, fields: dict[str, Any]) -> dict[str, Any]:
    row = _owner_row(user, decision_id)
    if row["status"] != ACTIVE:
        raise DecisionError("not_active", 409)
    if not fields:
        return row
    if "title" in fields:
        fields = {**fields, "title": fields["title"].strip()}
    return _state(company_decisions_repo().update_fields, decision_id, fields)
