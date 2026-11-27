from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from src.repositories.workflow_engine_pg import digest_of as payload_digest
from src.workflows import contracts as contract_registry
from src.workflows.actions.common import (
    build_plan,
    remaining_seconds,
    rendered_input,
    require_switch,
    validate_input,
)
from src.workflows.actions.errors import ActionBlocked, ActionRefused
from src.workflows.engine.executors import (
    AsyncObservation,
    AttemptRef,
    AuthorityVerdict,
    EffectPlan,
    SendResult,
    StepContext,
)
from src.workflows.engine.recovery import Irreconcilable, NothingSent, Recovered
from src.workflows.fence import LeaseLost

OBSERVE_POLL_S = 15
JOB_NOT_FOUND = "job_not_found"
APP_NOT_RUNNABLE = "app_not_runnable"
JOB_ALREADY_RUNNING = "job_already_running"
RUNNER_UNAVAILABLE = "runner_unavailable"
RUN_TIME_LIMIT = "run_time_limit"
JOB_LINK_IRRECONCILABLE = "job_link_irreconcilable"
FEATURE_DISABLED = "feature_disabled"
JOB_PARAMS_CHANGED = "job_params_changed"
JOB_PARAMS_INVALID = "job_params_invalid"
LINK_LOOKUP_FAILED = "link_lookup_failed"
START_CHECK_FAILED = "start_check_failed"
_FINISHED_CODES = {"failed": "job_failed", "timed_out": "job_timed_out", "lost": "job_lost"}


def _links() -> Any:
    from src.repositories import workflow_job_links_repo

    return workflow_job_links_repo()


def _jobs() -> Any:
    from src.repositories import data_app_jobs_repo

    return data_app_jobs_repo()


def _content(rendered: Mapping[str, Any]) -> dict[str, Any]:
    contract = contract_registry.REGISTRY[contract_registry.APP_JOB_CONTRACT]
    checked = validate_input(contract, rendered, limits={"app": 100, "job": 41})
    content: dict[str, Any] = {"app": str(checked["app"]), "job": str(checked["job"])}
    if "params" in checked:
        content["params"] = dict(checked["params"])
    return content


def _checked_params(content: dict[str, Any], job: Mapping[str, Any]) -> dict[str, Any]:
    from src.workflows.param_schema import check_values

    values, problems = check_values(job.get("params"), content.get("params"))
    if values is None:
        raise ActionRefused(
            f"the params do not fit job {content['job']!r}: {'; '.join(problems)}", code=JOB_PARAMS_INVALID
        )
    if "params" in content:
        content["params"] = values
    return content


def _refusal(code: str, app: dict[str, Any] | None, slug: str, job_name: str, artifact_id: str) -> ActionRefused:
    from src.workflows import job_grants

    granted = (
        job_grants.granted_label(job_grants.job_grant(artifact_id)) if code == job_grants.JOB_NOT_GRANTED else None
    )
    message = job_grants.refusal_message(code, app=job_grants.app_label(app, slug), job=job_name, granted=granted)
    return ActionRefused(message, code=code)


def _app_and_job(
    slug: str, job_name: str, artifact_id: str, *, running: bool = True
) -> tuple[dict[str, Any], dict[str, Any]]:
    from app.services.data_app_jobs import schedulable
    from src.repositories import data_apps_repo

    app = data_apps_repo().get_by_slug(slug)
    if app is None:
        raise _refusal(APP_NOT_RUNNABLE, None, slug, job_name, artifact_id)
    if running and not schedulable(app):
        raise _refusal(APP_NOT_RUNNABLE, app, slug, job_name, artifact_id)
    job = _jobs().get_job(app["id"], job_name)
    if job is None:
        raise _refusal(JOB_NOT_FOUND, app, slug, job_name, artifact_id)
    return app, job


def _check_start(ctx: StepContext, app: dict[str, Any], job_name: str) -> None:
    from src.workflows.job_grants import check_job_start

    refusal = check_job_start(ctx.artifact_id, str(app["id"]), job_name)
    if refusal is not None:
        raise _refusal(refusal, app, str(app["slug"]), job_name, ctx.artifact_id)


def _plan_for(ctx: StepContext, content: Mapping[str, Any]) -> EffectPlan:
    contract = contract_registry.REGISTRY[contract_registry.APP_JOB_CONTRACT]
    return build_plan(ctx, contract, content=content, destination={})


def fresh_plan(ctx: StepContext) -> EffectPlan:
    require_switch()
    content = _content(rendered_input(ctx))
    app, job = _app_and_job(content["app"], content["job"], ctx.artifact_id, running=not ctx.dry_run)
    _check_start(ctx, app, content["job"])
    return _plan_for(ctx, _checked_params(content, job))


def _iso(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, datetime) else None


def job_result(run: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "job_run_id": str(run["id"]),
        "status": str(run["status"]),
        "exit_code": run.get("exit_code"),
        "summary": str(run.get("summary") or ""),
        "started_at": _iso(run.get("started_at")),
        "finished_at": _iso(run.get("finished_at")),
    }


def _linked_run(link: Mapping[str, Any]) -> dict[str, Any] | None:
    run = _jobs().get_run(str(link["app_id"]), str(link["job_name"]), str(link["job_run_id"]))
    return dict(run) if run is not None else None


def _refused(exc: ActionRefused) -> SendResult:
    return SendResult("rejected", error=exc.message, permanent=True, error_code=exc.code)


class AppRunJob:
    def plan(self, ctx: StepContext) -> EffectPlan:
        try:
            link = _links().get(ctx.root_run_id, ctx.invocation_key)
            if link is None:
                return fresh_plan(ctx)
            content = _content(rendered_input(ctx))
            if (content["app"], content["job"]) != (str(link["app_slug"]), str(link["job_name"])):
                raise ActionRefused(
                    f"this step already started job {link['job_name']!r} of app {link['app_slug']!r}",
                    code=JOB_PARAMS_CHANGED,
                )
            return _plan_for(ctx, content)
        except (ActionRefused, LeaseLost):
            raise
        except Exception as exc:
            raise ActionBlocked("the job's start could not be checked; trying again", code=START_CHECK_FAILED) from exc

    def authorize(self, plan: EffectPlan, ctx: StepContext) -> Any:
        from src.workflows import rights
        from src.workflows.actions.common import authorize_resources

        if _links().get(ctx.root_run_id, ctx.invocation_key) is not None:
            if not rights.user_is_active(ctx.owner_user_id):
                return AuthorityVerdict(False, "the workflow's owner is not an active account")
            return AuthorityVerdict(True, credential_subject_user_id=ctx.owner_user_id)
        return authorize_resources(plan, ctx, connection=None, resources=())

    def simulate(self, ctx: StepContext, plan: EffectPlan) -> Mapping[str, Any]:
        return {
            "job_run_id": f"sim-{payload_digest(plan.payload)[7:23]}",
            "status": "succeeded",
            "exit_code": None,
            "summary": "",
            "started_at": None,
            "finished_at": None,
        }

    def send(self, ctx: StepContext, plan: EffectPlan, attempt: AttemptRef) -> SendResult:
        try:
            existing = _links().get(ctx.root_run_id, ctx.invocation_key)
        except Exception as exc:
            raise ActionBlocked("the step key could not be looked up; trying again", code=LINK_LOOKUP_FAILED) from exc
        if existing is not None:
            return self._accepted(str(existing["job_run_id"]))
        try:
            fresh = fresh_plan(ctx)
            if payload_digest(fresh.payload) != payload_digest(plan.payload):
                raise ActionRefused("the job changed between planning and starting", code=JOB_PARAMS_CHANGED)
            app, job = _app_and_job(
                str(plan.payload["input"]["app"]), str(plan.payload["input"]["job"]), ctx.artifact_id
            )
            params = _checked_params(dict(fresh.payload["input"]), job).get("params") or {}
            remaining = remaining_seconds(ctx)
            if remaining is not None and remaining <= 0:
                raise ActionRefused("the run has no time left to start the job", code=RUN_TIME_LIMIT)
            return self._start(ctx, app, job, remaining, dict(params))
        except (ActionBlocked, LeaseLost):
            raise
        except ActionRefused as exc:
            return _refused(exc)
        except Exception as exc:
            raise ActionBlocked("the job's start could not be checked; trying again", code=START_CHECK_FAILED) from exc

    def _start(
        self,
        ctx: StepContext,
        app: dict[str, Any],
        job: dict[str, Any],
        remaining: int | None,
        params: dict[str, Any],
    ) -> SendResult:
        import uuid

        from app.services import data_app_jobs as jobs_service
        from src.data_apps.jobs import INSTANCE_WORKFLOW_TRIGGER_PREFIX, WORKFLOW_TRIGGER_PREFIX
        from src.data_apps.runner_client import RunnerUnavailable
        from src.repositories import workflow_job_grants_repo
        from src.repositories.workflow_job_links_pg import LinkExists, insert_link_in
        from src.workflows.fence import assert_fence
        from src.workflows.exposure import is_instance_owner
        from src.workflows.locks import lock_workflow

        if not jobs_service.starts_allowed():
            raise ActionRefused("app jobs are switched off", code=FEATURE_DISABLED)
        run_id = uuid.uuid4().hex
        triggered_by = (
            f"{INSTANCE_WORKFLOW_TRIGGER_PREFIX}{ctx.owner_user_id}:{ctx.root_run_id}"
            if ctx.mode == "live" and is_instance_owner(ctx.owner_user_id)
            else f"{WORKFLOW_TRIGGER_PREFIX}{ctx.root_run_id}"
        )

        def link_first(conn: Any) -> None:
            assert_fence(conn, ctx.fence)
            lock_workflow(conn, ctx.artifact_id)
            if not workflow_job_grants_repo().held_in(conn, ctx.artifact_id, str(app["id"]), str(job["name"])):
                raise _refusal("job_not_granted", app, str(app["slug"]), str(job["name"]), ctx.artifact_id)
            insert_link_in(
                conn,
                root_run_id=ctx.root_run_id,
                invocation_key=ctx.invocation_key,
                job_run_id=run_id,
                artifact_id=ctx.artifact_id,
                app_id=str(app["id"]),
                app_slug=str(app["slug"]),
                job_name=str(job["name"]),
            )

        try:
            jobs_service.start_run(
                app,
                job,
                triggered_by=triggered_by,
                actor_id=ctx.owner_user_id,
                run_id=run_id,
                timeout_s=remaining,
                before_insert=link_first,
                audit_extra={"workflow_run_id": ctx.root_run_id, "workflow_artifact_id": ctx.artifact_id},
                params=params,
            )
        except LinkExists:
            linked = _links().get(ctx.root_run_id, ctx.invocation_key)
            if linked is None:
                raise
            return self._accepted(str(linked["job_run_id"]))
        except (ActionRefused, LeaseLost):
            raise
        except jobs_service.JobRunning:
            raise ActionRefused("the job is already running", code=JOB_ALREADY_RUNNING) from None
        except RunnerUnavailable:
            started = _links().get(ctx.root_run_id, ctx.invocation_key)
            if started is None:
                raise ActionRefused("the apps runner did not answer", code=RUNNER_UNAVAILABLE) from None
            return self._accepted(str(started["job_run_id"]))
        except Exception as exc:
            started = _links().get(ctx.root_run_id, ctx.invocation_key)
            if started is None:
                raise ActionRefused(jobs_service.start_failure(exc), code=_start_code(exc)) from None
            return self._accepted(str(started["job_run_id"]))
        return self._accepted(run_id)

    @staticmethod
    def _accepted(job_run_id: str) -> SendResult:
        output = {"job_run_id": job_run_id, "status": "running"}
        return SendResult("accepted", output=output, provider_ref=job_run_id, response_digest=payload_digest(output))

    def observe(self, ctx: StepContext, plan: EffectPlan) -> AsyncObservation:
        link = _links().get(ctx.root_run_id, ctx.invocation_key)
        if link is None:
            return AsyncObservation(
                "failed", error="the step's job run link is missing", error_code=JOB_LINK_IRRECONCILABLE
            )
        run = _linked_run(link)
        if run is not None and run["status"] == "running":
            from app.services.data_app_jobs import settle_run

            settle_run(str(run["id"]))
            run = _linked_run(link)
        if run is None:
            return AsyncObservation(
                "failed",
                error=f"the job run {link['job_run_id']} no longer exists",
                error_code=JOB_LINK_IRRECONCILABLE,
            )
        if run["status"] == "running":
            return AsyncObservation(
                "pending",
                resume_at=datetime.now(UTC) + timedelta(seconds=OBSERVE_POLL_S),
                detail={"job_run_id": run["id"], "status": "running"},
            )
        _links().settle(ctx.root_run_id, ctx.invocation_key)
        if run["status"] == "succeeded":
            return AsyncObservation("done", output=job_result(run))
        code = _FINISHED_CODES.get(str(run["status"]), "job_failed")
        detail = f"job run {run['id']} ended {run['status']} (exit code {run.get('exit_code')})"
        summary = str(run.get("summary") or "")
        return AsyncObservation("failed", error=f"{detail}: {summary}" if summary else detail, error_code=code)

    def cancel(self, ctx: StepContext) -> bool:
        from app.services.data_app_jobs import stop_run

        link = _links().get(ctx.root_run_id, ctx.invocation_key)
        if link is None:
            return True
        stopped = stop_run(str(link["job_run_id"]))
        if stopped:
            _links().settle(ctx.root_run_id, ctx.invocation_key)
        return stopped

    def confirm_stopped(self, ctx: StepContext) -> bool:
        link = _links().get(ctx.root_run_id, ctx.invocation_key)
        if link is None:
            return True
        run = _linked_run(link)
        return run is None or run["status"] != "running"

    def recover(self, root_run_id: str, invocation_key: str) -> Recovered | NothingSent | Irreconcilable:
        link = _links().get(root_run_id, invocation_key)
        if link is None:
            return NothingSent()
        if _linked_run(link) is None:
            return Irreconcilable(f"the job run {link['job_run_id']} no longer exists", JOB_LINK_IRRECONCILABLE)
        return Recovered(str(link["job_run_id"]))


def _start_code(exc: Exception) -> str:
    from app.api.data_apps import OwnerNotFoundError, ServiceAccountUnavailableError
    from app.services.data_app_jobs import JobIdentityChanged, JobIdentityInactive

    if isinstance(exc, ServiceAccountUnavailableError):
        return "service_account_inactive"
    if isinstance(exc, JobIdentityChanged):
        return "job_identity_changed"
    if isinstance(exc, JobIdentityInactive | OwnerNotFoundError):
        return "job_identity_inactive"
    return "job_failed"


def executors() -> dict[str, Any]:
    return {contract_registry.APP_JOB_CONTRACT: AppRunJob()}
