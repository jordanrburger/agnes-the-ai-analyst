from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from typing import Any

from src.workflows import contracts as contract_registry
from src.workflows import definition_view as view
from src.workflows import rights, shared_agents
from src.workflows.errors import NotEligible, WorkflowError

logger = logging.getLogger(__name__)

MAX_RESOURCES = 50


class ConsentNotRequested(WorkflowError):
    code = "consent_not_requested"


class ConsentInvalid(WorkflowError):
    code = "consent_invalid"


class ConsentConnectionUnavailable(WorkflowError):
    code = "connection_unavailable"


@dataclass(frozen=True)
class ConsentRequirement:
    person_label: str
    person_user_id: str | None
    connection: str
    operations: tuple[str, ...]
    outputs: dict[str, tuple[str, ...]] | None
    expires_at: datetime | None
    connection_ref: str = ""


def _expiry(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _consent_ref(definition: dict[str, Any], connection: str) -> str:
    key = rights.norm_connection(connection)
    entry = (definition.get("bindings") or {}).get(key)
    if isinstance(entry, dict) and isinstance(entry.get("connection"), str) and entry["connection"]:
        return entry["connection"]
    return str(connection).strip()


def required_consents(definition: dict[str, Any]) -> list[ConsentRequirement]:
    out: list[ConsentRequirement] = []
    for entry in definition.get("consents") or []:
        person = entry["person"]
        label = view.resolve_value(definition, person) if person.startswith("$") else person
        label = label if isinstance(label, str) else str(person)
        user = rights.user_by_email(label) if "@" in label else None
        outputs = _resolve_outputs(definition, entry.get("outputs"))
        out.append(
            ConsentRequirement(
                person_label=label,
                person_user_id=user["id"] if user else None,
                connection=rights.norm_connection(entry["connection"]),
                operations=tuple(entry["operations"]),
                outputs=outputs,
                expires_at=_expiry(entry.get("expires")),
                connection_ref=_consent_ref(definition, entry["connection"]),
            )
        )
    return out


def _resolve_outputs(definition: dict[str, Any], raw: Any) -> dict[str, tuple[str, ...]] | None:
    if not isinstance(raw, dict):
        return None
    out: dict[str, tuple[str, ...]] = {}
    for field_name, values in raw.items():
        items = values if isinstance(values, list) else [values]
        out[str(field_name)] = tuple(
            sorted({str(view.resolve_value(definition, item)) for item in items if item is not None})
        )
    return out


def operation_matches(patterns: Any, operation: str) -> bool:
    return any(fnmatchcase(operation, str(p)) for p in patterns or [])


def row_covers(row: dict[str, Any], req: ConsentRequirement) -> bool:
    scope = row.get("scope") or {}
    granted = scope.get("operations") or []
    if not all(operation_matches(granted, op) for op in req.operations):
        return False
    held = scope.get("outputs")
    if isinstance(held, dict):
        for field_name, wanted in (req.outputs or {}).items():
            allowed = held.get(field_name)
            if allowed is not None and not set(wanted) <= set(allowed):
                return False
    return True


def scope_allows(
    scope: dict[str, Any],
    operation: str,
    resources: tuple[str, ...],
    outputs: dict[str, tuple[str, ...]] | None,
) -> str | None:
    if not operation_matches(scope.get("operations"), operation):
        return f"the consent does not cover {operation}"
    if scope.get("resources") is not None:
        for resource in resources:
            if not any(fnmatchcase(resource, str(p)) for p in scope["resources"]):
                return f"the consent does not cover {resource}"
    restricted = scope.get("outputs")
    if isinstance(restricted, dict) and restricted:
        if outputs is None:
            return "the consent limits what may be sent and the values were not stated"
        for field_name, allowed in restricted.items():
            extra = sorted(set(outputs.get(field_name, ())) - set(allowed))
            if extra:
                return f"the consent does not allow sending {', '.join(extra)} as {field_name}"
    return None


def _candidate_definitions(artifact_id: str) -> list[dict[str, Any]]:
    from src.repositories import workflow_activations_repo, workflows_repo

    repo = workflows_repo()
    found: list[dict[str, Any]] = []
    latest = repo.latest_version(artifact_id)
    if latest is not None:
        found.append(latest["definition"])
    active = workflow_activations_repo().get_active(artifact_id)
    if active is not None:
        version = repo.get_version(artifact_id, active["version_number"])
        if version is not None:
            found.append(version["definition"])
    return found


def grant_consent(
    *,
    person_user_id: str,
    artifact_id: str,
    connection: str,
    operations: list[str],
    resources: list[str] | None,
    outputs: dict[str, list[str]] | None,
    expires_at: datetime | None,
    succession_allowed: bool,
    now: datetime | None = None,
    disclosure_digest: str | None = None,
    contract_fingerprint: str | None = None,
    definition_version: int | None = None,
) -> dict[str, Any]:
    from src.repositories import workflow_authority_repo, workflows_repo
    from src.workflows import sender_identity

    if rights.norm_connection(connection) == sender_identity.SENDER_CONNECTION:
        from app.switches import switch_value

        if not switch_value(contract_registry.EMAIL_SWITCH):
            raise ConsentNotRequested("sending email from a workflow is not turned on")
        return sender_identity.grant(
            person_user_id=person_user_id,
            artifact_id=artifact_id,
            operations=operations,
            recipients=resources,
            acknowledged_disclosure_digest=disclosure_digest,
            contract_fingerprint=contract_fingerprint,
            definition_version=definition_version,
            expires_at=expires_at,
            succession_allowed=succession_allowed,
            now=now,
        )
    clock = now or datetime.now(UTC)
    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise WorkflowError("no such workflow")
    if workflow["owner_user_id"] is None:
        raise WorkflowError("the workflow has no owner; an administrator has to assign one first")
    if not operations:
        raise ConsentInvalid("name at least one operation")
    if resources is not None and len(resources) > MAX_RESOURCES:
        raise ConsentInvalid(f"at most {MAX_RESOURCES} resources")
    if shared_agents.is_agent_connection(connection):
        return _grant_lent_agent(
            person_user_id=person_user_id,
            workflow=workflow,
            artifact_id=artifact_id,
            slug=shared_agents.slug_of(connection),
            operations=operations,
            expires_at=expires_at,
            succession_allowed=succession_allowed,
            clock=clock,
        )
    connection = rights.norm_connection(connection)
    match: ConsentRequirement | None = None
    for definition in _candidate_definitions(artifact_id):
        for req in required_consents(definition):
            if req.person_user_id == person_user_id and req.connection == connection:
                match = req
                break
        if match is not None:
            break
    if match is None:
        raise ConsentNotRequested("this workflow does not ask you to lend that connection")
    for op in operations:
        if not operation_matches(match.operations, op):
            raise ConsentInvalid(f"the workflow does not ask for {op}")
    effective_outputs: dict[str, list[str]] | None = (
        {k: list(v) for k, v in match.outputs.items()} if match.outputs is not None else None
    )
    if outputs is not None:
        effective_outputs = dict(effective_outputs or {})
        for field_name, values in outputs.items():
            held = effective_outputs.get(field_name)
            if held is not None and not set(values) <= set(held):
                raise ConsentInvalid(f"the workflow does not send {field_name} to more than {', '.join(held)}")
            effective_outputs[field_name] = list(values)
    expiry = expires_at
    if match.expires_at is not None and (expiry is None or expiry > match.expires_at):
        expiry = match.expires_at
    if expiry is not None and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if expiry is not None and expiry <= clock:
        raise ConsentInvalid("the consent would already be expired")
    access = rights.connection_rights(person_user_id, match.connection_ref or connection)
    if not access.ok:
        raise ConsentConnectionUnavailable(access.message)
    scope: dict[str, Any] = {"operations": list(operations)}
    if resources is not None:
        scope["resources"] = list(resources)
    if effective_outputs is not None:
        scope["outputs"] = effective_outputs
    row = workflow_authority_repo().grant_consent(
        artifact_id=artifact_id,
        person_user_id=person_user_id,
        connection_ref=connection,
        scope=scope,
        expires_at=expiry,
        succession_allowed=succession_allowed,
        expected_owner=workflow["owner_user_id"],
    )
    _notify_owner(
        workflow["owner_user_id"],
        person_user_id,
        artifact_id,
        "consent_granted",
        f"granted {row['id']}",
    )
    row["reactivation_required"] = _has_active(artifact_id)
    return row


def _grant_lent_agent(
    *,
    person_user_id: str,
    workflow: dict[str, Any],
    artifact_id: str,
    slug: str,
    operations: list[str],
    expires_at: datetime | None,
    succession_allowed: bool,
    clock: datetime,
) -> dict[str, Any]:
    from src.repositories import workflow_authority_repo

    if not shared_agents.enabled():
        raise ConsentNotRequested("lending an agent to a workflow is switched off")
    asked: tuple[str, ...] = ()
    for definition in _candidate_definitions(artifact_id):
        found = [
            req
            for req in shared_agents.lent_requirements(definition, workflow["owner_user_id"])
            if req.person_user_id == person_user_id and req.slug == slug
        ]
        if found:
            asked = tuple(sorted({op for req in found for op in req.operations}))
            break
    if not asked:
        raise ConsentNotRequested("this workflow does not ask you to lend that agent")
    for op in operations:
        if not shared_agents.covers(asked, op):
            raise ConsentInvalid(f"the workflow does not ask to use the agent for {op}")
    result, agent = rights.agent_rights(person_user_id, slug)
    if not result.ok or agent is None:
        raise ConsentConnectionUnavailable(result.message)
    try:
        shared_agents.build_spec(agent, person_user_id)
    except shared_agents.SpecRefused as exc:
        raise ConsentConnectionUnavailable(str(exc)) from exc
    expiry = expires_at
    if expiry is not None and expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if expiry is not None and expiry <= clock:
        raise ConsentInvalid("the consent would already be expired")
    scope = {
        "kind": shared_agents.CONSENT_KIND,
        "operations": list(operations),
        "agent_id": agent["id"],
        "discloses_instructions": True,
        "disclosure": shared_agents.DISCLOSURE,
    }
    row = workflow_authority_repo().grant_consent(
        artifact_id=artifact_id,
        person_user_id=person_user_id,
        connection_ref=shared_agents.agent_connection(slug),
        scope=scope,
        expires_at=expiry,
        succession_allowed=succession_allowed,
        expected_owner=workflow["owner_user_id"],
    )
    _notify_owner(workflow["owner_user_id"], person_user_id, artifact_id, "consent_granted", f"granted {row['id']}")
    row["reactivation_required"] = _has_active(artifact_id)
    return row


def _has_active(artifact_id: str) -> bool:
    from src.repositories import workflow_activations_repo

    return workflow_activations_repo().get_active(artifact_id) is not None


def revoke_consent(*, user_id: str, artifact_id: str, consent_id: str) -> dict[str, Any] | None:
    from src.repositories import workflow_authority_repo, workflows_repo

    repo = workflow_authority_repo()
    consent = repo.get_consent(consent_id)
    if consent is None or consent["artifact_id"] != artifact_id:
        return None
    workflow = workflows_repo().get(consent["artifact_id"])
    owner = workflow["owner_user_id"] if workflow else None
    if user_id not in (consent["person_user_id"], owner):
        raise NotEligible("only the person who gave a consent or the workflow's owner can revoke it")
    revoked = repo.revoke_consent(
        consent_id, user_id, pause_if_active_reason="consent_revoked", artifact_id=artifact_id
    )
    if revoked is None:
        return None
    if owner and user_id != owner:
        _notify_owner(owner, user_id, consent["artifact_id"], "consent_revoked", f"revoked {consent_id}")
    elif owner and consent["person_user_id"] != owner:
        _notify_person(consent["person_user_id"], consent["artifact_id"], f"the owner revoked {consent_id}")
    return revoked


def list_consents(artifact_id: str, now: datetime | None = None) -> list[dict[str, Any]]:
    from src.repositories import workflow_authority_repo

    return workflow_authority_repo().list_consents(artifact_id, now or datetime.now(UTC))


def _notify_owner(owner: str | None, actor: str, artifact_id: str, kind: str, detail: str) -> None:
    if not owner or owner == actor:
        return
    _publish(
        owner,
        artifact_id,
        "A consent on your workflow changed",
        f"{detail}; the workflow has to be activated again before it runs",
        f"workflow-consent:{artifact_id}:{detail}",
    )


def _notify_person(person: str, artifact_id: str, detail: str) -> None:
    _publish(
        person,
        artifact_id,
        "A consent you gave was revoked",
        detail,
        f"workflow-consent-revoked:{artifact_id}:{detail}",
    )


def _publish(user: str, artifact_id: str, title: str, body: str, event_key: str) -> None:
    from src.workflows.notify import deliver

    deliver(
        user,
        {
            "kind": "workflow_consent",
            "title": title,
            "body": body,
            "event_key": event_key,
            "url": f"/artifacts/{artifact_id}",
            "target_type": "artifact",
            "target_id": artifact_id,
        },
    )
