from __future__ import annotations

import json
import logging
from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from src.workflows.errors import ActivationConflict, NotEligible, WorkflowError
from src.workflows.readiness import Prober, ReadinessReport, readiness

logger = logging.getLogger(__name__)


class NotReady(WorkflowError):
    code = "not_ready"

    def __init__(self, report: ReadinessReport):
        super().__init__("the workflow is not ready to be activated")
        self.report = report


class FeatureOff(WorkflowError):
    code = "feature_disabled"


class ActiveChanged(WorkflowError):
    code = "active_changed"


class InvalidNote(WorkflowError):
    code = "invalid_note"


class VersionNotFound(WorkflowError):
    code = "version_not_found"


NO_PRECONDITION: Any = object()
NOTE_MAX_CHARS = 500


def normalize_note(note: str | None) -> str | None:
    if note is None:
        return None
    text = note.strip()
    if not text:
        return None
    if len(text) > NOTE_MAX_CHARS:
        raise InvalidNote(f"the note is longer than {NOTE_MAX_CHARS} characters")
    if any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 or 0x80 <= ord(c) < 0xA0 for c in text):
        raise InvalidNote("the note contains control characters")
    return text


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _operator(user_id: str, artifact_id: str, operation: str, principal: Any) -> Any:
    from src.workflows.operators import resolve_operator

    operator = resolve_operator(user_id, artifact_id, operation, principal=principal)
    if not operator.has_owner_authority:
        raise NotEligible("only the workflow's owner can do this")
    return operator


def check_readiness(
    *,
    artifact_id: str,
    version_number: int | None = None,
    acknowledged: Collection[str] = (),
    probe: bool = True,
    prober: Prober | None = None,
) -> ReadinessReport:
    report = readiness(artifact_id, version_number, acknowledged=acknowledged, probe=probe, prober=prober)
    _show_recorded_acknowledgements(report)
    return report


def reusable_acknowledgements(report: ReadinessReport) -> list[str]:
    active = report.active_snapshot
    if active is None:
        return []
    recorded = {
        item["pair_id"]: item
        for item in active.get("acknowledgements") or []
        if isinstance(item, dict) and item.get("pair_id")
    }
    pairs = {pair["pair_id"]: pair for pair in report.disclosure.get("acknowledgements_required") or []}

    def unchanged(pair_id: str) -> bool:
        before = recorded.get(pair_id)
        now = pairs.get(pair_id)
        return (
            before is not None
            and now is not None
            and all(before.get(key) == now.get(key) for key in ("source", "destination", "text"))
        )

    return [
        group["acknowledgement_id"]
        for group in report.disclosure.get("acknowledgements") or []
        if group.get("pair_ids") and all(unchanged(pair_id) for pair_id in group["pair_ids"])
    ]


def _show_recorded_acknowledgements(report: ReadinessReport) -> None:
    active = report.active_snapshot
    if (
        active is None
        or report.digest is None
        or report.current_activation_id != active["id"]
        or report.version_number != int(active["version_number"])
        or report.digest != active["definition_digest"]
    ):
        return
    recorded = {
        item["pair_id"]: item
        for item in active.get("acknowledgements") or []
        if isinstance(item, dict) and item.get("pair_id")
    }
    if not recorded:
        return
    from src.workflows.readiness import Check

    groups = {
        item["acknowledgement_id"]: item
        for item in report.disclosure.get("acknowledgements") or []
        if isinstance(item, dict) and item.get("acknowledgement_id")
    }
    checks: list[Check] = []
    for check in report.checks:
        group = groups.get(check.subject or "") if check.code == "disclosure_unacknowledged" else None
        pairs = list(group["pair_ids"]) if group else []
        entry = (
            max((recorded[pair] for pair in pairs), key=lambda e: str(e.get("at") or ""))
            if pairs and all(pair in recorded for pair in pairs)
            else None
        )
        if entry is None:
            checks.append(check)
            continue
        checks.append(
            Check(
                "disclosure_acknowledged",
                "ok",
                check.kind,
                _acknowledged_message(entry, int(active["version_number"])),
                check.path,
                check.subject,
            )
        )
    report.checks = checks
    report.to_confirm_count = sum(1 for c in checks if c.code == "disclosure_unacknowledged")


def _acknowledged_message(entry: dict[str, Any], version_number: int) -> str:
    from src.workflows.readiness import person_name

    who = person_name(str(entry.get("acknowledged_by") or "")) if entry.get("acknowledged_by") else "the owner"
    stamp = str(entry.get("at") or "")[:10]
    when = f" on {stamp}" if stamp else ""
    return f"acknowledged by {who} when version {version_number} was activated{when}"


def activate(
    *,
    user_id: str,
    artifact_id: str,
    version_number: int | None = None,
    acknowledged: Collection[str] = (),
    prober: Prober | None = None,
    now: datetime | None = None,
    note: str | None = None,
    expected_active_activation_id: Any = NO_PRECONDITION,
    principal: Any = None,
    job_grant: tuple[str, str] | None = None,
) -> dict[str, Any]:
    from app.instance_config import get_agent_workflows_works
    from src.repositories import workflow_activations_repo, workflows_repo
    from src.workflows import job_grants

    operator = _operator(user_id, artifact_id, "activate", principal)
    clean_note = normalize_note(note)
    proposed = (
        job_grants.prepare_grant(actor=principal, artifact_id=artifact_id, app_slug=job_grant[0], job_name=job_grant[1])
        if job_grant is not None
        else None
    )
    if version_number is None:
        latest = workflows_repo().latest_version(artifact_id)
        if latest is None:
            raise WorkflowError("the workflow has no version")
        version_number = int(latest["version_number"])
    report = readiness(
        artifact_id, version_number, acknowledged=set(acknowledged), probe=True, prober=prober, job_grant=proposed
    )
    if (
        expected_active_activation_id is not NO_PRECONDITION
        and expected_active_activation_id != report.current_activation_id
    ):
        raise ActiveChanged("the active version changed since you reviewed it; review the changes again")
    if not report.ready or report.digest is None or report.authority_epoch is None:
        from src.workflows.consents import ask_lenders

        ask_lenders(report)
        raise NotReady(report)
    if not get_agent_workflows_works():
        raise FeatureOff("workflows were turned off while the check ran")
    borrowed_pins = report.pins.get("borrowed_agents") or {}
    prepared = _prepare_borrowed(borrowed_pins)
    revisions: list[Any] = []
    stamp = (now or datetime.now(UTC)).isoformat()
    acknowledgements = [
        {
            "pair_id": pair["pair_id"],
            "acknowledgement_id": pair.get("acknowledgement_id"),
            "source": pair["source"],
            "destination": pair["destination"],
            "text": pair["text"],
            "acknowledged_by": user_id,
            "at": stamp,
        }
        for pair in report.disclosure["acknowledgements_required"]
    ]
    try:
        activation = workflow_activations_repo().activate(
            artifact_id=artifact_id,
            version_number=int(report.version_number or version_number),
            expected_digest=report.digest,
            activated_by=user_id,
            expected_epoch=report.authority_epoch,
            expect_current=report.current_activation_id,
            pins=_json_safe(report.pins),
            execution_snapshot=_json_safe(report.execution_snapshot),
            acknowledgements=_json_safe(acknowledgements),
            note=clean_note,
            before_insert=lambda conn: _before_insert(conn, prepared, user_id, revisions, proposed),
            instance_admin=operator.role == "instance_admin",
        )
    except ActivationConflict as exc:
        if expected_active_activation_id is NO_PRECONDITION:
            raise
        active = workflow_activations_repo().get_active(artifact_id)
        if (active["id"] if active else None) != expected_active_activation_id:
            raise ActiveChanged("the active version changed since you reviewed it; review the changes again") from exc
        raise
    from src.agent_instruction_history import audit_revision

    for revision in revisions:
        audit_revision(revision)
    _tell_lenders(borrowed_pins, activation["id"], artifact_id)
    logger.info(
        "workflow activated artifact=%s version=%s activation=%s epoch=%s",
        artifact_id,
        activation["version_number"],
        activation["id"],
        activation["authority_epoch"],
    )
    return activation


def _before_insert(
    conn: Any,
    prepared: list[tuple[Any, dict[str, Any]]],
    user_id: str,
    revisions: list[Any],
    proposed: dict[str, Any] | None,
) -> None:
    from src.workflows import job_grants

    if proposed is not None:
        job_grants.write_grant_in(conn, proposed, user_id)
    _materialize_borrowed(prepared, user_id, conn, revisions)


def _prepare_borrowed(pins: dict[str, Any]) -> list[tuple[Any, dict[str, Any]]]:
    from src.repositories import agents_repo
    from src.workflows import shared_agents

    prepared = []
    for pin in pins.values():
        source = agents_repo().get_by_id(pin["source_agent_id"])
        if source is None:
            raise WorkflowError("a lent agent no longer exists; check readiness again")
        try:
            spec = shared_agents.build_spec(source, pin["lender_user_id"])
        except shared_agents.SpecRefused as exc:
            raise WorkflowError(str(exc)) from exc
        if spec.digest != pin["spec_digest"]:
            raise WorkflowError("a lent agent changed while the workflow was being activated; try again")
        prepared.append((spec, pin))
    return prepared


def _materialize_borrowed(
    prepared: list[tuple[Any, dict[str, Any]]], borrower_user_id: str, conn: Any, revisions: list[Any]
) -> None:
    from src.workflows import shared_agents

    for spec, pin in prepared:
        try:
            revisions.append(shared_agents.materialize(spec, borrower_user_id, pin["agent_id"], conn))
        except shared_agents.SpecRefused as exc:
            raise WorkflowError(str(exc)) from exc


def _tell_lenders(pins: dict[str, Any], activation_id: str, artifact_id: str) -> None:
    from src.workflows.consents import lender_page
    from src.workflows.notify import deliver, workflow_title
    from src.workflows.readiness import person_name

    from src.repositories import agents_repo

    title = workflow_title(artifact_id)
    where = f"the workflow {title}" if title else "a workflow"
    for binding, pin in pins.items():
        owner = person_name(str(pin["borrower_user_id"]))
        agent = agents_repo().get_by_id(str(pin["source_agent_id"])) or {}
        name = agent.get("name") or agent.get("slug")
        what = f"your agent {name}" if name else "your agent"
        deliver(
            pin["lender_user_id"],
            {
                "kind": "workflow_agent_borrowed",
                "title": f"Your agent was copied into {title}" if title else "Your agent was copied into a workflow",
                "body": (
                    f"{owner} activated {where}, which you lent {what} to. Its runs use a copy of the agent's "
                    "instructions; you can withdraw the loan at any time."
                ),
                "event_key": f"workflow-agent-borrowed:{activation_id}:{binding}",
                "url": lender_page(artifact_id),
                "target_type": "artifact",
                "target_id": artifact_id,
            },
        )


def ask_lenders(
    *, user_id: str, artifact_id: str, version_number: int | None = None, principal: Any = None
) -> dict[str, Any]:
    from src.workflows.consents import ask_lenders as send_asks

    _operator(user_id, artifact_id, "ask_lenders", principal)
    report = readiness(artifact_id, version_number, probe=False)
    if report.digest is None:
        raise VersionNotFound("that version does not exist")
    return {"version_number": report.version_number, "asked": send_asks(report)}


def deactivate(*, user_id: str, artifact_id: str, principal: Any = None) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo

    operator = _operator(user_id, artifact_id, "deactivate", principal)
    repo = workflow_activations_repo()
    active = repo.get_active(artifact_id)
    if active is None:
        return {"deactivated": False, "activation_id": None}
    retired = repo.retire(active["id"], by_owner=user_id, instance_admin=operator.role == "instance_admin")
    return {"deactivated": retired, "activation_id": active["id"]}


def list_activations(artifact_id: str) -> list[dict[str, Any]]:
    from src.repositories import workflow_activations_repo

    return workflow_activations_repo().list_for_artifact(artifact_id)
