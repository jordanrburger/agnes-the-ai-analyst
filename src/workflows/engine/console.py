from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.repositories.workflow_runs_pg import STATUS_GROUP_SQL
from src.workflows.engine.jobs import latest_slot, next_slot, schedule_anchor
from src.workflows.field_origins import console_origins
from src.workflows.schedule import is_after

logger = logging.getLogger(__name__)

ACTIVITY_CAP = 500
CURRENT_STATES = ("running", "waiting_for_approval", "blocked", "outcome_unknown")
FINISHED_STATES = ("succeeded", "skipped")
STATUS_GROUPS = tuple(STATUS_GROUP_SQL)
SUMMARY_WINDOW_DEFAULT = timedelta(days=30)
SUMMARY_WINDOW_MAX = timedelta(days=366)


def initiator_names(user_ids: list[str | None]) -> dict[str, str]:
    from src.repositories import users_repo

    ids = sorted({str(u) for u in user_ids if u})
    if not ids:
        return {}
    info = users_repo().get_info_by_ids(ids)
    return {uid: name for uid, row in info.items() if (name := (row or {}).get("name"))}


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f") if value else "0"


def cost_view(totals: dict[str, Decimal] | None) -> dict[str, Any]:
    settled = (totals or {}).get("settled_usd", Decimal(0))
    reserved = (totals or {}).get("reserved_usd", Decimal(0))
    return {"usd": _plain(settled), "final": reserved == 0}


def enrich_list(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from src.repositories import workflow_budget_repo

    names = initiator_names([r.get("initiator_user_id") for r in runs])
    totals = workflow_budget_repo().totals([r["id"] for r in runs])
    return [
        r
        | {
            "initiator_name": names.get(r.get("initiator_user_id") or ""),
            "cost": cost_view(totals.get(r["id"])),
        }
        for r in runs
    ]


def next_schedule(artifact_id: str, now: datetime | None = None) -> dict[str, Any] | None:
    from src.repositories import workflow_activations_repo, workflow_engine_repo, workflow_runs_repo, workflows_repo

    moment = now or datetime.now(UTC)
    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        return None
    activation = workflow_activations_repo().get_active(artifact_id)
    version = (
        workflows_repo().get_version(artifact_id, activation["version_number"])
        if activation
        else workflows_repo().latest_version(artifact_id)
    )
    trigger = ((version or {}).get("definition") or {}).get("trigger") or {}
    schedule = trigger.get("schedule")
    if not isinstance(schedule, str):
        return None
    if activation is None:
        return {"status": "inactive", "next_at": None}
    if workflow.get("paused_at") is not None:
        return {"status": "paused", "next_at": None}
    engine = workflow_engine_repo()
    anchor = schedule_anchor(schedule, activation["activated_at"], engine.last_live_finish(artifact_id))
    due = latest_slot(schedule, anchor, moment)
    unstarted = due is not None and (
        workflow_runs_repo().find_by_trigger(activation["id"], "schedule", due.astimezone(UTC).isoformat()) is None
    )
    if engine.has_open_live_run(artifact_id):
        if is_after(schedule):
            return {"status": "previous_open", "next_at": None}
        slot = due if unstarted else next_slot(schedule, anchor, moment)
        return {"status": "previous_open", "next_at": slot} if slot else None
    if unstarted:
        return {"status": "due", "next_at": due}
    slot = next_slot(schedule, anchor, moment)
    return {"status": "scheduled", "next_at": slot} if slot else None


SENT_BACK = "sent_back"


def sent_back_ids(steps: list[dict[str, Any]]) -> set[str]:
    from src.workflows.rework import BRANCH_MARK

    rounds: dict[tuple[str, str], int] = {}
    for step in steps:
        decision = step.get("decision") or {}
        if isinstance(decision.get("iteration"), int) and "phase" in decision:
            prefix = f"{step.get('branch') or ''}{step['step_path']}{BRANCH_MARK}"
            rounds[(step["run_id"], prefix)] = decision["iteration"]
    found: set[str] = set()
    if not rounds:
        return found
    for step in steps:
        if step["state"] not in ("failed", "rejected"):
            continue
        branch = step.get("branch") or ""
        for (run_id, prefix), current in rounds.items():
            number = branch[len(prefix) :].split("/", 1)[0] if branch.startswith(prefix) else ""
            if run_id == step["run_id"] and number.isdigit() and int(number) < current:
                found.add(str(step["id"]))
    return found


def _step_state(step: dict[str, Any], sent_back: set[str] | None = None) -> str:
    if sent_back and str(step["id"]) in sent_back:
        return SENT_BACK
    if step["state"] == "failed" and (step.get("decision") or {}).get("cancelled") is True:
        return "cancelled"
    return str(step["state"])


def _progress(root_id: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    mine = [s for s in steps if s["run_id"] == root_id]
    sent_back = sent_back_ids(steps)
    counts: dict[str, int] = {}
    for step in mine:
        state = _step_state(step, sent_back)
        counts[state] = counts.get(state, 0) + 1
    return {
        "finished": sum(1 for s in mine if s["state"] in FINISHED_STATES),
        "counts": counts,
        "current": sorted({s["step_path"] for s in mine if s["state"] in CURRENT_STATES}),
    }


_KIND_ORDER = {
    kind: rank
    for rank, kind in enumerate(
        (
            "run_created",
            "run_started",
            "approval_requested",
            "step_started",
            "task_opened",
            "task_answered",
            "approval_escalated",
            "approval_decided",
            "data_read",
            "action_sent",
            "cancel_requested",
            "receipt_event",
            "step_finished",
            "run_finished",
        )
    )
}


def _activity(
    tree: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    invocations: list[dict[str, Any]],
    approvals: list[dict[str, Any]],
    tasks: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], bool]:
    from src.workflows import contracts as contract_registry

    path_of = {s["id"]: s["step_path"] for s in steps}
    branch_of = {s["id"]: s.get("branch") or "" for s in steps}
    sent_back = sent_back_ids(steps)
    events: list[dict[str, Any]] = []

    def add(at: Any, kind: str, run_id: str, step_run_id: str | None = None, **extra: Any) -> None:
        if at is None:
            return
        events.append(
            {
                "at": at,
                "kind": kind,
                "run_id": run_id,
                "step_path": path_of.get(step_run_id) if step_run_id else None,
                "branch": branch_of.get(step_run_id) if step_run_id else None,
                "state": extra.get("state"),
                "attempts": extra.get("attempts"),
            }
        )

    for run in tree:
        add(run["created_at"], "run_created", run["id"])
        add(run["started_at"], "run_started", run["id"])
        add(run["cancel_requested_at"], "cancel_requested", run["id"])
        add(run["finished_at"], "run_finished", run["id"], state=run["state"])
    for step in steps:
        add(step["started_at"], "step_started", step["run_id"], step["id"])
        add(
            step["finished_at"],
            "step_finished",
            step["run_id"],
            step["id"],
            state=_step_state(step, sent_back),
            attempts=step["attempts"],
        )
    for approval in approvals:
        add(approval["created_at"], "approval_requested", approval["run_id"], approval["step_run_id"])
        if approval["state"] == "escalated":
            add(approval["decided_at"], "approval_escalated", approval["run_id"], approval["step_run_id"])
        else:
            verdict = "rejected" if approval["state"] in ("denied", "rejected") else "approved"
            add(approval["decided_at"], "approval_decided", approval["run_id"], approval["step_run_id"], state=verdict)
    for task in tasks:
        add(task["created_at"], "task_opened", task["run_id"], task["step_run_id"])
        add(task["answered_at"], "task_answered", task["run_id"], task["step_run_id"])
    for invocation in invocations:
        contract = contract_registry.get_contract(str(invocation.get("contract_name") or ""))
        sent = "data_read" if contract is not None and contract.effect == "read" else "action_sent"
        for attempt in invocation["attempts"]:
            add(attempt.get("sent_at"), sent, invocation["run_id"], invocation["step_run_id"])
        for receipt in invocation["receipts"]:
            for event in receipt.get("history", []):
                add(
                    event["at"],
                    "receipt_event",
                    invocation["run_id"],
                    invocation["step_run_id"],
                    state=event["to_state"],
                )
    events.sort(key=lambda e: (e["at"], _KIND_ORDER.get(e["kind"], len(_KIND_ORDER)), e["kind"]))
    return events[-ACTIVITY_CAP:], len(events) > ACTIVITY_CAP


def _field_origins(definition: Any) -> dict[str, Any]:
    from app.instance_config import get_agent_workflows_works

    if not definition or not get_agent_workflows_works():
        return {}
    try:
        return console_origins(definition)
    except (TypeError, AttributeError, KeyError, ValueError):
        logger.warning("field origins could not be derived", exc_info=True)
        return {}


def detail_view(
    snapshot: dict[str, Any], steps: list[dict[str, Any]], invocations: list[dict[str, Any]]
) -> dict[str, Any]:
    tree = snapshot["tree"]
    root = tree[0]
    seen = {r["id"] for r in tree}
    names = initiator_names([root.get("initiator_user_id")])
    definition = snapshot.get("definition") or {}
    activity, truncated = _activity(
        tree,
        steps,
        invocations,
        [a for a in snapshot.get("approvals", []) if a["run_id"] in seen],
        [t for t in snapshot.get("tasks", []) if t["run_id"] in seen],
    )
    return {
        "initiator_name": names.get(root.get("initiator_user_id") or ""),
        "progress": _progress(root["id"], steps),
        "activity": activity,
        "activity_truncated": truncated,
        "cost": cost_view(snapshot.get("budget")),
        "definition_version": definition.get("version_number"),
        "definition": definition.get("definition"),
        "field_origins": _field_origins(definition.get("definition")),
        **_version_test(root, definition),
    }


def _version_test(root: dict[str, Any], definition: dict[str, Any]) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo

    if definition.get("activation_state") != "test":
        return {"version_test": False, "disclosure_not_acknowledged": []}
    snapshot = workflow_activations_repo().get(root["activation_id"]) or {}
    return {
        "version_test": True,
        "disclosure_not_acknowledged": [
            str(item["text"])
            for item in snapshot.get("acknowledgements") or []
            if isinstance(item, dict) and item.get("text")
        ],
    }


def _quantized(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.000001"))


def runs_summary(
    artifact_id: str,
    *,
    since: datetime,
    until: datetime,
    status_groups: tuple[str, ...] | None,
    mode: str | None,
) -> dict[str, Any]:
    from src.repositories import workflow_runs_repo

    raw = workflow_runs_repo().summary_for_artifact(
        artifact_id, since=since, until=until, status_groups=status_groups, mode=mode
    )
    total = raw["settled_usd"]
    runs = raw["runs"]
    return {
        "runs": runs,
        "steps_executed": raw["steps_executed"],
        "total_usd": _plain(total),
        "average_usd": _plain(_quantized(total / runs)) if runs else None,
        "cost_final": raw["reserved_usd"] == 0,
        "has_runs": raw["has_runs"],
        "since": since,
        "until": until,
    }
