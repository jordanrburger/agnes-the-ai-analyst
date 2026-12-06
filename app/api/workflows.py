from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.artifacts import _actor, _service, _translate
from app.artifacts import access as pub_access
from app.artifacts.access import human_id, require_artifact_level, require_person
from app.artifacts.reader_auth import space_reader_enabled
from app.auth.dependencies import get_current_user
from src.artifacts import spaces as artifact_spaces
from src.artifacts.errors import ArtifactError, InvalidState
from src.audit_helpers import log_safe
from src.workflows import agent_use, exposure
from src.workflows import edits as workflow_edits
from src.workflows import service as workflows
from src.workflows.dsl import NAME_PATTERN, EditorControl, EditorIcon
from src.workflows.engine import console
from src.workflows.validator import ValidationResult


def _feature_disabled() -> HTTPException:
    return HTTPException(status_code=404, detail={"error": "feature_disabled"})


def require_workflows_surface(request: Request, user: Any = Depends(get_current_user)) -> None:
    if not exposure.surfaces_on_for(user):
        raise _feature_disabled()
    pub_access.ensure_artifacts_enabled()
    artifact_id = request.path_params.get("artifact_id")
    if artifact_id is not None and not exposure.visible():
        from src.repositories import workflows_repo

        workflow = workflows_repo().get(artifact_id)
        if not exposure.can_see(user, workflow):
            refusal = _own_credential_refusal(user) if exposure.is_instance_workflow(workflow) else None
            if refusal is not None:
                raise HTTPException(status_code=403, detail=refusal)
            raise _feature_disabled()
    if artifact_id is not None:
        hide_instance_workflow_unless_admin(user, artifact_id)


def hide_instance_workflow_unless_admin(user: Any, artifact_id: str) -> None:
    from src.repositories import workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if exposure.is_instance_workflow(workflow) and not exposure.is_instance_admin(user, stopping=True):
        refusal = _own_credential_refusal(user)
        if refusal is not None:
            raise HTTPException(status_code=403, detail=refusal)
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})


def _own_credential_refusal(user: Any) -> dict[str, str] | None:
    refusal = exposure.instance_admin_refusal(user)
    return refusal if refusal is not None and refusal["reason"] == "stack_surface_credential" else None


def require_workflows_authoring(user: Any = Depends(get_current_user)) -> None:
    if not exposure.visible():
        raise _feature_disabled()
    pub_access.ensure_artifacts_enabled()


def _require_authoring(user: Any, *, instance: bool) -> None:
    if not exposure.authoring_on_for(user, instance=instance):
        refusal = exposure.instance_admin_refusal(user) if instance and exposure.engine_on() else None
        if refusal is not None:
            raise HTTPException(status_code=403, detail=refusal)
        if instance and exposure.visible():
            message = "only an admin creates a service workflow"
            if not exposure.instance_ops_on() and exposure.is_instance_admin(user, stopping=True):
                message = "service workflows are off on this server: an admin turns on agent_workflows_engine first"
            raise HTTPException(status_code=403, detail={"error": "not_eligible", "message": message})
        raise _feature_disabled()
    pub_access.ensure_artifacts_enabled()


def _require_instance_admin_for(user: Any, artifact_id: str) -> None:
    from src.repositories import workflows_repo

    if exposure.is_instance_workflow(workflows_repo().get(artifact_id)) and not exposure.is_instance_admin(user):
        refusal = exposure.instance_admin_refusal(user)
        if refusal is not None:
            raise HTTPException(status_code=403, detail=refusal)
        raise HTTPException(
            status_code=403, detail={"error": "not_eligible", "message": "only an admin operates a service workflow"}
        )


router = APIRouter(prefix="/api/workflows", tags=["workflows"], dependencies=[Depends(require_workflows_surface)])

_require_read = require_artifact_level("read")


def _read_or_deputy(request: Request, user: Any = Depends(get_current_user)):
    from app.artifacts.access import at_least, effective_level
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.repositories import artifacts_repo, workflow_authority_repo

    artifact_id = request.path_params["artifact_id"]
    artifact = artifacts_repo().get(artifact_id)
    level = effective_level(user, artifact) if artifact else None
    if artifact is not None and level is not None and at_least(level, "read"):
        return user, artifact, level
    if (
        artifact is not None
        and artifact.get("status") != "trashed"
        and not isinstance(user, PRINCIPAL_TYPES)
        and workflow_authority_repo().is_active_deputy(artifact_id, human_id(user), datetime.now(UTC))
    ):
        return user, artifact, None
    raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})


_require_manage = require_artifact_level("manage")


class DefinitionBody(BaseModel):
    definition: dict[str, Any] | None = Field(
        default=None, description="The workflow as a JSON object. Send this or yaml."
    )
    yaml: str | None = Field(
        default=None, max_length=262144, description="The workflow as YAML text. Send this or definition."
    )
    instance: bool = Field(
        default=False,
        description="A service workflow: owned by the Agnes identity, operated by admins, it may only start "
        "its one granted service app job. Admins only.",
    )


class WorkflowCreate(DefinitionBody):
    title: str | None = Field(default=None, max_length=500, description="Defaults to the workflow's name.")


class VersionCreate(DefinitionBody):
    base_version: int = Field(ge=1, description="The version this one was written against; a newer head refuses it.")
    note: str | None = Field(default=None, max_length=500)


class IssueOut(BaseModel):
    code: str
    path: str
    message: str


class ValidationOut(BaseModel):
    valid: bool
    errors: list[IssueOut]
    warnings: list[IssueOut]
    digest: str | None = None
    contracts: dict[str, str]
    nested: list[dict[str, Any]]
    disclosure: dict[str, Any]
    normalized: dict[str, Any] | None = None


class WorkflowSaved(BaseModel):
    artifact_id: str
    version_number: int
    digest: str
    warnings: list[IssueOut]


class VersionRestore(BaseModel):
    base_version: int = Field(ge=1, description="The head version you looked at; a newer head refuses the restore.")


class WorkflowRestored(WorkflowSaved):
    restored_from: int


class WorkflowLastRun(BaseModel):
    id: str
    status: str = Field(description="The run's state, such as succeeded, failed, running or waiting_for_approval.")
    started_at: datetime | None = None
    finished_at: datetime | None = None
    reason: str | None = Field(default=None, description="For a rejected run: the reason the approver gave, if any.")


class WorkflowOpenRun(BaseModel):
    id: str
    state: str = Field(
        description="The run's state: queued, running, waiting_for_approval, blocked or outcome_unknown."
    )
    started_at: datetime | None = None
    created_at: datetime


class WorkflowStepOutline(BaseModel):
    name: str
    title: str | None = None
    kind: Literal["agent", "call", "human", "workflow", "dedupe", "switch", "fork", "loop", "rework", "group"]
    call: str | None = Field(default=None, description="The action a call step runs, such as slack.post_message.")


class WorkflowSpaceRef(BaseModel):
    id: str
    title: str


class WorkflowListItem(BaseModel):
    artifact_id: str
    title: str | None = None
    owner_user_id: str | None = None
    owner_name: str | None = None
    owner_email: str | None = None
    latest_version: int | None = None
    active_version: int | None = None
    paused_reason: str | None = None
    created_at: datetime | None = Field(default=None, description="When the workflow was first saved.")
    updated_at: datetime
    instance: bool = Field(default=False, description="True for a service workflow, owned by the Agnes identity.")
    last_run: WorkflowLastRun | None = Field(
        default=None,
        description="The newest live run of the active version, or of the latest activation while none is active; "
        "test runs and replay test runs do not count. Null when that version never ran live.",
    )
    open_live_run: WorkflowOpenRun | None = Field(
        default=None,
        description="The newest live run that has not finished, whatever its version; null when none is open "
        "or the caller may not inspect runs.",
    )
    latest_run_activity_at: datetime | None = Field(
        default=None,
        description="When any live run of the workflow was last created or finished; null without runs "
        "or when the caller may not inspect runs.",
    )
    next_run_at: datetime | None = Field(
        default=None,
        description="The next scheduled start of the active version when its trigger is a schedule; "
        "null for any other trigger, a paused or draft workflow.",
    )
    trigger_kind: Literal["manual", "schedule", "webhook", "event", "form"] | None = Field(
        default=None, description="How the active version starts; null when no version is active."
    )
    steps: list[WorkflowStepOutline] = Field(
        default_factory=list,
        description="The first top-level steps of the active version, else the latest one, for a preview.",
    )
    step_count: int = Field(default=0, description="How many top-level steps that version has.")
    preview: dict[str, Any] | None = Field(
        default=None,
        description="The trigger and steps of that version with long texts clipped, for drawing a diagram preview.",
    )
    schedule: str | None = Field(default=None, description="That version's schedule, as written in its trigger.")
    timezone: str | None = Field(default=None, description="The time zone of that schedule, when one is named.")
    viewer_is_deputy: bool = Field(default=False, description="True when the caller is an active deputy of it.")
    needs_reactivation: bool = Field(
        default=False, description="True when its authority changed since activation, so the owner activates it again."
    )
    agent_stopped: bool = Field(
        default=False,
        description="True when an agent the active version pins was edited or deleted since activation, so its runs stop there until it is activated again.",
    )
    spaces: list[WorkflowSpaceRef] = Field(
        default_factory=list,
        description="The Spaces that hold this workflow and that the caller can open; membership grants no access.",
    )


class WorkflowListResponse(BaseModel):
    data: list[WorkflowListItem]
    spaces_enabled: bool = Field(
        default=False, description="True when Spaces are switched on, so the list can group workflows by Space."
    )
    truncated: bool = Field(
        default=False, description="True when the list may be incomplete: the limit or the scan budget was reached."
    )
    note: str | None = Field(
        default=None,
        description="Set when the caller's credential leaves workflows out that they could see with another one, "
        "such as service workflows for an admin with a stack-surface token; it says why.",
    )


class DriftOut(BaseModel):
    name: str
    code: str
    pinned: str
    current: str | None = None


class LastActivationOut(BaseModel):
    activation_id: str
    activated_at: datetime
    activated_by: str
    note: str | None = None
    state: str


class WorkflowVersionOut(BaseModel):
    version_number: int
    digest: str
    created_by: str | None = None
    restored_from: int | None = None
    created_at: datetime
    contract_drift: list[DriftOut]
    last_activation: LastActivationOut | None = None
    definition: dict[str, Any] | None = None
    yaml: str | None = None
    form_fields: dict[str, Any] | None = Field(
        default=None,
        description="With the definition: the form this version starts from, as the JSON Schema a test run's "
        "input is checked against; null when it does not start from a form.",
    )
    test_refusal: str | None = Field(
        default=None,
        description="When the caller may test saved versions but not this one, why: an Editor tests only a version "
        "the owner saved or one that was activated. Null otherwise.",
    )


class PausedOut(BaseModel):
    at: datetime
    reason: str
    deputy_name: str | None = Field(
        default=None, description="The deputy who paused the workflow, when a deputy paused it; empty otherwise."
    )


class WorkflowJobGrantShown(BaseModel):
    app_id: str
    app_slug: str
    app_name: str | None = Field(default=None, description="The app's name; null when it cannot be read.")
    job_name: str
    service_account_id: str = Field(description="The service account the job runs as.")
    service_account_name: str | None = None
    granted_by: str = Field(description="The admin who granted the job.")
    granted_by_name: str | None = None
    granted_by_email: str | None = None
    granted_at: datetime


class WorkflowAgentChange(BaseModel):
    step: str
    agent_id: str | None = Field(
        default=None, description="Null for a viewer who neither manages the workflow nor may see that agent."
    )
    agent_name: str | None = None
    agent_gone: bool = False
    step_title: str | None = Field(default=None, description="The step's Title in the active version, when it has one.")


class WorkflowShow(BaseModel):
    artifact_id: str
    title: str | None = None
    artifact_status: str | None = None
    owner_user_id: str | None = None
    owner_name: str | None = None
    owner_email: str | None = None
    authority_epoch: int
    paused: PausedOut | None = None
    active_version: int | None = None
    active_authority_epoch: int | None = None
    active_activation_id: str | None = None
    needs_reactivation: bool = False
    agent_changes: list[WorkflowAgentChange] = Field(
        default_factory=list,
        description="Steps of the active version whose pinned agent was edited, replaced or deleted since activation; those steps stop until the version is activated again.",
    )
    deputy_view: bool = False
    viewer_is_deputy: bool = Field(
        default=False, description="True when the caller is an active deputy of the workflow's owner."
    )
    can_manage: bool = False
    can_test_versions: bool = Field(
        default=False,
        description="True when the caller may start a test run of any saved version, not only the active one.",
    )
    versions: list[WorkflowVersionOut]
    versions_next_before: int | None = None
    undo_target: int | None = Field(
        default=None, description='The version the head\'s "Back to version" goes to; null when there is none.'
    )
    version: WorkflowVersionOut | None = None
    instance: bool = Field(default=False, description="A service workflow: owned by Agnes, operated by admins.")
    job_grant: WorkflowJobGrantShown | None = Field(
        default=None, description="The one service app job a service workflow may start; null when none."
    )
    instance_operations: list[str] = Field(
        default_factory=list,
        description=(
            "What the caller may do to a service workflow as an admin (activate, deactivate, pause, resume, "
            "start_run, test_run, save_version, rerun_failed, grant_job, resolve_outcome_unknown); with the engine switch off only "
            "the stopping ones; empty otherwise."
        ),
    )


class WorkflowEditorLimits(BaseModel):
    min_length: int | None = None
    max_length: int | None = None
    minimum: float | None = None
    maximum: float | None = None
    exclusive_minimum: bool | None = None
    integer: bool | None = None
    min_items: int | None = None
    max_items: int | None = None
    pattern: str | None = None


class WorkflowEditorOption(BaseModel):
    value: str
    label: str
    group: str | None = Field(
        default=None, description="The heading the option is listed under, for an action its group."
    )
    unavailable: str | None = Field(
        default=None, description="Why the option cannot be picked here; it is shown but disabled."
    )


class WorkflowEditorField(BaseModel):
    key: str = Field(
        description="A dotted path in the step body or the workflow, `*` for each item of a list or map; "
        "the field a `set` edit names."
    )
    label: str
    help: str
    control: EditorControl
    required: bool
    limits: WorkflowEditorLimits | None = None
    binding_kinds: list[str] | None = None
    options: list[WorkflowEditorOption] | None = None
    default: float | None = Field(default=None, description="The value that applies while the field is empty.")


class WorkflowEditorStructure(BaseModel):
    key: str
    label: str
    operations: list[str] = Field(description="The edit operations that change this part on the diagram.")
    limits: WorkflowEditorLimits | None = None


class WorkflowEditorKey(BaseModel):
    key: str
    label: str


class WorkflowEditorPart(BaseModel):
    fields: list[WorkflowEditorField] = Field(description="What the side panel edits, in panel order.")
    structure: list[WorkflowEditorStructure]
    yaml_only: list[WorkflowEditorKey] = Field(description="Shown read-only; changed in YAML or by the designer.")


class WorkflowEditorKind(WorkflowEditorPart):
    label: str


class WorkflowEditorInsertable(BaseModel):
    kind: str
    label: str
    category: str = Field(description="The heading the kind is listed under in the add-a-step menu.")
    icon: EditorIcon
    description: str = Field(description="One line on what a step of this kind does.")


class WorkflowEditorUnavailableAction(BaseModel):
    name: str = Field(description="The action contract's name.")
    label: str
    service: str
    service_icon: EditorIcon
    description: str
    reason: str = Field(description="Why the action cannot be added here, and what makes it available.")


class WorkflowEditorActionGroup(BaseModel):
    label: str
    icon: EditorIcon
    description: str = Field(description="One line on what the group's actions do.")
    actions: list[str] = Field(description="The action contracts in the group, in menu order.")


class WorkflowEditOperationOut(BaseModel):
    op: str
    fields: list[str]
    description: str


class WorkflowEditorCatalogue(BaseModel):
    workflow: WorkflowEditorPart
    kinds: dict[str, WorkflowEditorKind]
    insertable: list[WorkflowEditorInsertable]
    action_groups: list[WorkflowEditorActionGroup] = Field(
        default_factory=list,
        description="The add-a-step menu's action groups, in order; every action it lists is in exactly one.",
    )
    unavailable_actions: list[WorkflowEditorUnavailableAction] = Field(
        default_factory=list,
        description="Actions the add-a-step menu shows but cannot add for this workflow, each with its reason.",
    )
    operations: list[WorkflowEditOperationOut] = Field(
        default_factory=list,
        description="The edit operations a preview or a saved edit takes, each with its fields; "
        "POST /api/workflows/{artifact_id}/edits/preview applies them in order.",
    )
    slot: str = Field(default_factory=str, description="How an insert or a move names the place a step goes.")


class DslOut(BaseModel):
    dsl_version: int
    json_schema: dict[str, Any] | None = Field(default=None, description="Absent when contract is given.")
    contracts: list[dict[str, Any]]
    editor: WorkflowEditorCatalogue | None = Field(default=None, description="Absent when contract or brief is given.")


def people_info(user_ids: list[str | None]) -> dict[str, dict[str, Any]]:
    from src.repositories import users_repo

    ids = sorted({str(u) for u in user_ids if u})
    if not ids:
        return {}
    return users_repo().get_info_by_ids(ids)


def _shown_job_grant(grant: dict[str, Any] | None) -> dict[str, Any] | None:
    if grant is None:
        return None
    from src.repositories import data_apps_repo

    people = people_info([grant["granted_by"], grant["service_account_id"]])
    admin = people.get(grant["granted_by"]) or {}
    account = people.get(grant["service_account_id"]) or {}
    app = data_apps_repo().get(grant["app_id"]) or {}
    return {
        "app_id": grant["app_id"],
        "app_slug": grant["app_slug"],
        "app_name": app.get("name"),
        "job_name": grant["job_name"],
        "service_account_id": grant["service_account_id"],
        "service_account_name": account.get("name"),
        "granted_by": grant["granted_by"],
        "granted_by_name": admin.get("name"),
        "granted_by_email": admin.get("email"),
        "granted_at": grant["granted_at"],
    }


def _invalid(result: ValidationResult) -> HTTPException:
    body = result.public()
    return HTTPException(
        status_code=422,
        detail={
            "error": "invalid_definition",
            "message": f"the definition has {len(result.errors)} problem(s)",
            "errors": body["errors"],
            "warnings": body["warnings"],
        },
    )


def _bad_input(exc: workflows.BadInput) -> HTTPException:
    return HTTPException(
        status_code=400, detail={"error": getattr(exc, "code", "invalid_content"), "message": str(exc)}
    )


def _not_a_workflow() -> HTTPException:
    return HTTPException(status_code=404, detail={"error": "not_a_workflow"})


@router.get("/dsl", response_model=DslOut)
def get_dsl(
    instance: bool = Query(default=False, description="Read it for a service workflow (admins only)."),
    contract: list[str] | None = Query(
        default=None,
        max_length=30,
        description="Only these action contracts, in full even with brief, by name (repeat it), without the JSON "
        "Schema and the editor catalogue.",
    ),
    brief: bool = Query(
        default=False,
        description="The JSON Schema and each action as its name, title, effect and description, without the editor "
        "catalogue; read the actions you use with contract.",
    ),
    user: Any = Depends(get_current_user),
) -> dict:
    """The workflow language: its JSON Schema, the action contracts a call step may use and the diagram editor's field catalogue."""
    _require_authoring(user, instance=instance)
    return workflows.dsl_description(instance=instance, names=contract, brief=brief)


class ConnectionSourceOut(BaseModel):
    id: str
    name: str
    personal_login: bool = Field(
        description="True when each person signs in to the connection as themselves; only such connections serve an "
        "agent step's tools."
    )
    connected: bool = Field(description="True when the caller has signed in to it, or it needs no personal sign-in.")


class ConnectionToolOut(BaseModel):
    name: str = Field(description="The tool's original name on the connected server, as a step's tool input names it.")
    description: str
    input_schema: dict[str, Any] = Field(description="The JSON Schema of the tool's arguments.")
    read_only: bool = Field(description="True when an admin marked it read-only; only then a step may use tool.read.")
    mutating: bool = Field(description="True when the registry says the tool may change something.")
    may_call: bool = Field(
        description="True when the caller may call it, including the grant to change things a mutating tool needs. "
        "A hint for the editor: readiness decides for the workflow's owner."
    )


class ConnectionToolsOut(BaseModel):
    source: ConnectionSourceOut | None = Field(
        description="The connection, or null when `probe` is set and the caller has no connection of that name."
    )
    tools: list[ConnectionToolOut]


@router.get("/connection-tools", response_model=ConnectionToolsOut)
def get_connection_tools(
    connection: str = Query(min_length=1, max_length=200, description="A connection's id or name."),
    probe: bool = Query(
        default=False,
        description="Answer a connection the caller cannot see, or that does not exist, with a null source "
        "instead of a 404, for the editor's check of which systems the workflow can reach.",
    ),
    user: Any = Depends(get_current_user),
) -> dict:
    """The passthrough tools of one connection that the caller may use, for the diagram editor's tool picker."""
    from src.workflows import connection_tools

    require_person(user)
    _require_authoring(user, instance=False)
    found = connection_tools.tools_for_editor(user, connection)
    if found is None:
        if probe:
            return {"source": None, "tools": []}
        raise HTTPException(status_code=404, detail={"error": "connection_not_found"})
    return found


class WorkflowTemplateOut(BaseModel):
    id: str
    title: str
    department: str
    summary: str
    actions: list[str] = Field(description="The actions the template uses, by their contract titles.")
    missing: list[str] = Field(description="The actions and workflow features it uses that are off on this instance.")
    available: bool = Field(description="True when nothing it uses is off here.")


class WorkflowTemplateListOut(BaseModel):
    templates: list[WorkflowTemplateOut]
    departments: list[str]


class WorkflowTemplateDetailOut(WorkflowTemplateOut):
    definition: dict[str, Any]
    yaml: str


@router.get("/templates", response_model=WorkflowTemplateListOut)
def list_workflow_templates(
    department: str | None = Query(default=None, max_length=100, description="Only this department's templates."),
    user: Any = Depends(get_current_user),
) -> dict:
    """The curated workflow templates, grouped by department: starting points the designer adapts to a case."""
    from src.workflows import templates

    _require_authoring(user, instance=False)
    rows = templates.list_templates(department)
    return {"templates": rows, "departments": templates.departments_of(rows)}


@router.get("/templates/{template_id}", response_model=WorkflowTemplateDetailOut)
def get_workflow_template(template_id: str, user: Any = Depends(get_current_user)) -> dict:
    """One curated workflow template with its definition, as data and as YAML. Nothing is saved."""
    from src.workflows import templates

    _require_authoring(user, instance=False)
    found = templates.get_template(template_id)
    if found is None:
        raise HTTPException(status_code=404, detail={"error": "template_not_found"})
    return found


@router.post("/validate", response_model=ValidationOut)
def validate_workflow(body: DefinitionBody, user: Any = Depends(get_current_user)) -> dict:
    """Check a definition without saving it. Returns every problem, each with a code and a path."""
    _require_authoring(user, instance=body.instance)
    try:
        raw = workflows.parse_input(body.definition, body.yaml)
    except workflows.BadInput as exc:
        raise _bad_input(exc) from exc
    owner = exposure.instance_owner_id() if body.instance else human_id(user)
    return workflows.validate(raw, owner_user_id=owner, actor=_actor(user), instance=body.instance).public()


@router.get("", response_model=WorkflowListResponse)
def list_workflows(
    limit: int = Query(default=workflows.WORKFLOW_LIST_CAP, ge=1, le=workflows.WORKFLOW_LIST_CAP),
    q: str | None = Query(
        default=None, max_length=200, description="Only workflows whose title holds every word, any case."
    ),
    active: bool | None = Query(
        default=None, description="true: only workflows with an active version; false: only those without one."
    ),
    mine: bool = Query(default=False, description="Only the workflows you own."),
    user: Any = Depends(get_current_user),
) -> dict:
    """The workflows you can open, newest change first; `truncated` is true when the list may be incomplete."""
    rows, truncated = workflows.list_visible_workflows(
        user, limit, query=q, active=active, owner_user_id=human_id(user) if mine else None
    )
    people = people_info([row["owner_user_id"] for row in rows])
    summaries = console.list_summaries([row["artifact_id"] for row in rows], user)
    outlines = workflows.list_outlines([row for row in rows if row["definition_visible"]])
    stopped = agent_use.stopped_artifacts(
        [row["artifact_id"] for row in rows if row["definition_visible"] and row["active_version"] is not None]
    )
    spaces_enabled = space_reader_enabled()
    member_of = (
        artifact_spaces.readable_memberships(user, [row["artifact_id"] for row in rows]) if spaces_enabled else {}
    )
    for row in rows:
        row.pop("definition_visible", None)
        if not row.pop("runs_visible", False):
            summaries[row["artifact_id"]].update(
                last_run=None, next_run_at=None, open_live_run=None, latest_run_activity_at=None
            )
    instance_owner = exposure.instance_owner_id()
    refusal = _own_credential_refusal(user) if instance_owner is not None else None
    return {
        "truncated": truncated,
        "spaces_enabled": spaces_enabled,
        "note": f"Service workflows are left out. {refusal['message']}" if refusal else None,
        "data": [
            {
                **row,
                "owner_name": (people.get(row["owner_user_id"]) or {}).get("name"),
                "owner_email": (people.get(row["owner_user_id"]) or {}).get("email"),
                "instance": instance_owner is not None and row["owner_user_id"] == instance_owner,
                "agent_stopped": row["artifact_id"] in stopped,
                "spaces": member_of.get(row["artifact_id"], []),
                **summaries[row["artifact_id"]],
                **outlines.get(row["artifact_id"], {}),
            }
            for row in rows
        ],
    }


@router.post("", status_code=201, response_model=WorkflowSaved)
def create_workflow(body: WorkflowCreate, user: Any = Depends(get_current_user), svc: Any = Depends(_service)) -> dict:
    """Save a new workflow as an Artifact. The definition is validated first; nothing is activated."""
    from app.auth.session_principal import AgentPrincipal

    _require_authoring(user, instance=body.instance)
    if not isinstance(user, AgentPrincipal):
        pub_access.require_person(user)
    try:
        raw = workflows.parse_input(body.definition, body.yaml)
        saved = workflows.create_workflow(
            actor=_actor(user), title=body.title, raw=raw, artifacts_service=svc, instance=body.instance
        )
    except workflows.BadInput as exc:
        raise _bad_input(exc) from exc
    except workflows.DefinitionInvalid as exc:
        raise _invalid(exc.result) from exc
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.create",
        resource=saved["artifact_id"],
        params={"version": saved["version_number"], "digest": saved["digest"], "instance": body.instance},
    )
    return saved


def _may_test_versions(user: Any, artifact_id: str) -> bool:
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.repositories import workflows_repo
    from src.workflows.engine import runs as engine_runs

    if isinstance(user, PRINCIPAL_TYPES):
        return False
    return engine_runs.may_test_versions(user, workflows_repo().get(artifact_id), human_id(user))


def _mark_untestable_versions(user: Any, artifact_id: str, versions: list[dict[str, Any]]) -> None:
    from src.repositories import workflows_repo
    from src.workflows.engine import runs as engine_runs

    refusals = engine_runs.version_test_refusals(user, workflows_repo().get(artifact_id), human_id(user), versions)
    for version in versions:
        reason = refusals.get(int(version["version_number"]))
        version["test_refusal"] = f"{reason[:1].upper()}{reason[1:]}." if reason else None


def _may_name_agent(user: Any, level: Any):
    from app.auth.session_principal import PRINCIPAL_TYPES

    if pub_access.at_least(level, "manage"):
        return lambda agent_id: True
    if isinstance(user, PRINCIPAL_TYPES):
        return lambda agent_id: False
    from app.api.agents_admin import agent_visible_to

    return lambda agent_id: agent_visible_to(agent_id, user)


@router.get("/{artifact_id}", response_model=WorkflowShow)
def show_workflow(
    version: int | None = Query(default=None, ge=1, description="A version number; the latest when omitted."),
    versions_before: int | None = Query(
        default=None, ge=1, description="Page the version list: only versions below this number."
    ),
    ctx: Any = Depends(_read_or_deputy),
) -> dict:
    """A workflow with its versions (50 per page, see versions_next_before) and one version's definition."""
    user, pub, level = ctx
    try:
        shown = workflows.show_workflow(pub, version, versions_before)
    except workflows.NotAWorkflow as exc:
        raise _not_a_workflow() from exc
    except workflows.VersionNotFound as exc:
        raise HTTPException(status_code=404, detail={"error": "version_not_found"}) from exc
    from src.repositories import workflow_activations_repo, workflow_authority_repo

    owner = people_info([shown["owner_user_id"]]).get(shown["owner_user_id"]) or {}
    paused = shown["paused"]
    if paused and paused["reason"] == "owner_request":
        from src.workflows.operators import pausing_deputy

        deputy_id = pausing_deputy(pub["id"], paused["at"])
        if deputy_id:
            deputy = people_info([deputy_id]).get(deputy_id) or {}
            shown["paused"] = {**paused, "deputy_name": deputy.get("name") or deputy.get("email") or "a deputy"}
    active = workflow_activations_repo().get_active(pub["id"])
    active_epoch = active["authority_epoch"] if active else None
    out = {
        **shown,
        "owner_name": owner.get("name"),
        "owner_email": owner.get("email"),
        "active_authority_epoch": active_epoch,
        "active_activation_id": active["id"] if active else None,
        "needs_reactivation": active_epoch is not None and active_epoch != shown["authority_epoch"],
        "agent_changes": (agent_use.agent_changes(active, _may_name_agent(user, level)) if level is not None else []),
        "can_manage": level is not None and pub_access.at_least(level, "manage"),
        "can_test_versions": level is not None
        and pub_access.at_least(level, "manage")
        and _may_test_versions(user, pub["id"]),
        "undo_target": workflows.undo_target(pub["id"]) if level is not None else None,
        "viewer_is_deputy": level is None
        or (
            shown["owner_user_id"] is not None
            and human_id(user) != shown["owner_user_id"]
            and workflow_authority_repo().is_active_deputy(pub["id"], human_id(user), datetime.now(UTC))
        ),
    }
    if out["can_test_versions"]:
        _mark_untestable_versions(user, pub["id"], [*out["versions"], *([out["version"]] if out["version"] else [])])
    if exposure.is_instance_workflow(shown):
        from src.workflows.job_grants import job_grant
        from src.workflows.operators import instance_operations_for

        out.update(
            instance=True,
            job_grant=_shown_job_grant(job_grant(pub["id"])),
            instance_operations=instance_operations_for(user),
        )
    if level is None:
        out.update(versions=[], versions_next_before=None, version=None, deputy_view=True)
    return out


@router.post("/{artifact_id}/versions", status_code=201, response_model=WorkflowSaved)
def add_version(body: VersionCreate, ctx: Any = Depends(_require_manage), svc: Any = Depends(_service)) -> dict:
    """Save a new version of a workflow. An Editor writes it; activating a version is a separate, owner-only step."""
    user, pub, level = ctx
    _require_instance_admin_for(user, pub["id"])
    try:
        raw = workflows.parse_input(body.definition, body.yaml)
        saved = workflows.add_version(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            raw=raw,
            base_version=body.base_version,
            note=body.note,
            artifacts_service=svc,
        )
    except workflows.BadInput as exc:
        raise _bad_input(exc) from exc
    except workflows.NotAWorkflow as exc:
        raise _not_a_workflow() from exc
    except workflows.DefinitionInvalid as exc:
        raise _invalid(exc.result) from exc
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.version.create",
        resource=pub["id"],
        params={"version": saved["version_number"], "digest": saved["digest"]},
    )
    return saved


_Name = Annotated[str, Field(pattern=NAME_PATTERN)]
_StepKind = Literal["agent", "call", "human", "workflow", "by", "switch", "fork", "for", "rework", "do"]


class WorkflowEditList(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner: str | None = Field(
        default=None, pattern=NAME_PATTERN, description="The step that holds the list; null for the workflow's steps."
    )
    part: str = Field(
        default="do",
        pattern=workflow_edits.LIST_PART_PATTERN,
        description="do: the owner's own steps (a do group, a for loop or a rework block; the workflow's steps when "
        "owner is null); case:<N>: the steps of case N of a decision; default: the decision's default steps.",
    )


class WorkflowEditSlot(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="forbid")

    list_: WorkflowEditList = Field(alias="list")
    after: str | None = Field(
        default=None, pattern=NAME_PATTERN, description="The step it goes after; null puts it first in the list."
    )


class WorkflowEditSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["set"]
    step: str | None = Field(default=None, pattern=NAME_PATTERN, description="The step; null for the workflow itself.")
    field: str = Field(
        pattern=workflow_edits.FIELD_PATTERN,
        description="A dotted path in the step or the workflow, such as title, input.channel or budget.usd.",
    )
    value: Any = Field(description="The new value; null clears the field. Required, so a left-out value is refused.")


class WorkflowEditSetBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["set_binding"]
    name: _Name
    value: dict[str, Any] = Field(
        description="The binding as the language writes it, such as {person: name@example.com} or "
        "{agent: slug, owner: $bindings.lead}."
    )


class WorkflowEditRemoveBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["remove_binding"]
    name: _Name


class WorkflowEditInsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["insert"]
    slot: WorkflowEditSlot
    kind: _StepKind
    title: str | None = Field(default=None, max_length=200, description="The new step's title.")
    name: str | None = Field(
        default=None,
        pattern=NAME_PATTERN,
        description="The new step's name; made from the title, or from the kind, when omitted.",
    )


class WorkflowEditMove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["move"]
    step: _Name
    slot: WorkflowEditSlot


class WorkflowEditDelete(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["delete"]
    step: _Name


class WorkflowEditAddCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_case"]
    step: _Name
    when: str | bool | None = Field(default=None, description="The case's condition; empty when omitted.")
    at: int | None = Field(default=None, ge=0, description="Its position; just before the default when omitted.")


class WorkflowEditRemoveCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["remove_case"]
    step: _Name
    index: int = Field(ge=0)


class WorkflowEditAddBranch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["add_branch"]
    step: _Name
    branch: _Name
    kind: _StepKind | None = Field(default=None, description="The branch's kind; a group of steps (do) when omitted.")


class WorkflowEditRemoveBranch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Literal["remove_branch"]
    step: _Name
    branch: _Name


WorkflowEditOp = Annotated[
    WorkflowEditSet
    | WorkflowEditSetBinding
    | WorkflowEditRemoveBinding
    | WorkflowEditInsert
    | WorkflowEditMove
    | WorkflowEditDelete
    | WorkflowEditAddCase
    | WorkflowEditRemoveCase
    | WorkflowEditAddBranch
    | WorkflowEditRemoveBranch,
    Field(discriminator="op"),
]


class WorkflowEditMadeOn(BaseModel):
    version: int = Field(ge=1)
    count: int = Field(ge=0, le=workflow_edits.MAX_OPS)


class WorkflowEditPreviewIn(BaseModel):
    base_version: int | None = Field(
        default=None,
        ge=1,
        description="The version the operations start from and the changes compare with; the newest when omitted.",
    )
    definition: dict[str, Any] | None = Field(
        default=None, description="Start from this definition instead of the version's. Send this, yaml or neither."
    )
    yaml: str | None = Field(
        default=None, max_length=262144, description="Start from this YAML text instead of the version's."
    )
    ops: list[WorkflowEditOp] = Field(
        default_factory=list,
        max_length=workflow_edits.MAX_OPS,
        description="The operations, applied in order; one that cannot apply is reported and skipped.",
    )
    scope_for: list[_Name] = Field(
        default_factory=list,
        max_length=workflow_edits.MAX_SCOPE_NAMES,
        description="The steps whose references in scope to return.",
    )
    made_on: WorkflowEditMadeOn | None = Field(
        default=None,
        description="The version the first `count` operations were made on, when the base moved since; an operation "
        "on a decision's case is skipped when that decision's cases differ between the two versions.",
    )
    working_copy: bool | None = Field(
        default=None,
        description="Start from the unsaved working copy the diagram editor sent with the current turn of this "
        "workflow's own designer chat, so the caller sends only its operations. Only that chat's credential may "
        "use it; send it instead of definition and yaml.",
    )


class WorkflowEditOpResult(BaseModel):
    index: int
    applied: bool
    reason: str | None = Field(default=None, description="Why the operation did not apply.")
    name: str | None = Field(default=None, description="The name an insert gave the new step.")


class WorkflowEditStepChange(BaseModel):
    name: str
    change: Literal["added", "removed", "changed"]


class WorkflowEditChanges(BaseModel):
    steps: list[WorkflowEditStepChange]
    other: list[str] = Field(description="The workflow's own keys that changed; do when its steps were reordered.")


class WorkflowEditScopeBinding(BaseModel):
    name: str
    kind: str


class WorkflowEditScopeEntry(BaseModel):
    name: str
    fields: list[str] = Field(description="The output fields it is known to have.")


class WorkflowEditScope(BaseModel):
    bindings: list[WorkflowEditScopeBinding]
    run: list[WorkflowEditScopeEntry]
    steps: list[WorkflowEditScopeEntry] = Field(description="The steps that run before this one, in order.")
    loop: list[WorkflowEditScopeEntry] = Field(description="The loop variables of the loops around this step.")
    rework: bool = Field(description="True inside a rework block.")


class WorkflowEditPreviewOut(BaseModel):
    base_version: int
    head_version: int
    definition: dict[str, Any] = Field(description="The result, normalized when it is valid, as edited when not.")
    valid: bool
    errors: list[IssueOut]
    warnings: list[IssueOut]
    yaml: str
    changes: WorkflowEditChanges = Field(description="The step changes against base_version.")
    ops: list[WorkflowEditOpResult]
    scope: dict[str, WorkflowEditScope | None] = Field(
        description="For each step in scope_for, what its references may name; null when there is no such step."
    )
    next_runs: list[datetime] = Field(
        default_factory=list,
        description="The next three starts of a cron schedule, in UTC, worked out in the schedule's time zone "
        "the way the scheduler does; empty for every, after and any other trigger.",
    )


_WORKING_COPY_UNAVAILABLE = (
    "No working copy from the diagram editor came with this turn of this workflow's designer chat; send yaml instead."
)


def _designer_working_copy(request: Request, user: dict[str, Any], artifact_id: str) -> dict[str, Any]:
    from app.auth.dependencies import credential_chat_session_id
    from app.chat import working_copy

    session_id = credential_chat_session_id(request)
    try:
        if session_id is None:
            raise working_copy.WorkingCopyUnavailable("not_this_designer")
        return working_copy.latest_for_session(session_id, artifact_id, str(user.get("email") or ""))
    except working_copy.WorkingCopyUnavailable as exc:
        raise HTTPException(
            status_code=409,
            detail={"error": "working_copy_unavailable", "reason": exc.reason, "message": _WORKING_COPY_UNAVAILABLE},
        ) from exc


@router.post(
    "/{artifact_id}/edits/preview",
    response_model=WorkflowEditPreviewOut,
    responses={
        409: {
            "description": "working_copy is true but the caller is not this workflow's designer chat, or the "
            "chat's current turn carried no working copy: {error: working_copy_unavailable, reason, message}."
        }
    },
)
def preview_workflow_edits(body: WorkflowEditPreviewIn, request: Request, ctx: Any = Depends(_require_manage)) -> dict:
    """Apply edit operations to a workflow and check the result without saving it. Editors only."""
    user, pub, level = ctx
    _require_instance_admin_for(user, pub["id"])
    if pub.get("status") == "trashed":
        raise _translate(InvalidState("this artifact is in the bin", hint="restore it first"))
    base_version = body.base_version
    yaml_text = body.yaml
    if body.working_copy:
        if body.definition is not None or body.yaml is not None:
            raise _bad_input(workflows.BadInput("send working_copy or a definition or yaml, not both"))
        copy = _designer_working_copy(request, user, pub["id"])
        if base_version is not None and base_version != copy["base_version"]:
            raise _bad_input(
                workflows.BadInput(f"the working copy is based on version {copy['base_version']}, not {base_version}")
            )
        base_version = copy["base_version"]
        yaml_text = copy["yaml"]
    try:
        start = workflows.parse_edit_start(body.definition, yaml_text)
        return workflows.preview_edits(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            base_version=base_version,
            start=start,
            ops=[op.model_dump(by_alias=True) for op in body.ops],
            scope_for=body.scope_for,
            made_on=body.made_on.model_dump() if body.made_on else None,
        )
    except workflows.BadInput as exc:
        raise _bad_input(exc) from exc
    except workflows.NotAWorkflow as exc:
        raise _not_a_workflow() from exc
    except workflows.VersionNotFound as exc:
        raise HTTPException(status_code=404, detail={"error": "version_not_found"}) from exc


designer_router = APIRouter(prefix="/api/workflows", tags=["workflows"])


class WorkflowEditProposalIn(BaseModel):
    ops: list[WorkflowEditOp] = Field(
        min_length=1, max_length=workflow_edits.MAX_OPS, description="The operations, as for the edit preview."
    )


class WorkflowEditProposalOut(BaseModel):
    handed_to_page: bool
    checked: bool
    ops: int
    message: str


@designer_router.post(
    "/{artifact_id}/edits/propose",
    response_model=WorkflowEditProposalOut,
    responses={
        404: {
            "description": "Not that workflow's own designer chat session, its owner is no admin, or it is not a "
            "live service workflow with service operations on: {error: artifact_not_found}."
        }
    },
)
def propose_workflow_edits(
    artifact_id: str, body: WorkflowEditProposalIn, request: Request, user: Any = Depends(get_current_user)
) -> dict:
    """Hand a designer's operations for a service workflow to its diagram editor, unchecked; reads and saves nothing.

    Only the credential of that workflow's own designer chat session gets an answer; anyone else gets 404. The page
    checks and applies the operations with the admin's web session."""
    from app.auth.dependencies import credential_chat_session_id
    from app.chat.artifact_companion import CompanionRefused
    from app.chat.workflow_designer import SERVICE_WORKFLOW_PROPOSAL, check_proposal

    session_id = credential_chat_session_id(request)
    if session_id is None:
        raise HTTPException(status_code=404, detail={"error": "artifact_not_found"})
    try:
        check_proposal(session_id, artifact_id, human_id(user))
    except CompanionRefused as refused:
        raise refused.http() from refused
    return {"handed_to_page": True, "checked": False, "ops": len(body.ops), "message": SERVICE_WORKFLOW_PROPOSAL}


@router.post("/{artifact_id}/versions/{version}/restore", status_code=201, response_model=WorkflowRestored)
def restore_version(
    artifact_id: str,
    version: int,
    body: VersionRestore,
    ctx: Any = Depends(_require_manage),
    svc: Any = Depends(_service),
) -> dict:
    """Save an older version's definition as a new version. An Editor does it; the active version does not change."""
    user, pub, level = ctx
    _require_instance_admin_for(user, pub["id"])
    try:
        saved = workflows.restore_version(
            actor=_actor(user, level=level),
            artifact_id=pub["id"],
            version_number=version,
            base_version=body.base_version,
            artifacts_service=svc,
        )
    except workflows.NotAWorkflow as exc:
        raise _not_a_workflow() from exc
    except workflows.VersionNotFound as exc:
        raise HTTPException(status_code=404, detail={"error": "version_not_found"}) from exc
    except workflows.DefinitionInvalid as exc:
        raise _invalid(exc.result) from exc
    except ArtifactError as exc:
        raise _translate(exc) from exc
    log_safe(
        user_id=human_id(user),
        action="workflow.version.restore",
        resource=pub["id"],
        params={"version": saved["version_number"], "restored_from": version, "digest": saved["digest"]},
    )
    return saved


__all__ = ["designer_router", "router"]
