from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any, Literal

from src.workflows.errors import (
    AUTHORITY_UNAVAILABLE,
    FEATURE_DISABLED,
    NOT_AUTHORIZED,
    NOT_SENT,
    RUN_TIME_LIMIT,
    WORKFLOW_PAUSED,
)

logger = logging.getLogger(__name__)

ErrorClass = Literal["transient", "lasting", "ignored", "unknown"]

TRANSIENT_CODES = frozenset(
    {
        "runner_unavailable",
        "job_already_running",
        "job_failed",
        "job_lost",
        "job_timed_out",
        RUN_TIME_LIMIT,
        "upstream_unavailable",
        FEATURE_DISABLED,
        "link_lookup_failed",
        "start_check_failed",
        "plan_changed",
        AUTHORITY_UNAVAILABLE,
        NOT_SENT,
    }
)
LASTING_CODES = frozenset(
    {
        "not_instance_workflow",
        "job_not_granted",
        "service_account_inactive",
        "service_account_changed",
        "job_not_found",
        "job_params_changed",
        "job_params_invalid",
        "app_not_runnable",
        "job_link_irreconcilable",
        "job_stop_unconfirmed",
        "instance_action_refused",
        "job_identity_inactive",
        "job_identity_changed",
        NOT_AUTHORIZED,
        "authority_revoked",
        "job_has_schedule",
        "invalid_input",
        "disclosure_unverifiable",
        "epoch_mismatch",
        "owner_changed",
        "contract_drift",
        "contract_not_pinned",
        "subject_inactive",
    }
)
IGNORED_CODES = frozenset({WORKFLOW_PAUSED, "activation_inactive"})

OUTAGE_SOURCE = "workflow"
STALE_SOURCE = "workflow-stale"
OUTAGE_KEY = "outage"
PAUSED_KEY = "paused"
STALE_KEY = "stale"
DEFAULT_FRESHNESS_MINUTES = 60
CANDIDATES_PER_SWEEP = 200
ERROR_CHARS = 300


def classify(code: str | None) -> ErrorClass:
    if code in TRANSIENT_CODES:
        return "transient"
    if code in LASTING_CODES:
        return "lasting"
    if code in IGNORED_CODES:
        return "ignored"
    return "unknown"


def pauses(code: str | None) -> bool:
    return classify(code) in ("lasting", "unknown")


def freshness_limit() -> timedelta:
    from app.instance_config import get_value

    try:
        minutes = int(get_value("workflows", "instance_freshness_minutes", default=DEFAULT_FRESHNESS_MINUTES))
    except (TypeError, ValueError):
        minutes = DEFAULT_FRESHNESS_MINUTES
    return timedelta(minutes=max(minutes, 1))


def owner_id() -> str | None:
    from src.workflows.exposure import instance_owner_id

    return instance_owner_id()


def evaluate(artifact_id: str, owner: str, now: datetime) -> dict[str, Any]:
    from src.repositories import workflow_watch_repo

    repo = workflow_watch_repo()
    with repo.evaluation_lock(artifact_id):
        state = repo.instance_state(artifact_id, owner, pauses)
        if state["paused_now"]:
            _audit_pause(artifact_id, state)
        _publish(artifact_id, state, now)
    return state


def sweep(now: datetime) -> int:
    from src.repositories import workflow_watch_repo

    owner = owner_id()
    if owner is None:
        return 0
    paused = 0
    sources = (OUTAGE_SOURCE, STALE_SOURCE)
    for artifact_id in workflow_watch_repo().instance_candidates(owner, sources, CANDIDATES_PER_SWEEP):
        try:
            paused += int(evaluate(artifact_id, owner, now)["paused_now"])
        except Exception:
            logger.warning("service workflow %s could not be checked", artifact_id, exc_info=True)
    return paused


def _audit_pause(artifact_id: str, state: dict[str, Any]) -> None:
    from src.audit_helpers import log_safe

    log_safe(
        user_id=None,
        action="workflow.pause",
        resource=artifact_id,
        params={
            "by": "watcher",
            "reason": "failure_threshold",
            "class": classify(state.get("code")),
            "code": state.get("code"),
            "run_id": state.get("run_id"),
        },
    )
    logger.warning(
        "service workflow %s paused after a %s error (%s)", artifact_id, classify(state.get("code")), state.get("code")
    )


def _outage(state: dict[str, Any]) -> Any:
    from app.services.service_problems import Problem

    event = state["event"]
    detail = _detail(state)
    if state["paused_reason"] == "failure_threshold":
        return Problem(PAUSED_KEY, "Paused after an error; an admin resumes it once the cause is fixed", detail)
    if event == "outcome_unknown":
        return Problem(OUTAGE_KEY, "Sent something whose result is not known; check it and settle the run", detail)
    if event in ("failed", "blocked") and classify(state.get("code")) == "transient":
        return Problem(OUTAGE_KEY, "Keeps failing; the schedule keeps running and retries", detail)
    return None


def _detail(state: dict[str, Any]) -> str | None:
    error = " ".join(str(state.get("error") or "").split())
    code = str(state.get("code") or "")
    tail = f" Code for support: {code}." if code else ""
    text = (error[: ERROR_CHARS - len(tail)] + tail).strip()
    return text or None


def _publish(artifact_id: str, state: dict[str, Any], now: datetime) -> None:
    event = state["event"]
    paused = state.get("paused_reason") == "failure_threshold"
    if event == "retired" or (event == "success" and not paused):
        _report(OUTAGE_SOURCE, artifact_id, [], state)
        _report(STALE_SOURCE, artifact_id, [], state)
        return
    if event in ("failed", "blocked") and classify(state.get("code")) == "ignored":
        return
    outage = _outage(state) if event not in ("none", "success") else None
    if outage is None and paused and PAUSED_KEY not in _open_keys(artifact_id):
        outage = _outage(state)
    if outage is not None:
        _report(OUTAGE_SOURCE, artifact_id, [outage], state)
    if not _open_keys(artifact_id):
        return
    if now - state["fresh_since"] > freshness_limit():
        _report_escalation(artifact_id, state)
    elif event == "success":
        _report(STALE_SOURCE, artifact_id, [], state)


def _report_escalation(artifact_id: str, state: dict[str, Any]) -> None:
    from app.services.service_problems import Problem

    since = state["fresh_since"].strftime("%Y-%m-%d %H:%M UTC")
    problem = Problem(STALE_KEY, f"No successful run since {since}", "The data this workflow keeps fresh is stale.")
    _report(STALE_SOURCE, artifact_id, [problem], state)


def _open_keys(artifact_id: str) -> set[str]:
    from app.services.service_problems import EVENT_PREFIX, KIND
    from src.repositories import notifications_inbox_repo

    prefix = f"{EVENT_PREFIX}{OUTAGE_SOURCE}:{artifact_id}:"
    return {
        str(row["event_key"]).removeprefix(prefix)
        for row in notifications_inbox_repo().open_by_event_prefix(KIND, prefix)
    }


def report_job_failure(job_run_id: str, problems: list[Any]) -> bool:
    from app.services.service_problems import Problem
    from src.data_apps.jobs import INSTANCE_WORKFLOW_TRIGGER_PREFIX
    from src.repositories import artifacts_repo, data_app_jobs_repo, workflow_runs_repo, workflow_watch_repo

    owner = owner_id()
    jobs = data_app_jobs_repo()
    found = jobs.get_run_by_id(job_run_id)
    job_run = jobs.get_run(str(found["app_id"]), str(found["job_name"]), job_run_id) if found else None
    prefix = f"{INSTANCE_WORKFLOW_TRIGGER_PREFIX}{owner}:"
    trigger = str((job_run or {}).get("triggered_by") or "")
    if owner is None or not trigger.startswith(prefix):
        return False
    root = workflow_runs_repo().get(trigger.removeprefix(prefix))
    if root is None or root["owner_user_id"] != owner:
        return False
    artifact_id = str(root["artifact_id"])
    artifact = artifacts_repo().get(artifact_id) or {}
    said = "; ".join(f"{p.title}: {p.body}" if p.body else p.title for p in problems)
    problem = Problem(
        OUTAGE_KEY,
        "Its job reports a failure; the run has not ended yet",
        " ".join(said.split())[:ERROR_CHARS] or None,
    )
    with workflow_watch_repo().evaluation_lock(artifact_id):
        if _open_keys(artifact_id):
            return False
        state = {"title": artifact.get("title"), "run_id": root["id"]}
        _report(OUTAGE_SOURCE, artifact_id, [problem], state, complete=False)
    return True


def _report(
    source: str, artifact_id: str, problems: list[Any], state: dict[str, Any], *, complete: bool = True
) -> None:
    from urllib.parse import quote

    from app.services.service_problems import report_problems

    title = " ".join(str(state.get("title") or "workflow").split())[:120]
    url = f"/admin/service-workflows/{quote(artifact_id, safe='')}"
    run_id = state.get("run_id")
    if source == OUTAGE_SOURCE and run_id:
        url += f"?tab=runs&run={quote(str(run_id), safe='')}"
    report_problems(
        f"{source}:{artifact_id}",
        problems,
        complete=complete,
        label=f"Service workflow {title}",
        url=url,
    )
