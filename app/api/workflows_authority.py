from __future__ import annotations

import logging
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, field_validator

from app.api.workflows import people_info, require_workflows_surface
from app.artifacts.access import effective_level, human_id, require_artifact_level
from app.auth.access import is_admin_session, require_admin_all_surface
from app.auth.dependencies import get_current_user, require_person_credential
from src.audit_helpers import log_safe
from src.workflows import activation as activation_rules
from src.workflows import consents as consent_rules
from src.workflows import errors as E
from src.workflows import handover as handover_rules
from src.workflows import job_grants
from src.workflows import operators
from src.workflows.operators import Operator

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/workflows", tags=["workflows"], dependencies=[Depends(require_workflows_surface)])
_require_manage = require_artifact_level("manage")
safety_router = APIRouter(prefix="/api/workflows", tags=["workflows"])


class WorkflowStepRefOut(BaseModel):
    id: str
    label: str


class WorkflowCheckOut(BaseModel):
    code: str
    status: str
    kind: str
    message: str
    path: str = ""
    subject: str | None = None
    fix_text: str | None = Field(default=None, description="Plain text saying what to do about this check.")
    fix_link: str | None = Field(
        default=None,
        description="An internal Agnes path where it can be done; only given to someone who may open that page.",
    )
    fix_url: str = Field(
        default="",
        description="fix_link as an absolute URL on this instance's public address; empty when the link is hidden "
        "from the caller or the public address is not configured.",
    )
    fix_actor: str | None = Field(
        default=None, description="Who has to act: owner, admin, operator, person:<name> or none."
    )
    fix_in_definition: bool = Field(
        default_factory=bool,
        description="True when the fix is a change to the workflow's definition: the designer in the web app, "
        "`agnes workflow edit-preview` and `update` in a terminal, `workflow_edit_preview` and `workflow_update` "
        "over MCP.",
    )
    steps: list[WorkflowStepRefOut] = Field(default_factory=list, description="The workflow steps this check affects.")


class WorkflowStepChangeOut(BaseModel):
    name: str
    change: Literal["added", "removed", "changed"]


class WorkflowChangesOut(BaseModel):
    against_version: int | None = None
    against_activation_id: str | None = None
    steps: list[WorkflowStepChangeOut]
    other: list[str]


class ImpactWaitOut(BaseModel):
    kind: Literal["question", "approval"]
    who: Literal["person", "owner", "agent"]
    name: str | None = None
    you: bool


class ImpactCallingWorkflowOut(BaseModel):
    id: str
    title: str


class ImpactRunOut(BaseModel):
    id: str
    mode: Literal["live", "test"]
    state: str
    trigger_kind: str
    initiator_user_id: str | None = None
    initiator_name: str | None = None
    created_at: datetime
    unsettled: bool = Field(
        description="An action of the run has an unknown outcome: activation does not end it, it stays open until someone settles the send."
    )
    nested: bool = Field(description="The run belongs to another workflow and waits inside this one as a nested step.")
    calling_workflow: ImpactCallingWorkflowOut | None = Field(
        default=None, description="For a nested run: the workflow that started it, only when the viewer may open it."
    )
    waits_for: list[ImpactWaitOut] = Field(
        description="What the run waits for now; steps of workflows the viewer may not open are left out."
    )


class ActivationImpactOut(BaseModel):
    activation_id: str
    version_number: int
    capped: bool = Field(description="More open runs exist than are listed.")
    runs: list[ImpactRunOut] = Field(
        description="Open root runs pinned to the active activation, live and test, including runs of other workflows that wait inside this one. Activating another version ends each of them except those marked unsettled."
    )


class WorkflowReadinessOut(BaseModel):
    artifact_id: str
    version_number: int | None = None
    digest: str | None = None
    ready: bool
    readiness_state: Literal["needs_attention", "active_ok", "ready_to_activate"] = Field(
        description=(
            "needs_attention: a check blocks activation. active_ok: this is the active version, "
            "its authority is current, and all performed readiness checks pass with every disclosure already "
            "acknowledged at activation. ready_to_activate: nothing blocks activating this version (disclosures "
            "may still need confirming, or the activation needs renewing). Use this, not ready, to summarise."
        )
    )
    authority_epoch: int | None = None
    current_activation_id: str | None = None
    changes: WorkflowChangesOut | None = None
    checks: list[WorkflowCheckOut]
    disclosure: dict[str, Any]
    reusable_acknowledgements: list[str] = Field(
        default_factory=list,
        description=(
            "acknowledgement_id of each destination whose sources, destination and text are exactly those the "
            "active activation recorded, so a client may tick them for the owner. Anything not listed needs a "
            "fresh acknowledgement."
        ),
    )
    duration_ms: int
    probed_connections: int
    blocking_count: int = Field(description="Checks that block activation, not counting disclosures to confirm.")
    to_confirm_count: int = Field(
        description="Disclosures not yet confirmed, explicitly or by the activation being checked; the activation dialog still asks."
    )
    probe_scope: Literal["local", "recent", "live"] = Field(
        description=(
            "live: at least one connection was asked in this check; recent: connections were judged from recent "
            "answers only; local: connections were not checked."
        )
    )
    activation_impact: ActivationImpactOut | None = Field(
        default=None,
        description="Only with impact=true, for an Editor or an active deputy who may open the workflow, and only while a version is active: the open runs activating another version would end.",
    )


class WorkflowAskLendersBody(BaseModel):
    version: int | None = Field(
        default=None,
        ge=1,
        description="The version whose missing consents to ask for; the active one, else the latest.",
    )


class WorkflowAskLendersOut(BaseModel):
    version_number: int | None = None
    asked: int = Field(
        description="How many people the version still waits for were asked to lend; someone already asked in this "
        "authority epoch is not notified twice."
    )


class WorkflowActivationJobGrant(BaseModel):
    app: str = Field(min_length=1, max_length=200, description="The service app's slug.")
    job: str = Field(min_length=1, max_length=200, description="The job's name in the app's jobs.json.")


class WorkflowActivateBody(BaseModel):
    version: int | None = Field(default=None, ge=1, description="The version to activate; the latest when omitted.")
    acknowledged: list[str] = Field(
        default_factory=list,
        max_length=50,
        description=(
            "acknowledgement_id (ack_...) of every destination the owner acknowledges, as listed in the readiness "
            "check's disclosure.acknowledgements; one covers every source listed for that destination. A pair_id "
            "(pair_...) of disclosure.acknowledgements_required still acknowledges that one pair."
        ),
    )
    note: str | None = Field(
        default=None,
        description="Why this version is being activated; at most 500 characters, visible to everyone who can open the workflow.",
    )
    expected_active_activation_id: str | None = Field(
        default=None,
        description=(
            "The activation id the readiness check showed as active (null: nothing was active). "
            "Omit it to skip the check; when it differs from the current one the request is refused with 409 active_changed."
        ),
    )
    job_grant: WorkflowActivationJobGrant | None = Field(
        default=None,
        description=(
            "Service workflows only (admins): grant this job in the same step. Readiness checks the version "
            "against it, and the grant is written in the activation's transaction, so the version that was active "
            "never runs with a grant it does not start."
        ),
    )

    @field_validator("note")
    @classmethod
    def _note(cls, value: str | None) -> str | None:
        try:
            return activation_rules.normalize_note(value)
        except activation_rules.InvalidNote as exc:
            raise ValueError(exc.message) from exc


class WorkflowActivationOut(BaseModel):
    id: str
    artifact_id: str
    version_number: int
    definition_digest: str
    owner_user_id: str
    activated_by: str
    authority_epoch: int
    state: str
    acknowledgements: list[dict[str, Any]]
    activated_at: datetime
    note: str | None = None


class WorkflowPauseOut(BaseModel):
    paused: bool
    changed: bool
    by: str
    paused_reason: str | None = None


class WorkflowConsentBody(BaseModel):
    connection: str = Field(min_length=1, max_length=100)
    operations: list[str] = Field(min_length=1, max_length=20)
    resources: list[str] | None = Field(default=None, max_length=50)
    outputs: dict[str, list[str]] | None = Field(
        default=None, description="Per field, the only values that may be sent in it."
    )
    expires_at: datetime | None = None
    succession_allowed: bool = False
    disclosure_digest: str | None = Field(
        default=None,
        max_length=100,
        description=(
            "Only for connection 'agnes-mail' (sending email in your name): the digest of the data sources "
            "that can reach the email, shown to you as the acknowledgement; the consent is refused when it "
            "is not the current one."
        ),
    )
    contract_fingerprint: str | None = Field(
        default=None,
        max_length=100,
        description="Only for connection 'agnes-mail': the fingerprint of the email action you reviewed.",
    )
    definition_version: int | None = Field(
        default=None,
        ge=1,
        description=(
            "Only for connection 'agnes-mail': the workflow version you reviewed. With resources (the exact "
            "recipients), the digest and the fingerprint it must equal what that version sends, or the "
            "consent is refused."
        ),
    )


class WorkflowConsentOut(BaseModel):
    id: str
    artifact_id: str
    person_user_id: str
    person_name: str | None = None
    person_email: str | None = None
    connection_ref: str
    scope: dict[str, Any]
    succession_allowed: bool
    expires_at: datetime | None = None
    granted_at: datetime
    revoked_at: datetime | None = None
    revoked_by: str | None = None
    live: bool | None = None
    reactivation_required: bool | None = None


class WorkflowConsentListOut(BaseModel):
    data: list[WorkflowConsentOut]


class WorkflowConsentAskOut(BaseModel):
    kind: Literal["agent", "connection"] = Field(description="agent: one of your agents; connection: one of yours.")
    connection: str = Field(description="Send this as connection when you lend it, e.g. agent:reviewer or linear.")
    name: str = Field(description="The agent's slug or the connection's name.")
    operations: list[str] = Field(description="What the workflow asks for; send these as operations to lend it.")
    steps: list[WorkflowStepRefOut] = Field(description="The steps of the workflow that would use it.")
    expires_at: datetime | None = Field(default=None, description="The latest end the workflow allows, if any.")
    disclosure: str = Field(description="What lending it means, to be shown before you lend it.")
    consent: WorkflowConsentOut | None = Field(
        default=None, description="Your consent that lends it now; withdraw it with its id."
    )


class WorkflowConsentRequestOut(BaseModel):
    artifact_id: str
    workflow_title: str | None = None
    owner_user_id: str | None = None
    owner_name: str | None = None
    owner_email: str | None = None
    asks: list[WorkflowConsentAskOut] = Field(description="What this workflow asks you to lend.")
    other_consents: list[WorkflowConsentOut] = Field(
        default_factory=list,
        description="Your live consents on this workflow that its current definition no longer asks for.",
    )


class WorkflowDeputyBody(BaseModel):
    ends_at: datetime = Field(description="When the deputy grant ends. Required; at most 366 days ahead.")


class WorkflowDeputyOut(BaseModel):
    artifact_id: str
    deputy_user_id: str
    deputy_name: str | None = None
    deputy_email: str | None = None
    granted_by: str | None = None
    granted_at: datetime
    ends_at: datetime


class WorkflowDeputyEventOut(BaseModel):
    id: str
    artifact_id: str
    deputy_user_id: str
    action: str
    run_id: str | None = None
    detail: dict[str, Any]
    owner_notified_at: datetime | None = None
    at: datetime


class WorkflowDeputiesOut(BaseModel):
    deputies: list[WorkflowDeputyOut]
    events: list[WorkflowDeputyEventOut]


class WorkflowHandoverBody(BaseModel):
    new_owner_user_id: str = Field(min_length=1, max_length=200)


class WorkflowHandoverOut(BaseModel):
    artifact_id: str
    new_owner_user_id: str
    paused_reason: str
    approvals_voided: int | None = None
    consents_lapsed: int | None = None
    deputies_removed: int | None = None


_STATUS: dict[type[Exception], int] = {
    E.NotEligible: 403,
    E.OwnerFixed: 409,
    E.OwnerNotPerson: 409,
    E.EpochMismatch: 409,
    E.ActivationConflict: 409,
    E.PayloadConflict: 409,
    E.WorkflowPaused: 409,
    E.ConsentExists: 409,
    consent_rules.ConsentNotRequested: 403,
    consent_rules.ConsentInvalid: 422,
    consent_rules.ConsentConnectionUnavailable: 422,
    operators.InvalidDeputy: 422,
    activation_rules.FeatureOff: 404,
    activation_rules.ActiveChanged: 409,
    activation_rules.VersionNotFound: 404,
    job_grants.GrantRefused: 409,
}


def _viewer(user: Any, artifact_id: str) -> dict[str, Any]:
    from app.artifacts.access import at_least
    from app.auth.super_admin import is_super_admin_session, super_admin_mode
    from src.repositories import artifacts_repo

    admin = is_admin_session(user)
    artifact = artifacts_repo().get(artifact_id)
    level = effective_level(user, artifact) if artifact else None
    return {
        "admin": admin,
        "viewer_id": human_id(user),
        "manage": level is not None and at_least(level, "manage"),
        "settings": not super_admin_mode() or is_super_admin_session(user),
    }


TITLE_CAP = 80


def visible_title(user: Any, artifact: dict[str, Any] | None) -> str | None:
    if artifact is None or effective_level(user, artifact) is None:
        return None
    return " ".join(str(artifact.get("title") or "").split())[:TITLE_CAP] or None


def _artifact_destination(repo: Any, artifact_id: str, user: Any) -> tuple[str | None, dict[str, Any] | None]:
    from app.artifacts.access import at_least
    from app.instance_config import artifacts_config
    from app.web.artifact_page_state import artifact_sharing

    artifact = repo.get(artifact_id)
    level = effective_level(user, artifact) if artifact is not None else None
    if artifact is None or level is None:
        return None, None
    title = visible_title(user, artifact)
    try:
        sharing = artifact_sharing(
            artifact,
            repo,
            manage=at_least(level, "manage"),
            public_links=artifacts_config().get("external_access") != "deny",
        )
    except Exception:
        logger.warning("workflow readiness: sharing of artifact %s could not be read", artifact_id, exc_info=True)
        sharing = None
    return title, sharing


def _with_artifact_titles(public: dict[str, Any], user: Any) -> dict[str, Any]:
    from copy import deepcopy

    from src.repositories import artifacts_repo
    from src.workflows.readiness import _describe_pair, describe_acknowledgement, disclosure_message

    disclosure = deepcopy(public.get("disclosure") or {})
    entries = [
        (key, entry)
        for key in ("acknowledgements_required", "blocked", "acknowledgements")
        for entry in disclosure.get(key, [])
        if entry.get("destination", {}).get("kind") == "artifact" and entry.get("destination", {}).get("value")
    ]
    if not entries:
        return public
    repo = artifacts_repo()
    seen: dict[str, tuple[str | None, dict[str, Any] | None]] = {}
    retitled: dict[str, str] = {}
    shared = False
    for key, entry in entries:
        artifact_id = str(entry["destination"]["value"])
        if artifact_id not in seen:
            seen[artifact_id] = _artifact_destination(repo, artifact_id, user)
        title, sharing = seen[artifact_id]
        if key == "acknowledgements" and sharing is not None:
            entry["destination_sharing"] = sharing
            shared = True
        if not title:
            continue
        if key == "acknowledgements":
            entry["destination_title"] = title
            entry["text"] = describe_acknowledgement(entry, title)
            retitled[entry["acknowledgement_id"]] = entry["text"]
        else:
            entry["text"] = _describe_pair(entry, title)
            retitled[entry["pair_id"]] = entry["text"]
    if not retitled and not shared:
        return public
    checks = [
        {**check, "message": disclosure_message(check["code"], retitled[check["subject"]])}
        if check.get("code") in _DISCLOSURE_CODES and check.get("subject") in retitled
        else check
        for check in public["checks"]
    ]
    return {**public, "disclosure": disclosure, "checks": checks}


_DISCLOSURE_CODES = frozenset({"disclosure_blocked", "disclosure_unacknowledged"})


def _http(exc: E.WorkflowError, *, viewer: dict[str, Any] | None = None, user: Any = None) -> HTTPException:
    if isinstance(exc, activation_rules.NotReady):
        readiness_out = exc.report.public(**(viewer or {}))
        if user is not None:
            readiness_out = _with_artifact_titles(readiness_out, user)
        return HTTPException(
            status_code=422,
            detail={
                "error": "not_ready",
                "message": exc.message,
                "readiness": readiness_out,
            },
        )
    status = next((code for kind, code in _STATUS.items() if isinstance(exc, kind)), None)
    if status is None:
        status = 404 if exc.message == "no such workflow" else 400
    return HTTPException(status_code=status, detail={"error": exc.code, "message": exc.message})


def _operator(user: Any, artifact_id: str, operation: str) -> Operator:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    if isinstance(user, PRINCIPAL_TYPES) and (artifact is None or effective_level(user, artifact) is None):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    try:
        return operators.resolve_operator(human_id(user), artifact_id, operation, principal=user)
    except E.NotEligible as exc:
        if artifact is None or effective_level(user, artifact) is None:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"}) from exc
        raise _http(exc) from exc
    except E.WorkflowError as exc:
        if artifact is None or effective_level(user, artifact) is None:
            raise HTTPException(status_code=404, detail={"error": "artifact_not_found"}) from exc
        raise HTTPException(status_code=404, detail={"error": "not_a_workflow"}) from exc


def _activation_impact(user: Any, artifact_id: str) -> dict | None:
    from app.artifacts.access import at_least
    from src.repositories import artifacts_repo
    from src.workflows.activation_impact import open_runs_pinned_to_active

    def can_open(other_id: str) -> bool:
        other = artifacts_repo().get(other_id)
        return other is not None and at_least(effective_level(user, other), "manage")

    if not can_open(artifact_id):
        return None
    return open_runs_pinned_to_active(artifact_id, can_open=can_open, caller=human_id(user))


def _is_person_credential(request: Request, user: Any) -> bool:
    try:
        require_person_credential(request, user)
    except HTTPException:
        return False
    return True


def _can_read(user: Any, artifact_id: str) -> bool:
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    return artifact is not None and effective_level(user, artifact) is not None


def _reduced_readiness(report: dict) -> dict:
    return {
        "artifact_id": report["artifact_id"],
        "version_number": report["version_number"],
        "digest": None,
        "ready": report["ready"],
        "readiness_state": report["readiness_state"],
        "authority_epoch": report["authority_epoch"],
        "current_activation_id": None,
        "changes": None,
        "checks": [
            {
                "code": c["code"],
                "status": c["status"],
                "kind": c["kind"],
                "message": "",
                "path": "",
                "subject": None,
                "fix_text": None,
                "fix_link": None,
                "fix_url": "",
                "fix_actor": None,
                "fix_in_definition": False,
                "steps": [],
            }
            for c in report["checks"]
        ],
        "disclosure": {"acknowledgements_required": [], "blocked": [], "acknowledgements": []},
        "duration_ms": report["duration_ms"],
        "probed_connections": report["probed_connections"],
        "blocking_count": report["blocking_count"],
        "to_confirm_count": report["to_confirm_count"],
        "probe_scope": report["probe_scope"],
    }


@router.get("/{artifact_id}/readiness", response_model=WorkflowReadinessOut)
def get_readiness(
    request: Request,
    artifact_id: str,
    version: int | None = Query(
        default=None, ge=1, description="The version to check; the active one, else the latest."
    ),
    probe: bool = Query(default=True, description="Also check the connections live."),
    impact: bool = Query(
        default=False, description="Also list the open runs that activating another version would end."
    ),
    acknowledged: list[str] | None = Query(default=None, max_length=50),
    user: Any = Depends(get_current_user),
) -> dict:
    """Check whether a workflow can be activated: local checks plus bounded live checks of its connections.

    A deputy who cannot open the workflow as an Artifact gets only the verdict and the check codes."""
    operator = _operator(user, artifact_id, "view")
    reduced = operator.acting_as_deputy and not _can_read(user, artifact_id)
    checked = activation_rules.check_readiness(
        artifact_id=artifact_id,
        version_number=version,
        acknowledged=acknowledged or (),
        probe=probe and not reduced and _is_person_credential(request, user),
    )
    report = checked.public(**_viewer(user, artifact_id))
    if reduced:
        return _reduced_readiness(report)
    report["reusable_acknowledgements"] = activation_rules.reusable_acknowledgements(checked)
    if impact:
        report["activation_impact"] = _activation_impact(user, artifact_id)
    return _with_artifact_titles(report, user)


@router.post("/{artifact_id}/activation", response_model=WorkflowActivationOut)
def activate(artifact_id: str, body: WorkflowActivateBody, user: Any = Depends(require_person_credential)) -> dict:
    """Activate a version (owner only). The readiness check has to be green; the owner's acknowledgements are recorded."""
    owner = human_id(user)
    try:
        activation = activation_rules.activate(
            user_id=owner,
            artifact_id=artifact_id,
            version_number=body.version,
            acknowledged=body.acknowledged,
            note=body.note,
            expected_active_activation_id=(
                body.expected_active_activation_id
                if "expected_active_activation_id" in body.model_fields_set
                else activation_rules.NO_PRECONDITION
            ),
            principal=user,
            job_grant=(body.job_grant.app, body.job_grant.job) if body.job_grant is not None else None,
        )
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    if body.job_grant is not None:
        grant = job_grants.job_grant(artifact_id) or {}
        log_safe(
            user_id=owner,
            action="workflow.job_grant",
            resource=artifact_id,
            params={
                "app_id": grant.get("app_id"),
                "job": grant.get("job_name"),
                "service_account_id": grant.get("service_account_id"),
                "with_activation": activation["id"],
            },
        )
    log_safe(
        user_id=owner,
        action="workflow.activate",
        resource=artifact_id,
        params={
            "version": activation["version_number"],
            "digest": activation["definition_digest"],
            "authority_epoch": activation["authority_epoch"],
            "acknowledged": len(activation["acknowledgements"]),
            "note_chars": len(activation["note"] or ""),
            "by": _actor_role(activation["owner_user_id"], owner),
        },
    )
    return activation


@router.post(
    "/{artifact_id}/consent-asks", response_model=WorkflowAskLendersOut, dependencies=[Depends(_require_manage)]
)
def ask_lenders(artifact_id: str, body: WorkflowAskLendersBody, user: Any = Depends(require_person_credential)) -> dict:
    """Ask each person whose consent or lent agent the version still misses to lend it (owner only, a person). Each gets one notification per missing consent and authority epoch; reading readiness asks nobody."""
    owner = human_id(user)
    try:
        result = activation_rules.ask_lenders(
            user_id=owner, artifact_id=artifact_id, version_number=body.version, principal=user
        )
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(
        user_id=owner,
        action="workflow.consent.ask",
        resource=artifact_id,
        params={"version": result["version_number"], "asked": result["asked"]},
    )
    return result


@safety_router.delete("/{artifact_id}/activation", status_code=204, response_class=Response)
def deactivate(artifact_id: str, user: Any = Depends(require_person_credential)) -> Response:
    """Retire the active activation (owner only). A saved version is kept as evidence."""
    owner = human_id(user)
    try:
        result = activation_rules.deactivate(user_id=owner, artifact_id=artifact_id, principal=user)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(user_id=owner, action="workflow.deactivate", resource=artifact_id, params=result)
    return Response(status_code=204)


@safety_router.post("/{artifact_id}/pause", response_model=WorkflowPauseOut)
def pause(artifact_id: str, user: Any = Depends(require_person_credential)) -> dict:
    """Pause a workflow (the owner or an active deputy). Nothing is dispatched while it is paused."""
    person = human_id(user)
    try:
        result = operators.pause(user_id=person, artifact_id=artifact_id, principal=user)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(user_id=person, action="workflow.pause", resource=artifact_id, params={"by": result["by"]})
    return result


@router.post("/{artifact_id}/resume", response_model=WorkflowPauseOut)
def resume(artifact_id: str, user: Any = Depends(require_person_credential)) -> dict:
    """Resume a paused workflow (the owner; a deputy only after a pause the owner or a failure limit set)."""
    person = human_id(user)
    try:
        result = operators.resume(user_id=person, artifact_id=artifact_id, principal=user)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(user_id=person, action="workflow.resume", resource=artifact_id, params={"by": result["by"]})
    return result


def _actor_role(owner_user_id: str | None, actor_user_id: str) -> str:
    return "owner" if owner_user_id == actor_user_id else "instance_admin"


def _fail(user: Any, artifact_id: str, exc: E.WorkflowError) -> HTTPException:
    if isinstance(exc, (E.NotEligible, E.OwnerFixed)) or exc.message == "no such workflow":
        from src.repositories import artifacts_repo
        from src.workflows.engine.runs import deputy_of

        artifact = artifacts_repo().get(artifact_id)
        hidden = artifact is None or effective_level(user, artifact) is None
        if hidden and not (artifact is not None and deputy_of(artifact_id, human_id(user))):
            return HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    return _http(exc, viewer=_viewer(user, artifact_id), user=user)


@router.get("/{artifact_id}/consents", response_model=WorkflowConsentListOut)
def list_consents(artifact_id: str, user: Any = Depends(get_current_user)) -> dict:
    """Who lends which connection to the workflow, and what each consent allows (owner and deputies). Anyone else who can open the workflow sees only the consents they gave themselves."""
    try:
        operator = _operator(user, artifact_id, "view")
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        operator = None
    if operator is not None and operator.acting_as_deputy and not _can_read(user, artifact_id):
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    rows = consent_rules.list_consents(artifact_id)
    if operator is None:
        me = human_id(user)
        rows = [row for row in rows if row["person_user_id"] == me]
    people = people_info([row["person_user_id"] for row in rows])
    return {
        "data": [
            {
                **row,
                "person_name": (people.get(row["person_user_id"]) or {}).get("name"),
                "person_email": (people.get(row["person_user_id"]) or {}).get("email"),
            }
            for row in rows
        ]
    }


@router.post("/{artifact_id}/consents", status_code=201, response_model=WorkflowConsentOut)
def grant_consent(artifact_id: str, body: WorkflowConsentBody, user: Any = Depends(require_person_credential)) -> dict:
    """Lend your own connection to a workflow that asks for it. The consent is yours; a narrower scope is allowed, a wider one is not."""
    person = human_id(user)
    try:
        row = consent_rules.grant_consent(
            person_user_id=person,
            artifact_id=artifact_id,
            connection=body.connection,
            operations=body.operations,
            resources=body.resources,
            outputs=body.outputs,
            expires_at=body.expires_at,
            succession_allowed=body.succession_allowed,
            disclosure_digest=body.disclosure_digest,
            contract_fingerprint=body.contract_fingerprint,
            definition_version=body.definition_version,
        )
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(
        user_id=person,
        action="workflow.consent.grant",
        resource=artifact_id,
        params={
            "consent_id": row["id"],
            "connection": body.connection,
            "operations": body.operations,
            "succession_allowed": body.succession_allowed,
        },
    )
    return row


@safety_router.delete("/{artifact_id}/consents/{consent_id}", status_code=204, response_class=Response)
def revoke_consent(artifact_id: str, consent_id: str, user: Any = Depends(require_person_credential)) -> Response:
    """Withdraw a consent (the person who gave it, or the workflow's owner). A running workflow is paused."""
    person = human_id(user)
    try:
        revoked = consent_rules.revoke_consent(user_id=person, artifact_id=artifact_id, consent_id=consent_id)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    if revoked is None:
        raise HTTPException(status_code=404, detail={"error": "consent_not_found"})
    log_safe(
        user_id=person,
        action="workflow.consent.revoke",
        resource=artifact_id,
        params={"consent_id": consent_id},
    )
    return Response(status_code=204)


def _may_read_live_workflow(user: Any, artifact_id: str) -> bool:
    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo, workflows_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or artifact.get("status") == "trashed" or workflows_repo().get(artifact_id) is None:
        return False
    level = effective_level(user, artifact)
    return level is not None and at_least(level, "read")


@router.get("/{artifact_id}/consent-request", response_model=WorkflowConsentRequestOut)
def consent_request(artifact_id: str, user: Any = Depends(get_current_user)) -> dict:
    """What this workflow asks you to lend (your agent or your connection), for which steps, and your consents on it. It needs no access to the workflow itself; anyone it asks nothing of gets 404."""
    from app.artifacts.access import require_person

    shown = consent_rules.consent_request(artifact_id, require_person(user))
    if shown is None:
        if _may_read_live_workflow(user, artifact_id):
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "nothing_asked",
                    "message": "This workflow asks you to lend nothing: it names none of your agents or connections.",
                },
            )
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    rows = [ask["consent"] for ask in shown["asks"] if ask["consent"]] + shown["other_consents"]
    people = people_info([shown["owner_user_id"], *[row["person_user_id"] for row in rows]])

    def named(row: dict) -> dict:
        info = people.get(row["person_user_id"]) or {}
        return {**row, "person_name": info.get("name"), "person_email": info.get("email")}

    return {
        **shown,
        "asks": [{**ask, "consent": named(ask["consent"]) if ask["consent"] else None} for ask in shown["asks"]],
        "other_consents": [named(row) for row in shown["other_consents"]],
    }


@router.get("/{artifact_id}/deputies", response_model=WorkflowDeputiesOut)
def list_deputies(artifact_id: str, user: Any = Depends(get_current_user)) -> dict:
    """The active deputies and everything they did (owner and deputies)."""
    _operator(user, artifact_id, "view")
    found = operators.list_deputies(user_id=human_id(user), artifact_id=artifact_id)
    people = people_info([row["deputy_user_id"] for row in found["deputies"]])
    return {
        **found,
        "deputies": [
            {
                **row,
                "deputy_name": (people.get(row["deputy_user_id"]) or {}).get("name"),
                "deputy_email": (people.get(row["deputy_user_id"]) or {}).get("email"),
            }
            for row in found["deputies"]
        ],
    }


@router.put("/{artifact_id}/deputies/{deputy_user_id}", response_model=WorkflowDeputyOut)
def set_deputy(
    artifact_id: str, deputy_user_id: str, body: WorkflowDeputyBody, user: Any = Depends(require_person_credential)
) -> dict:
    """Name a deputy until an end date (owner only). A deputy can pause, resume, rerun failures, settle an unknown outcome and answer approvals routed to the owner; nothing else."""
    from src.workflows.rights import person_id

    owner = human_id(user)
    deputy_user_id = person_id(deputy_user_id)
    try:
        row = operators.set_deputy(
            owner_user_id=owner, artifact_id=artifact_id, deputy_user_id=deputy_user_id, ends_at=body.ends_at
        )
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(
        user_id=owner,
        action="workflow.deputy.set",
        resource=artifact_id,
        params={"deputy_user_id": deputy_user_id, "ends_at": body.ends_at.isoformat()},
    )
    person = people_info([row["deputy_user_id"]]).get(row["deputy_user_id"]) or {}
    return {**row, "deputy_name": person.get("name"), "deputy_email": person.get("email")}


@router.delete("/{artifact_id}/deputies/{deputy_user_id}", status_code=204, response_class=Response)
def remove_deputy(artifact_id: str, deputy_user_id: str, user: Any = Depends(require_person_credential)) -> Response:
    """End a deputy grant (owner only)."""
    from src.workflows.rights import person_id

    owner = human_id(user)
    deputy_user_id = person_id(deputy_user_id)
    try:
        removed = operators.remove_deputy(owner_user_id=owner, artifact_id=artifact_id, deputy_user_id=deputy_user_id)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(
        user_id=owner,
        action="workflow.deputy.remove",
        resource=artifact_id,
        params={"deputy_user_id": deputy_user_id, "removed": removed},
    )
    return Response(status_code=204)


@router.post("/{artifact_id}/handover", response_model=WorkflowHandoverOut)
def handover(artifact_id: str, body: WorkflowHandoverBody, user: Any = Depends(require_person_credential)) -> dict:
    """Hand the workflow to another person (owner only). It is paused, authority moves on, pending approvals are void and consents that do not allow succession lapse."""
    from src.workflows.rights import person_id

    owner = human_id(user)
    new_owner = person_id(body.new_owner_user_id)
    try:
        result = handover_rules.hand_over(user_id=owner, artifact_id=artifact_id, new_owner_user_id=new_owner)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    handover_rules.audit(
        actor_user_id=owner, artifact_id=artifact_id, new_owner_user_id=new_owner, outcome=result, by="owner"
    )
    return result


class WorkflowJobGrantBody(BaseModel):
    app: str = Field(min_length=1, max_length=200, description="The service app's slug.")
    job: str = Field(min_length=1, max_length=200, description="The job's name in the app's jobs.json.")


class WorkflowJobGrantOut(BaseModel):
    artifact_id: str
    app_id: str
    app_slug: str
    job_name: str
    service_account_id: str
    granted_by: str
    granted_at: datetime


@safety_router.put(
    "/{artifact_id}/job-grant", response_model=WorkflowJobGrantOut, dependencies=[Depends(require_admin_all_surface)]
)
def grant_job(artifact_id: str, body: WorkflowJobGrantBody, user: Any = Depends(require_person_credential)) -> dict:
    """Grant a service workflow the one service app job it may start (admins). Replaces an earlier grant."""
    admin = human_id(user)
    try:
        grant = job_grants.grant_job(
            actor=user, actor_user_id=admin, artifact_id=artifact_id, app_slug=body.app, job_name=body.job
        )
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(
        user_id=admin,
        action="workflow.job_grant",
        resource=artifact_id,
        params={"app_id": grant["app_id"], "job": grant["job_name"], "service_account_id": grant["service_account_id"]},
    )
    return grant


@safety_router.delete(
    "/{artifact_id}/job-grant",
    status_code=204,
    response_class=Response,
    dependencies=[Depends(require_admin_all_surface)],
)
def revoke_job(artifact_id: str, user: Any = Depends(require_person_credential)) -> Response:
    """Revoke the service workflow's job grant (admins). New runs can no longer start the job."""
    admin = human_id(user)
    try:
        revoked = job_grants.revoke_job(actor=user, artifact_id=artifact_id)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(user_id=admin, action="workflow.job_revoke", resource=artifact_id, params={"revoked": revoked})
    return Response(status_code=204)


__all__ = ["router", "safety_router"]
