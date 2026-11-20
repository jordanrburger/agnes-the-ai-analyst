from __future__ import annotations

from decimal import Decimal
from typing import Any

from src.job_priority import PERSON_STARTED
from src.repositories.workflow_engine_pg import OpenRunExists
from src.workflows.engine.coordinator import rerun_source_steps
from src.workflows.engine.jobs import kick_run
from src.workflows.engine.runs import RunRefused, authorize_run, internal_step, run_for
from src.workflows.errors import ActivationInactive, NotEligible, RerunRefused, WorkflowError, WorkflowPaused

RERUN_OPERATION = "rerun_failed"
VERSION_CHANGED = "the workflow was activated again or its authority changed after this run; start a new run instead"


def _bodies(definition: dict[str, Any]) -> dict[str, dict[str, Any]]:
    from src.workflows.validator import iter_steps

    return {name: body for name, body in iter_steps(definition.get("do") or []) if isinstance(body, dict)}


def failure_problem(
    source: dict[str, Any], tree: list[dict[str, Any]], steps: list[dict[str, Any]], definition: dict[str, Any]
) -> tuple[str, str] | None:
    if any(run["id"] != source["id"] and run["state"] != "succeeded" for run in tree):
        return (
            "failed_in_nested",
            "this run stopped inside a nested workflow; running it again from there is not supported yet",
        )
    bodies = _bodies(definition)
    for step in steps:
        if step["run_id"] != source["id"]:
            continue
        body = bodies.get(step["step_path"]) or {}
        if "rework" in body and step["state"] != "succeeded":
            return (
                "failed_in_rework",
                f"this run stopped inside the rework block {step['step_path']}; running it again from there "
                "is not supported yet",
            )
        if "workflow" in body and step["state"] == "failed":
            return (
                "failed_in_nested",
                f"this run stopped in the nested workflow of step {step['step_path']}; running it again from "
                "there is not supported yet",
            )
    return None


def taken_over(
    source: dict[str, Any], steps: list[dict[str, Any]], invocations: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    return [
        step
        for step in rerun_source_steps(source["id"], steps, invocations)
        if step["state"] == "succeeded" and not internal_step(step["step_path"])
    ]


def _operator(user: Any, caller_user_id: str, artifact_id: str) -> Any:
    from src.workflows.operators import resolve_operator

    try:
        return resolve_operator(caller_user_id, artifact_id, RERUN_OPERATION, principal=user)
    except WorkflowError as exc:
        raise RunRefused(
            "not_allowed", "only the workflow's owner or an active deputy can run a failed run again", 403
        ) from exc


def _budget_cap(definition: dict[str, Any]) -> Decimal | None:
    usd = (definition.get("budget") or {}).get("usd")
    return Decimal(str(usd)) if usd is not None else None


def _source(run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any] | None]:
    from src.repositories import workflow_engine_repo

    engine = workflow_engine_repo()
    run = run_for(run_id)
    root = run if run["parent_run_id"] is None else run_for(run["root_run_id"])
    return run, engine.tree(root["id"]), engine.steps_for_root(root["id"]), engine.definition_for(root["activation_id"])


def _invocations(root_run_id: str) -> list[dict[str, Any]]:
    from src.repositories import workflow_engine_repo

    return workflow_engine_repo().invocations_for_root(root_run_id)


def _refusal(exc: RerunRefused) -> RunRefused:
    refused = RunRefused(exc.code, exc.message, exc.status)
    refused.run_id = exc.run_id
    return refused


def start_rerun(*, user: Any, caller_user_id: str, run_id: str) -> dict[str, Any]:
    from src.repositories import workflow_runs_repo
    from src.repositories.workflow_runs_pg import refuse_rerun_of
    from src.workflows.operators import Operator, notify_deputy_action

    run, tree, steps, row = _source(run_id)
    authorize_run(user, run, caller_user_id, deputy_may_view=True)
    operator = _operator(user, caller_user_id, run["artifact_id"])
    try:
        refuse_rerun_of(run)
    except RerunRefused as exc:
        raise _refusal(exc) from exc
    definition = (row or {}).get("definition") or {}
    problem = failure_problem(run, tree, steps, definition)
    if problem is not None:
        raise RunRefused(problem[0], problem[1])
    try:
        created = workflow_runs_repo().create_rerun(
            source_run_id=run["id"],
            actor_user_id=caller_user_id,
            instance_admin=operator.role == "instance_admin",
            budget_cap_usd=_budget_cap(definition),
        )
    except RerunRefused as exc:
        raise _refusal(exc) from exc
    except ActivationInactive as exc:
        raise RunRefused("version_changed", VERSION_CHANGED) from exc
    except WorkflowPaused as exc:
        raise RunRefused("workflow_paused", exc.message) from exc
    except OpenRunExists as exc:
        raise RunRefused(OpenRunExists.code, exc.message) from exc
    except NotEligible as exc:
        raise RunRefused(
            "not_allowed", "only the workflow's owner or an active deputy can run a failed run again", 403
        ) from exc
    rerun = created["run"]
    notify_deputy_action(
        Operator(caller_user_id, run["artifact_id"], operator.owner_user_id, created["role"]),
        created["event_id"],
        "ran a failed run of the workflow again from its failed step",
    )
    kick_run(rerun["id"], priority=PERSON_STARTED)
    return {
        **rerun,
        "created": True,
        "takes_over": [
            {"step_path": step["step_path"], "branch": step["branch"], "iteration": step["iteration"]}
            for step in taken_over(run, steps, _invocations(run["root_run_id"]))
        ],
    }


def rerun_view(
    user: Any,
    caller_user_id: str,
    root: dict[str, Any],
    tree: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    row: dict[str, Any] | None,
    invocations: list[dict[str, Any]],
) -> dict[str, Any] | None:
    from src.repositories import workflow_runs_repo

    if root["parent_run_id"] is not None or root["mode"] != "live" or root["state"] != "failed":
        return None
    repo = workflow_runs_repo()
    existing = repo.rerun_of(root["id"])
    try:
        _operator(user, caller_user_id, root["artifact_id"])
        allowed = True
    except RunRefused:
        allowed = False
    from src.workflows import exposure

    problem: tuple[str, str] | None = None
    if existing is None and not exposure.surfaces_on_for(user):
        problem = ("feature_disabled", "workflows are turned off on this instance")
    if existing is None and problem is None:
        problem = failure_problem(root, tree, steps, (row or {}).get("definition") or {})
    if existing is None and problem is None:
        busy = repo.rerun_in_flight(root["id"])
        if busy:
            problem = ("source_in_flight", f"this run still has {busy} in flight; wait until it settles")
    if existing is None and problem is None and row is not None:
        if row["activation_state"] != "active" or row["activation_epoch"] != row["current_epoch"]:
            problem = ("version_changed", VERSION_CHANGED)
        elif row["paused_at"] is not None:
            problem = ("workflow_paused", "the workflow is paused; resume it first")
    return {
        "run_id": existing,
        "allowed": allowed,
        "problem": {"code": problem[0], "message": problem[1]} if problem else None,
        "takes_over": [step["id"] for step in taken_over(root, steps, invocations)],
    }


__all__ = ["RERUN_OPERATION", "failure_problem", "rerun_view", "start_rerun", "taken_over"]
