from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException

from app.api.people_gate import acting_user_id, refuse_shared_run, require_capabilities
from app.api.people_models import CapabilityEvidenceAsk, CapabilityEvidenceDecision
from app.auth.agent_management import PERSON_CREDENTIAL_REQUIRED, require_person_credential
from app.auth.dependencies import get_current_user
from src.audit_helpers import log_safe

router = APIRouter(prefix="/api/v1/capability-evidence", tags=["capabilities"])


def _refuse(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"error": code, "message": message})


def _not_found() -> HTTPException:
    return _refuse(404, "capability_evidence_not_found", "No piece of work done for you has this key.")


def _caller(user: Any) -> str:
    refuse_shared_run(user, "evidence asks")
    caller = acting_user_id(user)
    if not caller:
        raise HTTPException(
            status_code=403,
            detail={"code": PERSON_CREDENTIAL_REQUIRED, "message": "Capability evidence is answered by one person."},
        )
    return caller


def _find(evidence_key: str, caller: str) -> tuple[dict[str, Any], dict[str, Any] | None]:
    from src.people.capabilities import LOOKBACK_DAYS
    from src.people.evidence import derive_between, derive_for_receiver
    from src.repositories import capability_evidence_repo

    stored = capability_evidence_repo().get_by_key(evidence_key)
    if stored is not None:
        if stored.get("receiver_user_id") != caller:
            raise _not_found()
        return dict(stored), stored
    since = datetime.now(UTC) - timedelta(days=LOOKBACK_DAYS)
    for item in derive_for_receiver(caller, since=since):
        if item["evidence_key"] == evidence_key:
            return dict(item), None
    for item in derive_between(caller, _asked_holders(evidence_key, caller), since=since):
        if item["evidence_key"] == evidence_key:
            return dict(item), None
    raise _not_found()


def _asked_holders(evidence_key: str, caller: str) -> list[tuple[str, str]]:
    from src.repositories import agents_repo, notifications_inbox_repo, users_repo

    asks = notifications_inbox_repo().open_by_event_prefix("capability_evidence", f"capability_evidence:{evidence_key}")
    emails = {
        unquote(str(a.get("url") or "").rsplit("/", 1)[-1])
        for a in asks
        if a.get("user_id") == caller and a.get("target_id") == evidence_key and a.get("url")
    }
    holders: list[tuple[str, str]] = []
    for email in sorted(e for e in emails if e):
        account = users_repo().get_by_email_ci(email)
        if account is None:
            continue
        holders.append(("person", str(account["id"])))
        holders += [("agent", str(a["id"])) for a in agents_repo().list_for_user(str(account["id"]))]
    return holders


def _choice_rows(holder_kind: str, holder_id: str, holder: dict[str, Any], caller: str) -> list[dict[str, Any]]:
    from src.people.capabilities import may_see
    from src.people.hidden import hidden_people
    from src.people.place import visible_agent_ids
    from src.repositories import capabilities_repo
    from src.repositories.capabilities_pg import LISTED_STATES

    holders = [(holder_kind, holder_id)]
    owner_id = (holder.get("accountable") or {}).get("user_id")
    if holder_kind == "agent" and owner_id:
        holders.append(("person", str(owner_id)))
    found = capabilities_repo().for_holders(holders, LISTED_STATES)
    rows = [row for pair in holders for row in found.get(pair, [])]
    if not rows:
        return []
    owners = {holder_id: owner_id} if holder_kind == "agent" else {}
    visible = visible_agent_ids(caller) if holder_kind == "agent" else set()
    hidden = hidden_people()
    return [r for r in rows if may_see(r, caller, visible_agents=visible, agent_owners=owners, hidden=hidden)]


def _holder_name(holder: dict[str, Any]) -> str:
    if holder.get("kind") == "agent":
        return str((holder.get("agent") or {}).get("name") or "An agent")
    person = holder.get("person") or {}
    return str(person.get("name") or person.get("email") or "Someone")


def _ask(item: dict[str, Any], stored: dict[str, Any] | None, caller: str) -> dict[str, Any]:
    from src.people.capabilities import holder_ref, outputs
    from src.people.evidence import summary, topics_for

    holder = holder_ref(item["holder_kind"], item["holder_id"])
    if holder is None:
        raise _not_found()
    rows = _choice_rows(item["holder_kind"], item["holder_id"], holder, caller)
    choices = outputs(rows, caller)
    if stored is not None:
        state = "confirmed" if stored.get("receiver_confirmed_at") is not None else "declined"
        suggested = stored.get("capability_id")
    else:
        state = "open"
        topic = topics_for([item]).get(item["evidence_key"])
        on_topic = [r["id"] for r in rows if topic and r.get("topic_id") == topic]
        suggested = on_topic[0] if on_topic else (rows[0]["id"] if len(rows) == 1 else None)
    return {
        "evidence_key": item["evidence_key"],
        "kind": item["kind"],
        "holder": holder,
        "occurred_at": item["occurred_at"],
        "summary": summary(item["kind"], _holder_name(holder)),
        "href": None,
        "state": state,
        "choices": choices,
        "suggested_capability_id": suggested,
    }


@router.get("/{evidence_key}", response_model=CapabilityEvidenceAsk)
def get_capability_evidence(
    evidence_key: str,
    user: Any = Depends(get_current_user),
    _gate: None = Depends(require_capabilities),
) -> dict[str, Any]:
    """Read one piece of work someone did for you that Agnes asks you about: its kind, who did it, when, a summary built from the kind and the holder (never from the conversation), whether you answered (`open`, `confirmed`, `declined`), and the holder's declared, confirmed and stale Capabilities you may pick from (`choices`, with `suggested_capability_id`). Only the person the work was done for can read it; anyone else gets `404 capability_evidence_not_found`, and an agent shared with them `403 person_credential_required`. While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
    caller = _caller(user)
    item, stored = _find(evidence_key, caller)
    return _ask(item, stored, caller)


def _answer(
    evidence_key: str, caller: str, *, confirm: bool, capability_id: str | None, use_suggested: bool = True
) -> dict[str, Any]:
    from app.notifications import resolve_notifications
    from src.people.capabilities import recompute
    from src.people.evidence import topics_for
    from src.repositories import capability_evidence_repo

    item, stored = _find(evidence_key, caller)
    if stored is not None:
        raise _refuse(409, "capability_evidence_decided", "You already answered this.")
    ask = _ask(item, None, caller)
    linked: str | None = None
    if confirm:
        choice_ids = {c["id"] for c in ask["choices"]}
        if capability_id and capability_id not in choice_ids:
            raise _refuse(
                400,
                "capability_evidence_choice_invalid",
                "Pick one of the holder's active Capabilities, or none.",
            )
        linked = capability_id or (ask["suggested_capability_id"] if use_suggested else None)
    now = datetime.now(UTC)
    row = capability_evidence_repo().record(
        {
            "evidence_key": evidence_key,
            "capability_id": linked,
            "holder_kind": item["holder_kind"],
            "holder_id": item["holder_id"],
            "kind": item["kind"],
            "ref": str(item["ref"])[:200],
            "receiver_user_id": caller,
            "receiver_confirmed_at": now if confirm else None,
            "receiver_declined_at": None if confirm else now,
            "topic_id": topics_for([item]).get(evidence_key),
            "occurred_at": item["occurred_at"],
        }
    )
    if row is None:
        raise _refuse(409, "capability_evidence_decided", "You already answered this.")
    if linked:
        recompute(linked)
    log_safe(
        user_id=caller,
        action="capability_evidence.confirm" if confirm else "capability_evidence.decline",
        resource=f"capability_evidence:{evidence_key}",
        params={"evidence_key": evidence_key, "kind": item["kind"], "capability_id": linked},
    )
    resolve_notifications(
        f"capability_evidence:{evidence_key}", "Confirmed" if confirm else "Not really", by_user_id=caller
    )
    return _ask(row, row, caller)


@router.post("/{evidence_key}/confirm", response_model=CapabilityEvidenceAsk)
def confirm_capability_evidence(
    evidence_key: str,
    body: CapabilityEvidenceDecision,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_capabilities),
) -> dict[str, Any]:
    """Say that a piece of work someone did for you helped. It counts on the holder's card as one confirmation from you; nobody else sees which piece of work it was. `capability_id` picks which of the holder's Capabilities it belongs to (one of `choices`, else `400 capability_evidence_choice_invalid`); without it the suggested one is used, or none; an explicit `null` links none. A second answer gets `409 capability_evidence_decided`; someone the work was not done for gets `404 capability_evidence_not_found`. An agent run cannot answer (`403 person_credential_required`). While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
    return _answer(
        evidence_key,
        str(user["id"]),
        confirm=True,
        capability_id=body.capability_id,
        use_suggested="capability_id" not in body.model_fields_set,
    )


@router.post("/{evidence_key}/decline", response_model=CapabilityEvidenceAsk)
def decline_capability_evidence(
    evidence_key: str,
    user: dict = Depends(require_person_credential),
    _gate: None = Depends(require_capabilities),
) -> dict[str, Any]:
    """Say that a piece of work someone did for you did not really help. It counts nothing, and Agnes never asks about it again. A second answer gets `409 capability_evidence_decided`; someone the work was not done for gets `404 capability_evidence_not_found`. An agent run cannot answer (`403 person_credential_required`). While Capabilities are switched off on the instance it answers `409 capabilities_disabled`."""
    return _answer(evidence_key, str(user["id"]), confirm=False, capability_id=None)
