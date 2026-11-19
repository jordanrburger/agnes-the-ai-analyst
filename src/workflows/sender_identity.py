from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows import definition_view as view
from src.workflows import reply_mailbox, rights
from src.workflows.errors import WorkflowError
from src.workflows.validator import iter_steps

SENDER_CONNECTION = "agnes-mail"
SENDER_KIND = "sender_identity"
SEND_CONTRACT = "email.send"
REPLIES_CONTRACT = "email.find_replies"


@dataclass(frozen=True)
class SenderRequirement:
    sender_email: str
    sender_user_id: str | None
    recipients: tuple[str, ...]
    contract_fingerprint: str
    disclosure_digest: str
    uses_replies: bool
    reply_domain: str = ""


def _digest(value: Any) -> str:
    body = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


def sender_email(definition: dict[str, Any]) -> str | None:
    found = view.binding_entry(definition, f"$bindings.{contract_registry.EMAIL_SENDER_BINDING}")
    if found is None or found[0] != "person" or not isinstance(found[1], str):
        return None
    return found[1].strip().lower()


def send_steps(definition: dict[str, Any]) -> list[str]:
    return [name for name, contract, _input in view.call_steps(definition) if contract == SEND_CONTRACT]


def send_recipients(definition: dict[str, Any]) -> tuple[str, ...]:
    found: set[str] = set()
    for step in send_steps(definition):
        found |= view.step_destinations(definition, step, SEND_CONTRACT) or set()
    return tuple(sorted(found))


def uses_replies(definition: dict[str, Any]) -> bool:
    return any(contract == REPLIES_CONTRACT for _s, contract, _i in view.call_steps(definition))


def disclosure_sources(definition: dict[str, Any], disclosure: dict[str, Any]) -> list[list[Any]]:
    from src.workflows.actions.disclosure import _resolved_side

    seen: set[tuple[Any, Any]] = set()
    for group in ("acknowledgements_required", "blocked"):
        for pair in disclosure.get(group, []):
            destination = pair.get("destination") or {}
            if destination.get("kind") != "email":
                continue
            seen.add(_resolved_side(definition, pair.get("source")))
    return [[kind, value] for kind, value in sorted(seen, key=lambda item: (str(item[0]), str(item[1])))]


def disclosure_digest(definition: dict[str, Any], disclosure: dict[str, Any]) -> str:
    return _digest(
        {
            "sources": disclosure_sources(definition, disclosure),
            "replies_received_at": reply_mailbox.reply_domain(),
        }
    )


def requirement(definition: dict[str, Any], disclosure: dict[str, Any]) -> SenderRequirement | None:
    contract = contract_registry.get_contract(SEND_CONTRACT)
    if contract is None or not send_steps(definition):
        return None
    email = sender_email(definition)
    if email is None:
        return None
    user = rights.user_by_email(email)
    return SenderRequirement(
        sender_email=email,
        sender_user_id=user["id"] if user else None,
        recipients=send_recipients(definition),
        contract_fingerprint=contract.fingerprint(),
        disclosure_digest=disclosure_digest(definition, disclosure),
        uses_replies=uses_replies(definition),
        reply_domain=reply_mailbox.reply_domain(),
    )


def scope_for(req: SenderRequirement) -> dict[str, Any]:
    return {
        "kind": SENDER_KIND,
        "operations": [SEND_CONTRACT],
        "recipients": list(req.recipients),
        "contract_fingerprint": req.contract_fingerprint,
        "disclosure_digest": req.disclosure_digest,
        "reply_domain": req.reply_domain,
    }


def scope_matches(scope: dict[str, Any] | None, req: SenderRequirement) -> str | None:
    held = scope or {}
    if held.get("kind") != SENDER_KIND:
        return "this is not a consent to send in a person's name"
    if list(held.get("recipients") or []) != list(req.recipients):
        return "the recipients of the workflow are not the ones the sender agreed to"
    if held.get("contract_fingerprint") != req.contract_fingerprint:
        return "the email action changed since the sender agreed"
    if held.get("disclosure_digest") != req.disclosure_digest:
        return "the data that can reach the email changed since the sender agreed"
    if held.get("reply_domain", "") != req.reply_domain:
        return "the domain that receives replies changed since the sender agreed"
    return None


def live_sender_row(rows: list[dict[str, Any]], req: SenderRequirement) -> dict[str, Any] | None:
    for row in reversed(rows):
        if (
            row["person_user_id"] == req.sender_user_id
            and rights.norm_connection(row["connection_ref"]) == SENDER_CONNECTION
            and scope_matches(row.get("scope"), req) is None
        ):
            return row
    return None


def pin_for(req: SenderRequirement, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "person_user_id": req.sender_user_id,
        "consent_id": row["id"],
        "recipients": list(req.recipients),
        "contract_fingerprint": req.contract_fingerprint,
        "disclosure_digest": req.disclosure_digest,
    }


def candidate_requirements(artifact_id: str, owner_user_id: str) -> list[tuple[int, dict[str, Any], SenderRequirement]]:
    from src.repositories import workflow_activations_repo, workflows_repo
    from src.workflows import service

    repo = workflows_repo()
    rows: list[dict[str, Any]] = []
    latest = repo.latest_version(artifact_id)
    if latest is not None:
        rows.append(latest)
    active = workflow_activations_repo().get_active(artifact_id)
    if active is not None:
        pinned = repo.get_version(artifact_id, active["version_number"])
        if pinned is not None and all(pinned["version_number"] != r["version_number"] for r in rows):
            rows.append(pinned)
    found: list[tuple[int, dict[str, Any], SenderRequirement]] = []
    invalid: list[int] = []
    for row in rows:
        definition = row["definition"]
        result = service.validate(
            definition, owner_user_id=owner_user_id, artifact_id=artifact_id, actor={"id": owner_user_id}
        )
        if not result.valid:
            invalid.append(int(row["version_number"]))
            continue
        req = requirement(definition, result.disclosure)
        if req is not None:
            found.append((int(row["version_number"]), definition, req))
    if invalid and len(invalid) == len(rows):
        from src.workflows import consents as consent_rules

        raise consent_rules.ConsentInvalid("the workflow does not validate, so what it sends cannot be confirmed")
    return found


def grant(
    *,
    person_user_id: str,
    artifact_id: str,
    operations: list[str],
    recipients: list[str] | None,
    acknowledged_disclosure_digest: str | None,
    contract_fingerprint: str | None,
    definition_version: int | None,
    expires_at: datetime | None,
    succession_allowed: bool,
    now: datetime | None = None,
) -> dict[str, Any]:
    from src.repositories import workflow_authority_repo, workflows_repo
    from src.workflows import consents as consent_rules

    clock = now or datetime.now(UTC)
    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise WorkflowError("no such workflow")
    if workflow["owner_user_id"] is None:
        raise WorkflowError("the workflow has no owner; an administrator has to assign one first")
    if not operations or any(op != SEND_CONTRACT for op in operations):
        raise consent_rules.ConsentInvalid(f"a sender consent covers {SEND_CONTRACT} only")
    if not rights.user_is_active(person_user_id):
        raise consent_rules.ConsentInvalid("your account is not active")
    candidates = [
        (number, req)
        for number, _definition, req in candidate_requirements(artifact_id, workflow["owner_user_id"])
        if req.sender_user_id == person_user_id
    ]
    if not candidates:
        raise consent_rules.ConsentNotRequested("this workflow does not ask to send email in your name")
    if any(req.sender_user_id == workflow["owner_user_id"] for _n, req in candidates):
        raise consent_rules.ConsentNotRequested("you own this workflow; sending in your own name needs no consent")
    if recipients is None or acknowledged_disclosure_digest is None or contract_fingerprint is None:
        raise consent_rules.ConsentInvalid(
            "confirm the recipients, the data that can reach the email, the action version and the workflow version"
        )
    if definition_version is None:
        raise consent_rules.ConsentInvalid("name the workflow version you reviewed")
    match = next((req for number, req in candidates if number == definition_version), None)
    if match is None:
        raise consent_rules.ConsentInvalid(
            "that workflow version is no longer the latest or the active one; review the current version"
        )
    submitted = (
        sorted({a.strip().lower() for a in recipients}),
        acknowledged_disclosure_digest,
        contract_fingerprint,
    )
    if submitted != (list(match.recipients), match.disclosure_digest, match.contract_fingerprint):
        raise consent_rules.ConsentInvalid(
            "what you confirmed (recipients, data that can reach the email, action version) is not what that "
            "workflow version sends"
        )
    if not match.recipients:
        raise consent_rules.ConsentInvalid("the workflow names no recipients")
    if expires_at is not None:
        expiry = expires_at if expires_at.tzinfo else expires_at.replace(tzinfo=UTC)
        if expiry <= clock:
            raise consent_rules.ConsentInvalid("the consent would already be expired")
    else:
        expiry = None
    row = workflow_authority_repo().grant_consent(
        artifact_id=artifact_id,
        person_user_id=person_user_id,
        connection_ref=SENDER_CONNECTION,
        scope={**scope_for(match), "definition_version": definition_version},
        expires_at=expiry,
        succession_allowed=succession_allowed,
        expected_owner=workflow["owner_user_id"],
    )
    consent_rules._notify_owner(
        workflow["owner_user_id"],
        person_user_id,
        artifact_id,
        "consent_granted",
        f"granted {row['id']}",
        SENDER_CONNECTION,
    )
    row["reactivation_required"] = consent_rules._has_active(artifact_id)
    return row


def step_uses_send(definition: dict[str, Any]) -> bool:
    return any(
        isinstance(body, dict) and (body.get("call") or body.get("action")) == SEND_CONTRACT
        for _name, body in iter_steps(definition.get("do") or [])
    )


def requirement_from_head(definition: dict[str, Any], owner_user_id: str, artifact_id: str) -> SenderRequirement | None:
    from src.workflows import service

    result = service.validate(
        definition, owner_user_id=owner_user_id, artifact_id=artifact_id, actor={"id": owner_user_id}
    )
    if not result.valid:
        raise WorkflowError("the activated definition no longer validates")
    return requirement(definition, result.disclosure)


def authorize_problem(
    activation: dict[str, Any],
    definition: dict[str, Any],
    owner_user_id: str,
    live_rows: list[dict[str, Any]],
    resources: tuple[str, ...],
) -> tuple[str, str] | None:
    try:
        req = requirement_from_head(definition, owner_user_id, activation["artifact_id"])
    except WorkflowError as exc:
        return "sender_unknown", str(exc)
    if req is None:
        return "sender_unknown", "the activated workflow names no sender"
    if req.sender_user_id is None or not rights.user_is_active(req.sender_user_id):
        return "sender_inactive", "the person this email is sent for is not an active account"
    if req.sender_user_id == owner_user_id:
        return None
    pin = (activation["pins"] or {}).get("sender_identity")
    if not isinstance(pin, dict) or pin.get("person_user_id") != req.sender_user_id:
        return "sender_consent_missing", "the sender's consent was not part of the activation"
    live = {r["id"]: r for r in live_rows}
    row = live.get(pin.get("consent_id"))
    if row is None or row["person_user_id"] != req.sender_user_id:
        return "sender_consent_not_live", "the sender's consent was revoked or has expired"
    problem = scope_matches(row.get("scope"), req)
    if problem:
        return "sender_consent_scope", problem
    held = set((row.get("scope") or {}).get("recipients") or [])
    extra = sorted(set(resources) - held)
    if extra:
        return "sender_consent_scope", f"the sender did not agree to send to {', '.join(extra)}"
    return None
