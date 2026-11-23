from __future__ import annotations

from typing import Any

from src.workflows.errors import NotEligible, WorkflowError

NOT_INSTANCE_WORKFLOW = "not_instance_workflow"
JOB_NOT_GRANTED = "job_not_granted"
SERVICE_ACCOUNT_INACTIVE = "service_account_inactive"
SERVICE_ACCOUNT_CHANGED = "service_account_changed"
JOB_HAS_SCHEDULE = "job_has_schedule"
JOB_NOT_FOUND = "job_not_found"
APP_NOT_RUNNABLE = "app_not_runnable"
JOB_PARAMS_INVALID = "job_params_invalid"


REFUSAL_MESSAGES = {
    NOT_INSTANCE_WORKFLOW: "only an instance workflow starts a job of an app",
    JOB_NOT_GRANTED: "this workflow is not granted the job its step starts; an admin grants it with "
    "agnes workflow grant-job",
    JOB_HAS_SCHEDULE: "the job still starts on its own schedule; set it to manual in the app's jobs.json and "
    "deploy the app",
    SERVICE_ACCOUNT_CHANGED: "the app runs as another service account than the one the job was granted with; an "
    "admin grants the job again",
    SERVICE_ACCOUNT_INACTIVE: "the service account the job runs as is not active",
    JOB_NOT_FOUND: "the app no longer declares the granted job; deploy it again or grant another job",
    APP_NOT_RUNNABLE: "the app is not deployed and running; start or deploy it first",
    JOB_PARAMS_INVALID: "the step's params do not fit the params the job declares in its jobs.json; fix the step "
    "or the app",
}


def refusal_message(code: str) -> str:
    return REFUSAL_MESSAGES.get(code, code)


class GrantRefused(WorkflowError):
    code = "job_grant_refused"


def job_grant(artifact_id: str) -> dict[str, Any] | None:
    from src.repositories import workflow_job_grants_repo

    return workflow_job_grants_repo().get(artifact_id)


def check_job_start(artifact_id: str, app_id: str, job_name: str) -> str | None:
    from src.repositories import data_apps_repo, workflows_repo
    from src.workflows import exposure

    if not exposure.is_instance_workflow(workflows_repo().get(artifact_id)):
        return NOT_INSTANCE_WORKFLOW
    grant = job_grant(artifact_id)
    if grant is None or grant["app_id"] != app_id or grant["job_name"] != job_name:
        return JOB_NOT_GRANTED
    if _own_schedule(app_id, job_name) is not None:
        return JOB_HAS_SCHEDULE
    return _account_problem(data_apps_repo().get(app_id), grant["service_account_id"])


def start_refusal(artifact_id: str, definition: dict[str, Any]) -> str | None:
    from src.workflows import contracts as contract_registry
    from src.workflows import definition_view as view

    steps = [
        call_input or {}
        for _name, contract, call_input in view.call_steps(definition)
        if contract == contract_registry.APP_JOB_CONTRACT
    ]
    if not steps:
        return None
    grant = job_grant(artifact_id)
    if grant is None:
        return JOB_NOT_GRANTED
    for call_input in steps:
        app = view.resolve_value(definition, call_input.get("app"))
        job = view.resolve_value(definition, call_input.get("job"))
        if isinstance(app, str) and isinstance(job, str) and (app, job) != (grant["app_slug"], grant["job_name"]):
            return JOB_NOT_GRANTED
    from app.services.data_app_jobs import schedulable
    from src.repositories import data_app_jobs_repo, data_apps_repo

    app_row = data_apps_repo().get(grant["app_id"])
    if app_row is None or not schedulable(app_row):
        return APP_NOT_RUNNABLE
    job = data_app_jobs_repo().get_job(grant["app_id"], grant["job_name"])
    if job is None:
        return JOB_NOT_FOUND
    from src.workflows.param_schema import literal_problems

    if any(literal_problems(job.get("params"), call_input.get("params")) for call_input in steps):
        return JOB_PARAMS_INVALID
    return check_job_start(artifact_id, grant["app_id"], grant["job_name"])


def _own_schedule(app_id: str, job_name: str) -> str | None:
    from src.data_apps.jobs import MANUAL
    from src.repositories import data_app_jobs_repo

    job = data_app_jobs_repo().get_job(app_id, job_name)
    if job is None or job["schedule"] == MANUAL:
        return None
    return str(job["schedule"])


def _account_problem(app: dict[str, Any] | None, granted_account_id: str) -> str | None:
    from src.data_apps.identity import service_account_of
    from src.repositories import users_repo
    from src.service_accounts import SERVICE_ACCOUNT_EMAIL_DOMAIN, active_service_account

    ref = service_account_of(app)
    if ref is None:
        return SERVICE_ACCOUNT_CHANGED
    users = users_repo()
    bound = users.get_by_id(ref) or users.get_by_email(f"{ref.lower()}@{SERVICE_ACCOUNT_EMAIL_DOMAIN}")
    if bound is None or bound["id"] != granted_account_id:
        return SERVICE_ACCOUNT_CHANGED
    if active_service_account(granted_account_id) is None:
        return SERVICE_ACCOUNT_INACTIVE
    return None


def grant_job(*, actor: Any, actor_user_id: str, artifact_id: str, app_slug: str, job_name: str) -> dict[str, Any]:
    from src.data_apps.identity import service_account_of
    from src.repositories import data_app_jobs_repo, data_apps_repo, workflow_job_grants_repo
    from src.service_accounts import active_service_account

    _require_instance_admin(actor, artifact_id)
    app = data_apps_repo().get_by_slug(app_slug)
    if app is None:
        raise GrantRefused(f"no app {app_slug!r}")
    if data_app_jobs_repo().get_job(app["id"], job_name) is None:
        raise GrantRefused(f"the app {app_slug!r} declares no job {job_name!r}")
    schedule = _own_schedule(app["id"], job_name)
    if schedule is not None:
        raise GrantRefused(
            f"the job {job_name!r} still starts on its own schedule ({schedule}); set its schedule to manual in "
            "agnes-config/jobs.json and deploy the app, so only this workflow starts it"
        )
    ref = service_account_of(app)
    account = active_service_account(ref) if ref else None
    if account is None:
        raise GrantRefused("the app has to be bound to an active service account")
    workflow_job_grants_repo().put(
        artifact_id=artifact_id,
        app_id=app["id"],
        job_name=job_name,
        service_account_id=account["id"],
        granted_by=actor_user_id,
    )
    grant = job_grant(artifact_id)
    assert grant is not None
    return grant


def revoke_job(*, actor: Any, artifact_id: str) -> bool:
    from src.repositories import workflow_job_grants_repo

    _require_instance_admin(actor, artifact_id)
    return workflow_job_grants_repo().delete(artifact_id)


def _require_instance_admin(actor: Any, artifact_id: str) -> None:
    from src.repositories import workflows_repo
    from src.workflows import exposure

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise WorkflowError("no such workflow")
    if not exposure.is_instance_workflow(workflow):
        raise GrantRefused("only an instance workflow is granted a job")
    if not exposure.is_instance_admin(actor):
        raise NotEligible("only an admin operates an instance workflow")
