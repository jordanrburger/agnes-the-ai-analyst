from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.api.workflows import people_info, require_workflows_enabled
from app.artifacts.access import effective_level, human_id
from app.auth.dependencies import get_current_user, require_person_credential
from src.audit_helpers import log_safe
from src.workflows import activation as activation_rules
from src.workflows import consents as consent_rules
from src.workflows import errors as E
from src.workflows import handover as handover_rules
from src.workflows import operators
from src.workflows.operators import Operator

router = APIRouter(prefix="/api/workflows", tags=["workflows"], dependencies=[Depends(require_workflows_enabled)])
safety_router = APIRouter(prefix="/api/workflows", tags=["workflows"])


class WorkflowCheckOut(BaseModel):
    code: str
    status: str
    kind: str
    message: str
    path: str = ""
    subject: str | None = None


class WorkflowReadinessOut(BaseModel):
    artifact_id: str
    version_number: int | None = None
    digest: str | None = None
    ready: bool
    authority_epoch: int | None = None
    checks: list[WorkflowCheckOut]
    disclosure: dict[str, Any]
    duration_ms: int
    probed_connections: int


class WorkflowActivateBody(BaseModel):
    version: int | None = Field(default=None, ge=1, description="The version to activate; the latest when omitted.")
    acknowledged: list[str] = Field(
        default_factory=list,
        max_length=50,
        description="pair_id of every disclosure the owner acknowledges, as listed by the readiness check.",
    )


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


class WorkflowDeactivateOut(BaseModel):
    deactivated: bool
    activation_id: str | None = None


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


class WorkflowConsentRevokedOut(BaseModel):
    revoked: bool
    consent_id: str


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


class WorkflowDeputyRemovedOut(BaseModel):
    removed: bool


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
}


def _http(exc: E.WorkflowError) -> HTTPException:
    if isinstance(exc, activation_rules.NotReady):
        return HTTPException(
            status_code=422,
            detail={"error": "not_ready", "message": exc.message, "readiness": exc.report.public()},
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
        raise HTTPException(status_code=404, detail={"error": "not_found"})
    try:
        return operators.resolve_operator(human_id(user), artifact_id, operation)
    except E.NotEligible as exc:
        if artifact is None or effective_level(user, artifact) is None:
            raise HTTPException(status_code=404, detail={"error": "not_found"}) from exc
        raise _http(exc) from exc
    except E.WorkflowError as exc:
        raise HTTPException(status_code=404, detail={"error": "not_a_workflow"}) from exc


def _is_person_credential(request: Request, user: Any) -> bool:
    try:
        require_person_credential(request, user)
    except HTTPException:
        return False
    return True


@router.get("/{artifact_id}/readiness", response_model=WorkflowReadinessOut)
def get_readiness(
    request: Request,
    artifact_id: str,
    version: int | None = Query(
        default=None, ge=1, description="The version to check; the active one, else the latest."
    ),
    probe: bool = Query(default=True, description="Also check the connections live."),
    acknowledged: list[str] | None = Query(default=None, max_length=50),
    user: Any = Depends(get_current_user),
) -> dict:
    """Check whether a workflow can be activated: local checks plus bounded live checks of its connections."""
    _operator(user, artifact_id, "view")
    report = activation_rules.check_readiness(
        artifact_id=artifact_id,
        version_number=version,
        acknowledged=acknowledged or (),
        probe=probe and _is_person_credential(request, user),
    )
    return report.public()


@router.post("/{artifact_id}/activate", response_model=WorkflowActivationOut)
def activate(artifact_id: str, body: WorkflowActivateBody, user: Any = Depends(require_person_credential)) -> dict:
    """Activate a version (owner only). The readiness check has to be green; the owner's acknowledgements are recorded."""
    owner = human_id(user)
    try:
        activation = activation_rules.activate(
            user_id=owner, artifact_id=artifact_id, version_number=body.version, acknowledged=body.acknowledged
        )
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(
        user_id=owner,
        action="workflow.activate",
        resource=artifact_id,
        params={
            "version": activation["version_number"],
            "digest": activation["definition_digest"],
            "authority_epoch": activation["authority_epoch"],
            "acknowledged": len(activation["acknowledgements"]),
        },
    )
    return activation


@safety_router.post("/{artifact_id}/deactivate", response_model=WorkflowDeactivateOut)
def deactivate(artifact_id: str, user: Any = Depends(require_person_credential)) -> dict:
    """Retire the active activation (owner only). A saved version is kept as evidence."""
    owner = human_id(user)
    try:
        result = activation_rules.deactivate(user_id=owner, artifact_id=artifact_id)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(user_id=owner, action="workflow.deactivate", resource=artifact_id, params=result)
    return result


@safety_router.post("/{artifact_id}/pause", response_model=WorkflowPauseOut)
def pause(artifact_id: str, user: Any = Depends(require_person_credential)) -> dict:
    """Pause a workflow (the owner or an active deputy). Nothing is dispatched while it is paused."""
    person = human_id(user)
    try:
        result = operators.pause(user_id=person, artifact_id=artifact_id)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(user_id=person, action="workflow.pause", resource=artifact_id, params={"by": result["by"]})
    return result


@router.post("/{artifact_id}/resume", response_model=WorkflowPauseOut)
def resume(artifact_id: str, user: Any = Depends(require_person_credential)) -> dict:
    """Resume a paused workflow (the owner; a deputy only after a pause the owner or a failure limit set)."""
    person = human_id(user)
    try:
        result = operators.resume(user_id=person, artifact_id=artifact_id)
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(user_id=person, action="workflow.resume", resource=artifact_id, params={"by": result["by"]})
    return result


def _fail(user: Any, artifact_id: str, exc: E.WorkflowError) -> HTTPException:
    if isinstance(exc, E.NotEligible):
        from src.repositories import artifacts_repo

        artifact = artifacts_repo().get(artifact_id)
        if artifact is None or effective_level(user, artifact) is None:
            return HTTPException(status_code=404, detail={"error": "not_found"})
    return _http(exc)


@router.get("/{artifact_id}/consents", response_model=WorkflowConsentListOut)
def list_consents(artifact_id: str, user: Any = Depends(get_current_user)) -> dict:
    """Who lends which connection to the workflow, and what each consent allows (owner and deputies)."""
    _operator(user, artifact_id, "view")
    rows = consent_rules.list_consents(artifact_id)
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


@safety_router.delete("/{artifact_id}/consents/{consent_id}", response_model=WorkflowConsentRevokedOut)
def revoke_consent(artifact_id: str, consent_id: str, user: Any = Depends(require_person_credential)) -> dict:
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
    return {"revoked": True, "consent_id": consent_id}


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
    owner = human_id(user)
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
    return row


@router.delete("/{artifact_id}/deputies/{deputy_user_id}", response_model=WorkflowDeputyRemovedOut)
def remove_deputy(artifact_id: str, deputy_user_id: str, user: Any = Depends(require_person_credential)) -> dict:
    """End a deputy grant (owner only)."""
    owner = human_id(user)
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
    return {"removed": removed}


@router.post("/{artifact_id}/handover", response_model=WorkflowHandoverOut)
def handover(artifact_id: str, body: WorkflowHandoverBody, user: Any = Depends(require_person_credential)) -> dict:
    """Hand the workflow to another person (owner only). It is paused, authority moves on, pending approvals are void and consents that do not allow succession lapse."""
    owner = human_id(user)
    try:
        result = handover_rules.hand_over(
            user_id=owner, artifact_id=artifact_id, new_owner_user_id=body.new_owner_user_id
        )
    except E.WorkflowError as exc:
        raise _fail(user, artifact_id, exc) from exc
    log_safe(
        user_id=owner,
        action="workflow.handover",
        resource=artifact_id,
        params={"new_owner_user_id": body.new_owner_user_id},
    )
    return result


__all__ = ["router", "safety_router"]
