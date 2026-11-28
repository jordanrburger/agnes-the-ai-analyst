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

GRANT_FIX = "An admin grants it on the workflow's Settings tab, under Job grant, or with agnes workflow grant-job."

REFUSAL_MESSAGES = {
    NOT_INSTANCE_WORKFLOW: "{job} did not start: only a service workflow starts a job of an app.",
    JOB_NOT_GRANTED: "{job} did not start: this workflow is not granted it. " + GRANT_FIX,
    JOB_HAS_SCHEDULE: "{job} did not start: it still starts on its own schedule. An admin sets its schedule to "
    "manual in the app's agnes-config/jobs.json and deploys the app.",
    SERVICE_ACCOUNT_CHANGED: "{job} did not start: the app now runs as another service account than the one the "
    "job was granted with. An admin grants the job again on the workflow's Settings tab, under Job grant.",
    SERVICE_ACCOUNT_INACTIVE: "{job} did not start: the service account it runs as is deactivated. An admin "
    "activates the account again, or binds the app to an active one and grants the job again.",
    JOB_NOT_FOUND: "{job} did not start: the app no longer declares it. An admin deploys the app with the job in "
    "its agnes-config/jobs.json, or grants another job.",
    APP_NOT_RUNNABLE: "{job} did not start: the app is not deployed and running. An admin deploys or starts the app.",
    JOB_PARAMS_INVALID: "{job} did not start: the step's params do not fit the params the job declares in its "
    "jobs.json. An admin fixes the step or the app.",
}
GRANTED_OTHER = (
    "{job} did not start: this workflow is granted {granted} instead. An admin grants {job_name} on the workflow's "
    "Settings tab, under Job grant, or activates a version that starts the granted job."
)


def job_label(app: str | None, job: str | None) -> str:
    if app and job:
        return f"Job {job} of {app}"
    return f"Job {job}" if job else "The job"


def refusal_message(code: str, *, app: str | None = None, job: str | None = None, granted: str | None = None) -> str:
    if code == JOB_NOT_GRANTED and granted:
        return GRANTED_OTHER.format(job=job_label(app, job), granted=granted, job_name=job or "the job")
    sentence = REFUSAL_MESSAGES.get(code)
    return sentence.format(job=job_label(app, job)) if sentence else f"{job_label(app, job)} did not start ({code})."


def app_label(app: dict[str, Any] | None, fallback: str | None = None) -> str | None:
    if app is None:
        return fallback
    return str(app.get("name") or "").strip() or str(app.get("slug") or "") or fallback


def granted_label(grant: dict[str, Any] | None) -> str | None:
    from src.repositories import data_apps_repo

    if grant is None:
        return None
    app = data_apps_repo().get(str(grant["app_id"]))
    return f"{grant['job_name']} of {app_label(app, str(grant.get('app_slug') or ''))}"


class GrantRefused(WorkflowError):
    code = "job_grant_refused"


def job_grant(artifact_id: str) -> dict[str, Any] | None:
    from src.repositories import workflow_job_grants_repo

    return workflow_job_grants_repo().get(artifact_id)


def check_job_start(artifact_id: str, app_id: str, job_name: str, *, grant: dict[str, Any] | None = None) -> str | None:
    from src.repositories import data_apps_repo, workflows_repo
    from src.workflows import exposure

    if not exposure.is_instance_workflow(workflows_repo().get(artifact_id)):
        return NOT_INSTANCE_WORKFLOW
    held = grant if grant is not None else job_grant(artifact_id)
    if held is None or held["app_id"] != app_id or held["job_name"] != job_name:
        return JOB_NOT_GRANTED
    if _own_schedule(app_id, job_name) is not None:
        return JOB_HAS_SCHEDULE
    return _account_problem(data_apps_repo().get(app_id), held["service_account_id"])


def start_refusal(artifact_id: str, definition: dict[str, Any]) -> tuple[str, str] | None:
    from src.workflows import contracts as contract_registry
    from src.workflows import definition_view as view

    steps = [
        call_input or {}
        for _name, contract, call_input in view.call_steps(definition)
        if contract == contract_registry.APP_JOB_CONTRACT
    ]
    if not steps:
        return None
    named = [
        (view.resolve_value(definition, call_input.get("app")), view.resolve_value(definition, call_input.get("job")))
        for call_input in steps
    ]
    wanted = next(((app, job) for app, job in named if isinstance(app, str) and isinstance(job, str)), (None, None))
    grant = job_grant(artifact_id)

    def refused(code: str, app: str | None, job: str | None) -> tuple[str, str]:
        from src.repositories import data_apps_repo

        row = data_apps_repo().get_by_slug(app) if app else None
        other = granted_label(grant) if code == JOB_NOT_GRANTED else None
        return code, refusal_message(code, app=app_label(row, app), job=job, granted=other)

    if grant is None:
        return refused(JOB_NOT_GRANTED, *wanted)
    for app, job in named:
        if isinstance(app, str) and isinstance(job, str) and (app, job) != (grant["app_slug"], grant["job_name"]):
            return refused(JOB_NOT_GRANTED, app, job)
    from app.services.data_app_jobs import schedulable
    from src.repositories import data_app_jobs_repo, data_apps_repo

    granted_app, granted_job = str(grant["app_slug"]), str(grant["job_name"])
    app_row = data_apps_repo().get(grant["app_id"])
    if app_row is None or not schedulable(app_row):
        return refused(APP_NOT_RUNNABLE, granted_app, granted_job)
    job = data_app_jobs_repo().get_job(grant["app_id"], grant["job_name"])
    if job is None:
        return refused(JOB_NOT_FOUND, granted_app, granted_job)
    from src.workflows.param_schema import literal_problems

    if any(literal_problems(job.get("params"), call_input.get("params")) for call_input in steps):
        return refused(JOB_PARAMS_INVALID, granted_app, granted_job)
    code = check_job_start(artifact_id, grant["app_id"], grant["job_name"])
    return refused(code, granted_app, granted_job) if code is not None else None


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


def prepare_grant(*, actor: Any, artifact_id: str, app_slug: str, job_name: str) -> dict[str, Any]:
    from src.data_apps.identity import service_account_of
    from src.repositories import data_app_jobs_repo, data_apps_repo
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
    return {
        "artifact_id": artifact_id,
        "app_id": app["id"],
        "app_slug": app["slug"],
        "job_name": job_name,
        "service_account_id": account["id"],
    }


def write_grant_in(conn: Any, grant: dict[str, Any], granted_by: str) -> None:
    from src.repositories import workflow_job_grants_repo

    workflow_job_grants_repo().put_in(
        conn,
        artifact_id=grant["artifact_id"],
        app_id=grant["app_id"],
        job_name=grant["job_name"],
        service_account_id=grant["service_account_id"],
        granted_by=granted_by,
    )


def grant_job(*, actor: Any, actor_user_id: str, artifact_id: str, app_slug: str, job_name: str) -> dict[str, Any]:
    from src.repositories import workflow_job_grants_repo

    prepared = prepare_grant(actor=actor, artifact_id=artifact_id, app_slug=app_slug, job_name=job_name)
    workflow_job_grants_repo().put(
        artifact_id=artifact_id,
        app_id=prepared["app_id"],
        job_name=job_name,
        service_account_id=prepared["service_account_id"],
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
        raise GrantRefused("only a service workflow is granted a job")
    if not exposure.is_instance_admin(actor):
        raise NotEligible("only an admin operates a service workflow")
