from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from fnmatch import fnmatchcase
from collections.abc import Callable
from typing import Any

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


def _covering(patterns: tuple[str, ...]) -> Callable[[str], bool]:
    return lambda operation: operation_matches(patterns, operation)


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
        connection,
    )
    settle_asks(artifact_id, person_user_id)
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
    _notify_owner(
        workflow["owner_user_id"],
        person_user_id,
        artifact_id,
        "consent_granted",
        f"granted {row['id']}",
        shared_agents.agent_connection(slug),
    )
    settle_asks(artifact_id, person_user_id)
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
        _notify_owner(
            owner,
            user_id,
            consent["artifact_id"],
            "consent_revoked",
            f"revoked {consent_id}",
            consent["connection_ref"],
        )
    elif owner and consent["person_user_id"] != owner:
        _notify_person(consent["person_user_id"], consent["artifact_id"], consent_id, consent["connection_ref"])
    return revoked


def list_consents(artifact_id: str, now: datetime | None = None) -> list[dict[str, Any]]:
    from src.repositories import workflow_authority_repo

    return workflow_authority_repo().list_consents(artifact_id, now or datetime.now(UTC))


def _lent_thing(connection_ref: str) -> str:
    if shared_agents.is_agent_connection(connection_ref):
        return f"agent {shared_agents.slug_of(connection_ref)}"
    return f"connection {connection_ref}"


def _what_changed(connection_ref: str, granted: bool) -> str:
    from src.workflows import sender_identity

    if rights.norm_connection(connection_ref) == sender_identity.SENDER_CONNECTION:
        return (
            "agreed to let it send email in their name"
            if granted
            else "withdrew their agreement to send email in their name"
        )
    return f"{'lent' if granted else 'withdrew'} their {_lent_thing(connection_ref)}"


def _notify_owner(
    owner: str | None, actor: str, artifact_id: str, kind: str, detail: str, connection_ref: str = ""
) -> None:
    from src.workflows.notify import workflow_title
    from src.workflows.readiness import person_name

    if not owner or owner == actor:
        return
    title = workflow_title(artifact_id)
    after = (
        "The workflow is paused; it runs again once it is resumed and activated again."
        if kind == "consent_revoked"
        else "Activate the workflow again so its runs use it."
    )
    _publish(
        owner,
        artifact_id,
        f"A consent on {title} changed" if title else "A consent on your workflow changed",
        f"{person_name(actor)} {_what_changed(connection_ref, kind != 'consent_revoked')}. {after}",
        f"workflow-consent:{artifact_id}:{detail}",
    )


def _notify_person(person: str, artifact_id: str, consent_id: str, connection_ref: str) -> None:
    from src.workflows.notify import workflow_title

    title = workflow_title(artifact_id)
    _publish(
        person,
        artifact_id,
        f"Your consent to {title} was withdrawn" if title else "A consent you gave was withdrawn",
        f"The workflow's owner withdrew the consent for your {_lent_thing(connection_ref)}.",
        f"workflow-consent-revoked:{artifact_id}:the owner revoked {consent_id}",
        url=lender_page(artifact_id),
    )


def _publish(user: str, artifact_id: str, title: str, body: str, event_key: str, url: str | None = None) -> None:
    from src.workflows.notify import deliver, workflow_url

    deliver(
        user,
        {
            "kind": "workflow_consent",
            "title": title,
            "body": body,
            "event_key": event_key,
            "url": url or workflow_url(artifact_id),
            "target_type": "artifact",
            "target_id": artifact_id,
        },
    )


ASK_KIND = "workflow_consent_request"
LENDER_CODES = frozenset({"agent_loan_missing", "consent_missing", "consent_resources", "consent_outputs"})
CONNECTION_DISCLOSURE = (
    "While you lend it, runs of this workflow use your own connection, with your access, for the operations listed."
)


def lender_page(artifact_id: str) -> str:
    from urllib.parse import quote

    return f"/workflow-consents/{quote(str(artifact_id), safe='')}"


@dataclass(frozen=True)
class Ask:
    kind: str
    person_user_id: str
    connection: str
    name: str
    operations: tuple[str, ...]
    steps: tuple[tuple[str, str], ...]
    expires_at: datetime | None
    disclosure: str


def _agent_steps(operations: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    from src.workflows.readiness_fix import step_label

    seen: dict[str, str] = {}
    for op in operations:
        prefix, _, step = op.partition(":")
        if not step:
            continue
        action = "approves" if f"{prefix}:" == shared_agents.APPROVE_PREFIX else "runs"
        seen.setdefault(step, f"{step_label(step)} ({action})")
    return tuple(seen.items())


def _asks_in(definition: dict[str, Any], owner: str | None) -> list[tuple[str, Ask]]:
    from src.workflows import sender_identity
    from src.workflows.readiness_fix import steps_for_provider

    found: list[tuple[str, Ask]] = []
    for agent in shared_agents.lent_requirements(definition, owner):
        if agent.person_user_id is None:
            continue
        ask = Ask(
            "agent",
            agent.person_user_id,
            shared_agents.agent_connection(agent.slug),
            agent.slug,
            agent.operations,
            _agent_steps(agent.operations),
            None,
            shared_agents.DISCLOSURE,
        )
        found.append((f"bindings.{agent.binding}", ask))
    for index, req in enumerate(required_consents(definition)):
        if req.person_user_id is None or req.connection == sender_identity.SENDER_CONNECTION:
            continue
        ask = Ask(
            "connection",
            req.person_user_id,
            req.connection,
            req.connection,
            req.operations,
            steps_for_provider(
                definition,
                req.connection,
                _covering(req.operations),
            ),
            req.expires_at,
            CONNECTION_DISCLOSURE,
        )
        found.append((f"consents[{index}]", ask))
    return found


def asks_for(artifact_id: str, person_user_id: str) -> list[Ask]:
    from src.repositories import workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        return []
    out: dict[str, Ask] = {}
    for definition in _candidate_definitions(artifact_id):
        for _path, ask in _asks_in(definition, workflow["owner_user_id"]):
            if ask.person_user_id == person_user_id:
                out.setdefault(rights.norm_connection(ask.connection), ask)
    return list(out.values())


def _same(a: str, b: str) -> bool:
    return rights.norm_connection(a) == rights.norm_connection(b)


def consent_request(artifact_id: str, person_user_id: str, now: datetime | None = None) -> dict[str, Any] | None:
    from src.repositories import artifacts_repo, users_repo, workflows_repo

    workflow = workflows_repo().get(artifact_id)
    artifact = artifacts_repo().get(artifact_id)
    if workflow is None or artifact is None or artifact.get("status") == "trashed":
        return None
    live = [
        row for row in list_consents(artifact_id, now) if row["person_user_id"] == person_user_id and row.get("live")
    ]
    asks = asks_for(artifact_id, person_user_id)
    if not asks and not live:
        return None
    owner = users_repo().get_by_id(workflow["owner_user_id"]) if workflow["owner_user_id"] else None
    shown = [
        {
            "kind": ask.kind,
            "connection": ask.connection,
            "name": ask.name,
            "operations": list(ask.operations),
            "steps": [{"id": step, "label": label} for step, label in ask.steps],
            "expires_at": ask.expires_at,
            "disclosure": ask.disclosure,
            "consent": next(
                (row for row in live if _same(row["connection_ref"], ask.connection)),
                None,
            ),
        }
        for ask in asks
    ]
    return {
        "artifact_id": artifact_id,
        "workflow_title": artifact.get("title"),
        "owner_user_id": workflow["owner_user_id"],
        "owner_name": (owner or {}).get("name"),
        "owner_email": (owner or {}).get("email"),
        "asks": shown,
        "other_consents": [row for row in live if not any(_same(row["connection_ref"], a.connection) for a in asks)],
    }


def _ask_key(
    artifact_id: str,
    epoch: Any,
    person: str,
    connection: str,
    operations: tuple[str, ...],
) -> str:
    import hashlib

    raw = "|".join([str(epoch), person, rights.norm_connection(connection), *sorted(operations)])
    return f"workflow-consent-ask:{artifact_id}:{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]}"


def ask_lenders(report: Any) -> int:
    from src.repositories import workflows_repo

    red = [c for c in report.checks if c.status == "red" and c.code in LENDER_CODES]
    owner = report.owner_user_id
    if not red or report.version_number is None or owner is None:
        return 0
    try:
        version = workflows_repo().get_version(report.artifact_id, int(report.version_number))
        if version is None:
            return 0
        by_path = dict(_asks_in(version["definition"], owner))
        sent = 0
        for path in sorted({check.path for check in red}):
            ask = by_path.get(path)
            if ask is not None and ask.person_user_id != owner:
                sent += int(_ask_person(report.artifact_id, report.authority_epoch, owner, ask))
        return sent
    except Exception:
        logger.warning(
            "the lenders of workflow %s could not be asked",
            report.artifact_id,
            exc_info=True,
        )
        return 0


def _ask_person(artifact_id: str, epoch: Any, owner: str, ask: Ask) -> bool:
    from src.workflows.notify import deliver, workflow_title
    from src.workflows.readiness import person_name

    title = workflow_title(artifact_id)
    what = f"your agent {ask.name}" if ask.kind == "agent" else f"your {ask.name} connection"
    where = f"the workflow {title}" if title else "a workflow"
    return deliver(
        ask.person_user_id,
        {
            "kind": ASK_KIND,
            "title": f"{person_name(owner)} asks you to lend {what}",
            "body": f"For {where}. Open it to see what the workflow would do with it, then lend it or leave it.",
            "event_key": _ask_key(artifact_id, epoch, ask.person_user_id, ask.connection, ask.operations),
            "url": lender_page(artifact_id),
            "target_type": ASK_KIND,
            "target_id": artifact_id,
        },
    )


def settle_asks(artifact_id: str, person_user_id: str) -> None:
    try:
        request = consent_request(artifact_id, person_user_id)
        if request is not None and any(ask["consent"] is None for ask in request["asks"]):
            return
        from src.repositories import notifications_inbox_repo

        notifications_inbox_repo().resolve_target(
            ASK_KIND,
            ASK_KIND,
            artifact_id,
            resolution="lent",
            user_id=person_user_id,
            by_user_id=person_user_id,
        )
    except Exception:
        logger.warning(
            "the consent requests of workflow %s were not marked done",
            artifact_id,
            exc_info=True,
        )
