from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Collection, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from src.audit_helpers import log_safe
from src.data_apps import jobs as grammar
from src.data_apps.deployments import LOG_TAIL_MAX_BYTES, cap_log_tail
from src.data_apps.git_repos import blob_size, read_blob
from src.data_apps.identity import data_identity_of, service_account_of
from src.data_apps.runner_client import RunnerError, RunnerUnavailable, plain_text_line, up_timeout
from src.data_apps.spec import build_job_spec, job_config_dir, job_container_name
from src.repositories import (
    RequiresPostgresBackend,
    access_token_repo,
    data_app_jobs_repo,
    data_apps_repo,
    use_pg,
    users_repo,
)
from src.scheduler import describe_schedule, is_table_due, next_due_at

logger = logging.getLogger(__name__)

JOB_KIND = "data-app-jobs-due"
SCHEDULED_STATES = frozenset({"running", "sleeping", "deploying"})
CREDENTIAL_MARGIN_S = 600
DEADLINE_GRACE_S = 120
START_GRACE_MARGIN_S = 60
LOST_SUMMARY = "The job's container was gone before the run finished."
NEVER_STARTED_SUMMARY = "The job's container never started."
TRASHED_SUMMARY = "The app was moved to trash while the job was running."


class JobRunning(Exception):
    pass


class JobIdentityInactive(Exception):
    pass


class DraftOwnerIsServiceAccount(Exception):
    pass


class JobIdentityChanged(Exception):
    pass


def _data_dir() -> str:
    return os.environ.get("DATA_DIR", "/data")


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def jobs_supported(row: dict) -> bool:
    return not row.get("is_draft") and row.get("repo_mode") == "internal"


def schedulable(row: dict) -> bool:
    return (
        jobs_supported(row)
        and row.get("trashed_at") is None
        and bool(row.get("deployed_sha"))
        and row.get("state") in SCHEDULED_STATES
    )


def _draft_source(row: dict) -> tuple[str, str] | None:
    from src.data_apps.git_repos import resolve_ref

    if not (row.get("is_draft") and row.get("parent_app_id") and row.get("repo_mode") == "internal"):
        return None
    parent = data_apps_repo().get(row["parent_app_id"])
    if parent is None:
        return None
    head = resolve_ref(parent["slug"], f"refs/heads/{row.get('draft_branch') or ''}")
    return (parent["slug"], head) if head else None


def repo_slug_of(row: dict) -> str:
    if row.get("is_draft") and row.get("parent_app_id"):
        parent = data_apps_repo().get(row["parent_app_id"])
        if parent is not None:
            return parent["slug"]
    return row["slug"]


def draft_startable(row: dict) -> bool:
    return bool(row.get("is_draft")) and row.get("trashed_at") is None


def starts_allowed() -> bool:
    from app.instance_config import feature_enabled

    return grammar.jobs_enabled() and feature_enabled(
        "data_apps", "enabled", env_var="AGNES_DATA_APPS_ENABLED", default=False
    )


def apply_on_deploy(row: dict, *, dev_mode: bool, sha: str, deployment_id: str | None, actor_id: str) -> dict[str, Any]:
    if row.get("repo_mode") == "external":
        return {"status": "skipped", "reason": "external_repo"}
    if dev_mode or not jobs_supported(row):
        return {"status": "skipped", "reason": "draft"}
    try:
        return apply_jobs_file(row, sha, deployment_id=deployment_id, actor_id=actor_id)
    except Exception:
        logger.warning("apply_jobs_file failed for %s", row.get("slug"), exc_info=True)
        return {"status": "error", "error": "internal_error"}


def apply_jobs_file(row: dict, sha: str, *, deployment_id: str | None, actor_id: str) -> dict[str, Any]:
    outcome, jobs = _read_jobs_file(row["slug"], sha)
    try:
        repo = data_app_jobs_repo()
    except RequiresPostgresBackend as exc:
        if outcome["status"] == "skipped":
            return outcome
        return {"status": "error", "error": "requires_postgres_backend", "detail": {"feature": exc.feature}}
    changes = repo.replace_jobs(row["id"], [job.as_dict() for job in jobs], deployment_id=deployment_id, sha=sha)
    if changes["removed"]:
        report_job_problems([row["id"]])
    if outcome["status"] == "skipped" and not changes["removed"]:
        return outcome
    names = [job.name for job in jobs]
    log_safe(
        user_id=actor_id,
        action="data_app.jobs_apply",
        resource=f"data_app:{row['slug']}",
        params={
            "status": outcome["status"],
            "error": outcome.get("error"),
            "jobs": names,
            "deployment_id": deployment_id,
            **{key: len(value) for key, value in changes.items()},
        },
    )
    return {**outcome, "jobs": names, **changes, "enabled": grammar.jobs_enabled()}


def _read_jobs_file(slug: str, sha: str) -> tuple[dict[str, Any], list[grammar.JobSpec]]:
    size = blob_size(slug, sha, grammar.JOBS_FILE)
    if size is None:
        return {"status": "skipped", "reason": "no_file"}, []
    if size > grammar.JOBS_FILE_MAX_BYTES:
        detail = {"size_bytes": size, "max_bytes": grammar.JOBS_FILE_MAX_BYTES}
        return {"status": "error", "error": "jobs_file_too_large", "detail": detail}, []
    raw = read_blob(slug, sha, grammar.JOBS_FILE, max_bytes=grammar.JOBS_FILE_MAX_BYTES)
    if raw is None:
        return {"status": "error", "error": "jobs_file_unreadable", "detail": {}}, []
    try:
        return {"status": "applied"}, grammar.parse_jobs_file(raw)
    except grammar.JobsFileError as exc:
        return {"status": "error", "error": exc.code, "detail": exc.detail}, []


def start_run(
    row: dict,
    job: dict,
    *,
    triggered_by: str,
    actor_id: str | None,
    run_id: str | None = None,
    timeout_s: int | None = None,
    before_insert: Any = None,
    audit_extra: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    from app.api import data_apps as api
    from src.workflows.param_schema import file_text

    repo = data_app_jobs_repo()
    values = dict(params or {})
    audit_extra = {**(audit_extra or {}), "param_names": sorted(values)}
    slug = row["slug"]
    run_id = run_id or uuid.uuid4().hex
    limit = int(job["timeout_s"]) if timeout_s is None else min(int(timeout_s), int(job["timeout_s"]))
    if row.get("is_draft"):
        audit_extra = {**(audit_extra or {}), "draft": True}
    run = repo.start_run(
        run_id=run_id,
        app_id=row["id"],
        app_slug=slug,
        job_name=job["name"],
        deployment_id=job.get("deployment_id"),
        sha=job["sha"],
        triggered_by=triggered_by,
        container_name=job_container_name(slug, run_id),
        timeout_s=limit,
        keep=grammar.RUNS_KEEP,
        params=values,
        before_insert=before_insert,
    )
    if run is None:
        raise JobRunning(job["name"])
    credentials: list[str] = []
    sending = False
    try:
        identity = _runtime_identity(row)
        if not bool(identity.get("active", True)):
            raise JobIdentityInactive(str(identity["id"]))
        lifetime = timedelta(seconds=limit + CREDENTIAL_MARGIN_S)
        credentials, config_json = mint_job_credentials(row, identity, run_id=run_id, lifetime=lifetime)
        repo.set_credentials(run_id, credentials)
        _require_same_identity(row, identity, job_token_scopes(row, identity))
        spec = build_job_spec(
            row,
            {**job, "timeout_s": limit},
            run_id=run_id,
            defaults=api._effective_config(),
            data_dir=_data_dir(),
            params=values,
        )
        sending = True
        api._runner().job_up(slug, run_id, spec, config_json, file_text(values))
    except RunnerUnavailable:
        if not sending:
            _abandon(run, credentials, RunnerUnavailable("the apps runner did not answer"))
            _audit_start(row, job, run_id, triggered_by, actor_id, outcome="failed", extra=audit_extra)
            report_job_problems([row["id"]], ended={run_id})
            raise
        logger.warning("job run %s: the runner did not confirm the start; the reaper settles it", run_id)
        _audit_start(row, job, run_id, triggered_by, actor_id, outcome="start_unconfirmed", extra=audit_extra)
        return {**run, "credential_ids": credentials}
    except Exception as exc:
        _abandon(run, credentials, exc)
        _audit_start(row, job, run_id, triggered_by, actor_id, outcome="failed", extra=audit_extra)
        report_job_problems([row["id"]], ended={run_id})
        raise
    _audit_start(row, job, run_id, triggered_by, actor_id, outcome="started", extra=audit_extra)
    return {**run, "started_at": _mark_started(repo, run), "credential_ids": credentials}


def _mark_started(repo: Any, run: dict) -> Any:
    try:
        return repo.mark_started(run["id"]) or run["started_at"]
    except Exception:
        logger.warning("could not record when job run %s started; its insert time stands", run["id"], exc_info=True)
        return run["started_at"]


def _runtime_identity(row: dict) -> dict:
    from app.api import data_apps as api

    if not row.get("is_draft"):
        return api._runtime_identity(row)
    owner = users_repo().get_by_id(row["owner_user_id"])
    if not owner:
        raise api.OwnerNotFoundError(row["owner_user_id"])
    from src.service_accounts import is_service_account

    if is_service_account(owner):
        raise DraftOwnerIsServiceAccount(row["slug"])
    return owner


def _require_same_identity(row: dict, identity: dict, minted: list[str]) -> None:
    fresh = data_apps_repo().get(row["id"])
    if fresh is None or not (draft_startable(fresh) if row.get("is_draft") else schedulable(fresh)):
        raise JobIdentityChanged(row["slug"])
    current = _runtime_identity(fresh)
    if str(current["id"]) != str(identity["id"]) or not bool(current.get("active", True)):
        raise JobIdentityChanged(row["slug"])
    if job_token_scopes(fresh, current) != minted:
        raise JobIdentityChanged(row["slug"])


def job_token_scopes(row: dict, identity: dict) -> list[str]:
    from app.auth.token_scopes import SERVER_MINTED_SCOPES, data_app_scope

    from src.service_accounts import is_service_account

    bound = service_account_of(row) is not None and is_service_account(identity)
    granted = identity.get("job_scopes") if bound else None
    if isinstance(granted, str):
        granted = json.loads(granted)
    allowed = sorted(str(scope) for scope in granted or [] if scope in SERVER_MINTED_SCOPES)
    return [data_app_scope(row["slug"]), *allowed]


def _mint_job_token(row: dict, identity: dict, *, run_id: str, lifetime: timedelta) -> tuple[str, str]:
    import hashlib

    from app.auth.jwt import create_access_token
    from app.auth.pat_resolver import DATA_APP_SERVICE_SCOPE_PREFIX, JOB_RUN_CLAIM, TOKEN_SCOPES_CLAIM

    slug = row["slug"]
    scopes = job_token_scopes(row, identity)
    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=identity["id"],
        email=identity["email"],
        token_id=token_id,
        typ="pat",
        expires_delta=lifetime,
        extra_claims={
            "scope": f"{DATA_APP_SERVICE_SCOPE_PREFIX}{slug}",
            TOKEN_SCOPES_CLAIM: scopes,
            JOB_RUN_CLAIM: run_id,
        },
    )
    access_token_repo().create(
        id=token_id,
        user_id=identity["id"],
        name=f"data-app-job:{slug}",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        expires_at=datetime.now(UTC) + lifetime,
        surface="stack",
        token_scopes=scopes,
    )
    return token_id, jwt_token


def mint_job_credentials(row: dict, identity: dict, *, run_id: str, lifetime: timedelta) -> tuple[list[str], dict]:
    from app.api import data_apps as api
    from app.auth.data_app_viewer import derive_viewer_secret
    from src.data_apps.spec import AGNES_INTERNAL_URL, build_config_json

    slug = row["slug"]
    token_id, jwt_token = _mint_job_token(row, identity, run_id=run_id, lifetime=lifetime)
    credentials = [token_id]
    try:
        repo_slug = repo_slug_of(row)
        git_token_id, git_token = api._mint_container_git_token(
            repo_slug, slug, identity, lifetime=lifetime, name=f"data-app-git:{slug} (job {run_id})"
        )
        credentials.append(git_token_id)
        config_json = build_config_json(
            row,
            secrets=api._decrypt_secrets(row),
            clone_url=f"{AGNES_INTERNAL_URL}/data-apps.git/{repo_slug}",
            clone_token=git_token,
            service_token=jwt_token,
            viewer_secret=derive_viewer_secret(slug, token_id),
        )
    except Exception:
        _delete_credentials(credentials)
        raise
    return credentials, config_json


def start_failure(exc: Exception) -> str:
    from app.api.data_apps import OwnerNotFoundError, ServiceAccountUnavailableError

    if isinstance(exc, ServiceAccountUnavailableError):
        return "The service account this app runs as is deactivated or gone."
    if isinstance(exc, JobIdentityChanged):
        return (
            "The app, the identity it runs as or its job rights changed while the job was starting; it did not start."
        )
    if isinstance(exc, JobIdentityInactive):
        return "The app's owner is deactivated, so the job has no one to run as."
    if isinstance(exc, OwnerNotFoundError):
        return "The app's owner no longer exists, so the job has no one to run as."
    if isinstance(exc, RunnerUnavailable):
        return "The job could not start: the apps runner did not answer."
    detail = exc.detail if isinstance(exc, RunnerError) else exc
    return plain_text_line(f"The job could not start: {detail}", grammar.SUMMARY_MAX_CHARS)


def _abandon(run: dict, credentials: list[str], exc: Exception) -> None:
    from app.api import data_apps as api

    _delete_credentials(credentials)
    data_app_jobs_repo().finish_run(
        run["id"], status=grammar.FAILED, exit_code=None, summary=start_failure(exc), log_tail=""
    )
    if isinstance(exc, RunnerError):
        _remove(api._runner(), run)


def _audit_start(
    row: dict,
    job: dict,
    run_id: str,
    triggered_by: str,
    actor_id: str | None,
    *,
    outcome: str,
    extra: dict[str, Any] | None = None,
) -> None:
    log_safe(
        user_id=actor_id,
        action="data_app.job_run",
        resource=f"data_app:{row['slug']}",
        params={
            "job": job["name"],
            "run_id": run_id,
            "triggered_by": triggered_by,
            "deployment_id": job.get("deployment_id"),
            "sha": job.get("sha") or "",
            "data_identity": "service_account" if service_account_of(row) else data_identity_of(row),
            "service_account_id": service_account_of(row),
            "outcome": outcome,
            **(extra or {}),
        },
    )


def _delete_credentials(credential_ids: list[str] | None) -> bool:
    deleted = True
    for token_id in credential_ids or []:
        try:
            access_token_repo().delete(str(token_id))
        except Exception:
            deleted = False
            logger.warning("could not delete job credential %s", token_id, exc_info=True)
    return deleted


def _remove(runner: Any, run: dict) -> bool:
    try:
        runner.job_rm(run["app_slug"], run["id"], job_config_dir(_data_dir(), run["id"]))
    except (RunnerUnavailable, RunnerError):
        logger.warning("could not remove the container of job run %s; the next sweep retries", run["id"])
        return False
    return True


def _finish(repo: Any, run: dict, status: str, exit_code: int | None, log: str, summary: str) -> bool:
    if not _delete_credentials(run.get("credential_ids")):
        return False
    repo.finish_run(
        run["id"],
        status=status,
        exit_code=exit_code,
        summary=summary[: grammar.SUMMARY_MAX_CHARS],
        log_tail=cap_log_tail(log),
    )
    return True


def _collect(runner: Any, repo: Any, run: dict, outcome: str, exit_code: int | None) -> bool:
    log = runner.job_logs(run["app_slug"], run["id"], LOG_TAIL_MAX_BYTES)
    fallback = NEVER_STARTED_SUMMARY if exit_code is None and outcome == grammar.FAILED else ""
    if not _finish(repo, run, outcome, exit_code, log, grammar.summary_of(log) or fallback):
        return False
    _remove(runner, run)
    return True


def _reap_one(runner: Any, repo: Any, run: dict, now: datetime) -> str | None:
    slug, run_id = run["app_slug"], run["id"]
    started = _aware(run["started_at"])
    status = runner.job_status(slug, run_id)
    container = status.get("container")
    if container == "absent":
        if now < started + timedelta(seconds=up_timeout() + START_GRACE_MARGIN_S):
            return None
        if not _finish(repo, run, grammar.LOST, None, "", LOST_SUMMARY):
            return None
        _remove(runner, run)
        return "lost"
    if container == "running":
        if now < started + timedelta(seconds=int(run["timeout_s"]) + DEADLINE_GRACE_S):
            return None
        runner.job_stop(slug, run_id)
        stopped = runner.job_status(slug, run_id).get("exit_code")
        return "timed_out" if _collect(runner, repo, run, grammar.TIMED_OUT, stopped) else None
    exit_code = status.get("exit_code")
    outcome = grammar.outcome_of(exit_code) if exit_code is not None else grammar.FAILED
    if not _collect(runner, repo, run, outcome, exit_code):
        return None
    return "timed_out" if outcome == grammar.TIMED_OUT else "finished"


def _full_run(repo: Any, run_id: str) -> dict | None:
    found = repo.get_run_by_id(run_id)
    return repo.get_run(found["app_id"], found["job_name"], run_id) if found else None


def settle_run(run_id: str) -> None:
    from app.api import data_apps as api

    repo = data_app_jobs_repo()
    run = _full_run(repo, run_id)
    if run is None or run["status"] != grammar.RUNNING:
        return
    try:
        outcome = _reap_one(api._runner(), repo, run, datetime.now(UTC))
        if outcome is not None:
            report_job_problems([str(run["app_id"])], ended={str(run_id)})
    except (RunnerUnavailable, RunnerError):
        logger.info("job run %s: the runner did not answer; the next check settles it", run_id)


def stop_run(run_id: str) -> bool:
    from app.api import data_apps as api

    repo = data_app_jobs_repo()
    run = _full_run(repo, run_id)
    if run is None or run["status"] != grammar.RUNNING:
        return True
    runner = api._runner()
    try:
        runner.job_stop(run["app_slug"], run_id)
        status = runner.job_status(run["app_slug"], run_id)
        if status.get("container") == "absent":
            finished = _finish(repo, run, grammar.TIMED_OUT, None, "", "stopped when its workflow run ended")
            _remove(runner, run)
            return finished
        return _collect(runner, repo, run, grammar.TIMED_OUT, status.get("exit_code"))
    except (RunnerUnavailable, RunnerError):
        logger.warning("job run %s: the runner did not confirm the stop", run_id)
        return False


def _remove_orphans(runner: Any, repo: Any, listed: list[dict]) -> int:
    running = {run["id"] for run in repo.running_runs()}
    removed = 0
    for entry in listed:
        run_id, slug = entry.get("run_id"), entry.get("slug")
        if entry.get("kind") != "job" or not run_id or not slug or run_id in running:
            continue
        try:
            answer = runner.job_rm(slug, run_id, job_config_dir(_data_dir(), run_id))
        except (RunnerUnavailable, RunnerError):
            continue
        removed += 1 if answer.get("status") == "removed" else 0
    return removed


def reap_runs(now: datetime | None = None, touched: dict[str, set[str]] | None = None) -> dict[str, int]:
    from app.api import data_apps as api

    now = now or datetime.now(UTC)
    runner = api._runner()
    repo = data_app_jobs_repo()
    counts = {"finished": 0, "timed_out": 0, "lost": 0, "unreachable": 0, "orphans": 0}
    try:
        listed: list[dict] | None = runner.containers()
    except (RunnerUnavailable, RunnerError):
        listed = None
    for run in repo.running_runs():
        try:
            outcome = _reap_one(runner, repo, run, now)
        except (RunnerUnavailable, RunnerError):
            counts["unreachable"] += 1
            continue
        if outcome is not None:
            counts[outcome] += 1
            if touched is not None:
                touched.setdefault(str(run["app_id"]), set()).add(str(run["id"]))
    if listed is not None:
        counts["orphans"] = _remove_orphans(runner, repo, listed)
    return counts


def start_due_runs(now: datetime | None = None) -> list[str]:
    now = now or datetime.now(UTC)
    repo = data_app_jobs_repo()
    jobs = repo.list_scheduled_jobs()
    if not jobs:
        return []
    last = repo.last_runs(sorted({job["app_id"] for job in jobs}))
    rows: dict[str, dict | None] = {}
    started: list[str] = []
    for job in jobs:
        app_id = job["app_id"]
        if app_id not in rows:
            rows[app_id] = data_apps_repo().get(app_id)
        row = rows[app_id]
        if row is None or not schedulable(row):
            continue
        previous = last.get((app_id, job["name"]))
        if previous is not None and previous["status"] == grammar.RUNNING:
            continue
        anchor = _schedule_anchor(job, previous)
        if not is_table_due(job["schedule"], anchor.isoformat(), now=now):
            continue
        try:
            run = start_run(row, job, triggered_by=grammar.TRIGGER_SCHEDULE, actor_id=None)
        except JobRunning:
            continue
        except Exception:
            logger.warning("data-app-jobs-due: job %s of app %s did not start", job["name"], row["slug"], exc_info=True)
            continue
        started.append(run["id"])
    return started


def run_data_app_jobs_due(payload: dict | None = None) -> dict[str, Any]:
    if not use_pg():
        return {"skipped": "requires_postgres_backend"}
    now = datetime.now(UTC)
    touched: dict[str, set[str]] = {}
    allowed = starts_allowed()
    reaped = reap_runs(now, touched) if allowed or data_app_jobs_repo().running_runs() else {}
    started = len(start_due_runs(now)) if allowed else 0
    waiting = data_app_jobs_repo().runs_ended_since_app_change(
        now - ANNOUNCE_WITHIN, PROBLEM_STATUSES, skip_trigger_prefix=grammar.WORKFLOW_TRIGGER_PREFIX
    )
    retry = {run["id"] for run in waiting}
    report_job_problems(sorted(touched), ended=set().union(*touched.values()), retry=retry)
    quiet = sorted({run["app_id"] for run in waiting} - touched.keys())
    report_job_problems(quiet, retry=retry, waiting_only=True)
    return {"reaped": reaped, "started": started, **({} if allowed else {"switched_off": "data_app_jobs"})}


PROBLEM_STATUSES = frozenset({grammar.FAILED, grammar.TIMED_OUT, grammar.LOST})
ANNOUNCE_WITHIN = timedelta(hours=1)


def problem_source(slug: str) -> str:
    return f"job:{slug}"


def instance_workflow_job_run_ids(run_ids: list[str]) -> set[str]:
    from src.workflows.exposure import instance_ops_on, instance_owner_id

    if not run_ids or not instance_ops_on():
        return set()
    owner = instance_owner_id()
    return data_app_jobs_repo().instance_job_run_ids(run_ids, owner) if owner else set()


def report_job_problems(
    app_ids: list[str], *, ended: Collection[str] = (), retry: Collection[str] = (), waiting_only: bool = False
) -> None:
    for app_id in app_ids:
        try:
            row = data_apps_repo().get(app_id)
            if row is None:
                continue
            _report_app(row, ended, retry=retry, waiting_only=waiting_only)
        except Exception:
            logger.warning("could not report job problems of app %s", app_id, exc_info=True)


def _report_app(
    row: dict, ended: Collection[str] = (), *, retry: Collection[str] = (), waiting_only: bool = False
) -> None:
    from app.services.service_problems import Problem, owes_announcement

    if service_account_of(row) is None:
        if not waiting_only:
            _report(row["slug"], row.get("name") or row["slug"], [])
        return
    repo = data_app_jobs_repo()
    names = {job["name"] for job in repo.list_jobs(row["id"])}
    last = repo.last_runs([row["id"]], finished_only=True)
    delegated = instance_workflow_job_run_ids(
        [str(run["id"]) for (_, name), run in last.items() if name in names and run["status"] in PROBLEM_STATUSES]
    )
    failing = [
        (name, run)
        for (_, name), run in sorted(last.items())
        if name in names and run["status"] in PROBLEM_STATUSES and str(run["id"]) not in delegated
    ]
    announce = {name for name, run in failing if str(run["id"]) in ended}
    waiting = {name: _aware(run["finished_at"]) for name, run in failing if str(run["id"]) in retry}
    if waiting_only and not owes_announcement(problem_source(row["slug"]), waiting):
        return
    problems = [
        Problem(key=name, title=f"Job {name} {run['status'].replace('_', ' ')}", body=run.get("summary") or None)
        for name, run in failing
    ]
    _report(row["slug"], row.get("name") or row["slug"], problems, announce, waiting)


def _report(
    slug: str, name: str, problems: list, announce: Collection[str] = (), retry: Mapping[str, datetime] | None = None
) -> None:
    from app.services.service_problems import report_problems

    report_problems(
        problem_source(slug),
        problems,
        complete=True,
        label=f"App {name} jobs",
        url=f"/apps/detail/{slug}",
        announce=announce,
        retry=retry,
    )


def revoke_running_run_credentials(row: dict) -> bool:
    try:
        repo = data_app_jobs_repo()
    except RequiresPostgresBackend:
        return False
    runs = repo.running_runs(row["id"])
    for run in runs:
        _delete_credentials(run.get("credential_ids"))
    return bool(runs)


def stop_running_runs(row: dict) -> int:
    try:
        repo = data_app_jobs_repo()
    except RequiresPostgresBackend:
        return 0
    from app.api import data_apps as api

    runner = api._runner()
    runs = repo.running_runs(row["id"])
    for run in runs:
        if _remove(runner, run):
            _finish(repo, run, grammar.LOST, None, "", TRASHED_SUMMARY)
    try:
        _report(row["slug"], row.get("name") or row["slug"], [])
    except Exception:
        logger.warning("could not close job problems of app %s", row.get("slug"), exc_info=True)
    return len(runs)


def purge_for_app(row: dict) -> int:
    from app.api import data_apps as api

    try:
        repo = data_app_jobs_repo()
    except RequiresPostgresBackend:
        return 0
    runner = api._runner()
    for run in repo.running_runs(row["id"]):
        _remove(runner, run)
        _delete_credentials(run.get("credential_ids"))
    try:
        _report(row["slug"], row.get("name") or row["slug"], [])
    except Exception:
        logger.warning("could not close job problems of app %s", row.get("slug"), exc_info=True)
    return int(repo.delete_for_app(row["id"]))


def _schedule_anchor(job: dict, previous: dict | None) -> datetime:
    defined = _aware(job["defined_at"])
    if previous is None:
        return defined
    return max(defined, _aware(previous["started_at"]))


def schedule_words(schedule: str) -> str:
    return "Run by hand only" if schedule == grammar.MANUAL else describe_schedule(schedule)


def _next_run_at(row: dict, job: dict, previous: dict | None, now: datetime) -> datetime | None:
    if job["schedule"] == grammar.MANUAL or not schedulable(row):
        return None
    anchor = _schedule_anchor(job, previous)
    return next_due_at(job["schedule"], anchor.isoformat(), now=now)


def _emails(runs: list[dict]) -> dict[str, str | None]:
    ids = sorted({str(run["triggered_by"]) for run in runs if run["triggered_by"] != grammar.TRIGGER_SCHEDULE})
    return users_repo().get_by_ids(ids) if ids else {}


def _workflow_run_id(by: str) -> str:
    if by.startswith(grammar.INSTANCE_WORKFLOW_TRIGGER_PREFIX):
        return by.removeprefix(grammar.INSTANCE_WORKFLOW_TRIGGER_PREFIX).rsplit(":", 1)[-1]
    return by.removeprefix(grammar.WORKFLOW_TRIGGER_PREFIX)


def _workflow_start(by: str, viewer: Any) -> dict[str, Any] | None:
    from app.artifacts.access import human_id
    from src.repositories import artifacts_repo, workflows_repo
    from src.workflows import exposure
    from src.workflows.engine.runs import RunRefused, authorize_run, run_for
    from src.workflows.run_card import workflow_path

    if viewer is None:
        return None
    try:
        run = run_for(_workflow_run_id(by))
        root = authorize_run(viewer, run, human_id(viewer), deputy_may_view=True)
        artifact_id = str(root["artifact_id"])
        if not exposure.can_see(viewer, workflows_repo().get(artifact_id)):
            return None
        title = " ".join(str((artifacts_repo().get(artifact_id) or {}).get("title") or "").split())
    except RunRefused:
        return None
    except Exception:
        logger.warning("the workflow that started a job run could not be read", exc_info=True)
        return None
    return {
        "artifact_id": artifact_id,
        "title": title or "Untitled workflow",
        "run_id": str(root["id"]),
        "url": f"{workflow_path(artifact_id, exposure.is_instance_owner(str(root['owner_user_id'])))}?tab=runs&run={root['id']}",
    }


def _workflow_starts(runs: list[dict], viewer: Any) -> dict[str, dict[str, Any] | None]:
    found: dict[str, dict[str, Any] | None] = {}
    for run in runs:
        by = str(run["triggered_by"])
        if by.startswith(grammar.WORKFLOW_TRIGGER_PREFIX) and by not in found:
            found[by] = _workflow_start(by, viewer)
    return found


def _started_by(by: str, emails: dict[str, str | None], workflows: dict[str, dict[str, Any] | None]) -> str:
    if by == grammar.TRIGGER_SCHEDULE:
        return "The schedule"
    if by.startswith(grammar.WORKFLOW_TRIGGER_PREFIX):
        workflow = workflows.get(by)
        return f"Workflow {workflow['title']}" if workflow else "A workflow"
    return emails.get(by) or by


def run_out(
    run: dict,
    emails: dict[str, str | None],
    *,
    full: bool = False,
    workflows: dict[str, dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    by = str(run["triggered_by"])
    starts = workflows or {}
    out: dict[str, Any] = {
        "id": run["id"],
        "job": run["job_name"],
        "status": run["status"],
        "started_at": run["started_at"],
        "finished_at": run.get("finished_at"),
        "exit_code": run.get("exit_code"),
        "summary": run.get("summary") or "",
        "triggered_by": by,
        "triggered_by_email": None if by == grammar.TRIGGER_SCHEDULE else emails.get(by),
        "started_by": _started_by(by, emails, starts),
        "started_by_workflow": starts.get(by),
        "deployment_id": run.get("deployment_id"),
        "timeout_s": run["timeout_s"],
        "params": dict(run.get("params") or {}),
    }
    if full:
        out["log_tail"] = run.get("log_tail") or ""
        out["container_name"] = run.get("container_name") or ""
    return out


def draft_jobs(row: dict) -> tuple[dict[str, Any], list[grammar.JobSpec], str | None]:
    source = _draft_source(row)
    if source is None:
        return {"status": "skipped", "reason": "no_head"}, [], None
    repo_slug, head = source
    outcome, jobs = _read_jobs_file(repo_slug, head)
    return outcome, jobs, head


def draft_jobs_payload(row: dict, viewer: Any = None) -> dict[str, Any]:
    outcome, specs, _ = draft_jobs(row)
    repo = data_app_jobs_repo()
    last = repo.last_runs([row["id"]])
    runs = [last.get((row["id"], spec.name)) for spec in specs]
    emails = _emails([run for run in runs if run is not None])
    workflows = _workflow_starts([run for run in runs if run is not None], viewer)
    data = [
        {
            "name": spec.name,
            "command": spec.command,
            "schedule": spec.schedule,
            "schedule_words": schedule_words(spec.schedule),
            "timeout_s": spec.timeout_s,
            "deployment_id": None,
            "defined_at": None,
            "next_run_at": None,
            "applies_after_publish": spec.schedule != grammar.MANUAL,
            "last_run": run_out(run, emails, workflows=workflows) if run is not None else None,
        }
        for spec, run in zip(specs, runs, strict=True)
    ]
    return {
        "data": data,
        "has_more": False,
        "next_cursor": None,
        "enabled": grammar.jobs_enabled(),
        "jobs_file_error": outcome.get("error"),
    }


def jobs_payload(row: dict, viewer: Any = None) -> dict[str, Any]:
    if row.get("is_draft"):
        return draft_jobs_payload(row, viewer)
    repo = data_app_jobs_repo()
    jobs = repo.list_jobs(row["id"])
    last = repo.last_runs([row["id"]])
    previous = [last.get((row["id"], job["name"])) for job in jobs]
    emails = _emails([run for run in previous if run is not None])
    workflows = _workflow_starts([run for run in previous if run is not None], viewer)
    enabled = grammar.jobs_enabled()
    now = datetime.now(UTC)
    data = [
        {
            "name": job["name"],
            "command": job["command"],
            "schedule": job["schedule"],
            "schedule_words": schedule_words(job["schedule"]),
            "timeout_s": job["timeout_s"],
            "params": job.get("params"),
            "deployment_id": job.get("deployment_id"),
            "defined_at": job["defined_at"],
            "next_run_at": _next_run_at(row, job, run, now) if enabled else None,
            "last_run": run_out(run, emails, workflows=workflows) if run is not None else None,
        }
        for job, run in zip(jobs, previous, strict=True)
    ]
    return {"data": data, "has_more": False, "next_cursor": None, "enabled": enabled}


def job_of(row: dict, name: str) -> dict | None:
    if row.get("is_draft"):
        _, specs, head = draft_jobs(row)
        for spec in specs:
            if spec.name == name and head:
                return {**spec.as_dict(), "sha": head, "deployment_id": None}
        return None
    if not jobs_supported(row):
        return None
    return data_app_jobs_repo().get_job(row["id"], name)


def runs_payload(row: dict, name: str, *, limit: int, cursor: str | None, viewer: Any = None) -> dict[str, Any]:
    runs = data_app_jobs_repo().list_runs(row["id"], name, limit=limit + 1, before=cursor)
    page, more = runs[:limit], len(runs) > limit
    emails = _emails(page)
    workflows = _workflow_starts(page, viewer)
    return {
        "data": [run_out(run, emails, workflows=workflows) for run in page],
        "has_more": more,
        "next_cursor": page[-1]["id"] if more and page else None,
    }


def run_payload(run: dict, *, full: bool = False, viewer: Any = None) -> dict[str, Any]:
    return run_out(run, _emails([run]), full=full, workflows=_workflow_starts([run], viewer))


def run_detail(row: dict, name: str, run_id: str, viewer: Any = None) -> dict | None:
    run = data_app_jobs_repo().get_run(row["id"], name, run_id)
    return run_payload(run, full=True, viewer=viewer) if run is not None else None


def jobs_by_app(app_ids: list[str]) -> dict[str, list[dict[str, Any]]]:
    if not app_ids:
        return {}
    repo = data_app_jobs_repo()
    last = repo.last_runs(app_ids)
    out: dict[str, list[dict[str, Any]]] = {}
    for job in repo.list_jobs_for_apps(app_ids):
        run = last.get((job["app_id"], job["name"])) or {}
        out.setdefault(job["app_id"], []).append(
            {
                "name": job["name"],
                "schedule": job["schedule"],
                "last_run_status": run.get("status"),
                "last_run_at": run.get("started_at"),
                "last_run_summary": run.get("summary") or "",
            }
        )
    return out
