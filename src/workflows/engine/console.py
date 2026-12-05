from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from src.repositories.workflow_runs_pg import STATUS_GROUP_SQL
from src.scheduler import is_valid_timezone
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


NESTED_REJECTION = "An approval in a nested workflow was refused."


def rejection_reasons(rejected: dict[str, str], user: Any) -> dict[str, str]:
    from app.artifacts.access import at_least
    from src.repositories import workflow_approvals_repo
    from src.workflows.engine.runs import _level

    if not rejected:
        return {}
    editor: dict[str, bool] = {}
    reasons: dict[str, str] = {}
    for run_id, rows in workflow_approvals_repo().decisions_for_roots(list(rejected)).items():
        denied = [r for r in rows if r["state"] == "denied" and (r.get("decision_reason") or "").strip()]
        if not denied:
            continue
        row = denied[-1]
        child = row.get("run_artifact_id")
        if child and child != rejected.get(run_id):
            if child not in editor:
                editor[child] = at_least(_level(user, child), "manage")
            if not editor[child]:
                reasons[run_id] = NESTED_REJECTION
                continue
        reasons[run_id] = str(row["decision_reason"]).strip()
    return reasons


def rejection_reason(run_id: str, artifact_id: str, user: Any) -> str | None:
    return rejection_reasons({run_id: artifact_id}, user).get(run_id)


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
    zone = trigger.get("timezone") if isinstance(trigger.get("timezone"), str) else None
    if zone is not None and not is_valid_timezone(zone):
        return None
    if activation is None:
        return {"status": "inactive", "next_at": None}
    if workflow.get("paused_at") is not None:
        return {"status": "paused", "next_at": None}
    engine = workflow_engine_repo()
    anchor = schedule_anchor(schedule, activation["activated_at"], engine.last_live_finish(artifact_id))
    due = latest_slot(schedule, anchor, moment, zone)
    unstarted = due is not None and (
        workflow_runs_repo().find_by_trigger(activation["id"], "schedule", due.astimezone(UTC).isoformat()) is None
    )
    return _live_schedule_status(schedule, zone, anchor, moment, due, unstarted, engine.has_open_live_run(artifact_id))


def _live_schedule_status(
    schedule: str,
    zone: str | None,
    anchor: datetime,
    moment: datetime,
    due: datetime | None,
    unstarted: bool,
    has_open: bool,
) -> dict[str, Any] | None:
    if has_open:
        if is_after(schedule):
            return {"status": "previous_open", "next_at": None}
        slot = due if unstarted else next_slot(schedule, anchor, moment, zone)
        return {"status": "previous_open", "next_at": slot} if slot else None
    if unstarted:
        return {"status": "due", "next_at": due}
    slot = next_slot(schedule, anchor, moment, zone)
    return {"status": "scheduled", "next_at": slot} if slot else None


def trigger_kind_of(trigger: Any) -> str | None:
    if isinstance(trigger, str):
        return trigger
    if isinstance(trigger, dict) and len(trigger) == 1:
        return str(next(iter(trigger)))
    if isinstance(trigger, dict) and set(trigger) == {"schedule", "timezone"}:
        return "schedule"
    return None


def list_summaries(artifact_ids: list[str], user: Any, now: datetime | None = None) -> dict[str, dict[str, Any]]:
    from src.repositories import workflow_runs_repo

    moment = now or datetime.now(UTC)
    runs = workflow_runs_repo()
    latest = runs.latest_live_runs(artifact_ids)
    overview = runs.live_overview(artifact_ids)
    reasons = rejection_reasons({run["id"]: aid for aid, run in latest.items() if run["state"] == "rejected"}, user)
    out: dict[str, dict[str, Any]] = {
        aid: {
            "last_run": (
                {
                    "id": run["id"],
                    "status": run["state"],
                    "started_at": run["started_at"],
                    "finished_at": run["finished_at"],
                    "reason": reasons.get(run["id"]),
                }
                if (run := latest.get(aid))
                else None
            ),
            "open_live_run": (
                {
                    "id": found["open_id"],
                    "state": found["open_state"],
                    "started_at": found["open_started_at"],
                    "created_at": found["open_created_at"],
                }
                if (found := overview.get(aid)) and found["open_id"] is not None
                else None
            ),
            "latest_run_activity_at": found["activity_at"] if (found := overview.get(aid)) else None,
            "trigger_kind": None,
            "next_run_at": None,
        }
        for aid in artifact_ids
    }
    pending: list[tuple[dict[str, Any], str, str | None, datetime, datetime | None]] = []
    for row in runs.active_schedule_inputs(artifact_ids):
        trigger = row["trigger"]
        out[row["artifact_id"]]["trigger_kind"] = trigger_kind_of(trigger) or "manual"
        schedule = trigger.get("schedule") if isinstance(trigger, dict) else None
        if not isinstance(schedule, str) or row["paused_at"] is not None:
            continue
        zone = trigger.get("timezone") if isinstance(trigger.get("timezone"), str) else None
        if zone is not None and not is_valid_timezone(zone):
            continue
        anchor = schedule_anchor(schedule, row["activated_at"], row["last_finished_at"])
        pending.append((row, schedule, zone, anchor, latest_slot(schedule, anchor, moment, zone)))
    started = runs.started_schedule_slots(
        [(r["activation_id"], due.astimezone(UTC).isoformat()) for r, _, _, _, due in pending if due is not None]
    )
    for row, schedule, zone, anchor, due in pending:
        unstarted = due is not None and (row["activation_id"], due.astimezone(UTC).isoformat()) not in started
        status = _live_schedule_status(schedule, zone, anchor, moment, due, unstarted, row["has_open_live"])
        out[row["artifact_id"]]["next_run_at"] = status["next_at"] if status else None
    return out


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
        "job_runs": _job_runs(str(root.get("root_run_id") or root["id"]), steps),
        "agent_runs": _agent_runs(steps),
        **_version_test(root, definition),
    }


def _job_runs(root_run_id: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
    from urllib.parse import quote, urlencode

    from src.repositories import data_app_jobs_repo, data_apps_repo, workflow_job_links_repo

    links = {str(link["invocation_key"]): link for link in workflow_job_links_repo().for_root(root_run_id)}
    if not links:
        return {}
    found: dict[str, Any] = {}
    for step in steps:
        link = links.get(str(step.get("invocation_key") or ""))
        if link is None:
            continue
        app = data_apps_repo().get(str(link["app_id"])) or {}
        run = data_app_jobs_repo().get_run(str(link["app_id"]), str(link["job_name"]), str(link["job_run_id"]))
        slug = str(link["app_slug"])
        query = urlencode({"job": link["job_name"], "job_run": link["job_run_id"]}) if run else ""
        found[str(step["id"])] = {
            "app_slug": slug,
            "app_name": str(app.get("name") or "").strip() or slug,
            "job_name": str(link["job_name"]),
            "job_run_id": str(link["job_run_id"]),
            "status": str(run["status"]) if run else None,
            "summary": str(run.get("summary") or "") if run else None,
            "exit_code": run.get("exit_code") if run else None,
            "href": f"/apps/detail/{quote(slug, safe='')}{'?' + query if query else ''}#jobs",
        }
    return found


def _agent_runs(steps: list[dict[str, Any]]) -> dict[str, Any]:
    from src.repositories import agent_runs_repo, agents_repo

    with_run = [s for s in steps if s.get("agent_run_id")]
    if not with_run:
        return {}
    rows = {}
    for step in with_run:
        run_id = str(step["agent_run_id"])
        if run_id not in rows:
            rows[run_id] = agent_runs_repo().get(run_id)
    agents = agents_repo().get_by_ids(
        [str(r["agent_id"]) for r in rows.values() if r and r.get("agent_id")], include_managed=True
    )
    found: dict[str, Any] = {}
    for step in with_run:
        run_id = str(step["agent_run_id"])
        row = rows.get(run_id)
        if not row or not row.get("agent_id"):
            continue
        agent = agents.get(str(row["agent_id"])) or {}
        found[str(step["id"])] = {
            "agent_run_id": run_id,
            "agent_id": str(row["agent_id"]),
            "agent_slug": agent.get("slug"),
            "agent_name": agent.get("name"),
        }
    return found


def _version_test(root: dict[str, Any], definition: dict[str, Any]) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo

    if definition.get("activation_state") != "test":
        return {"version_test": False, "disclosure_not_acknowledged": []}
    snapshot = workflow_activations_repo().get(root["activation_id"]) or {}
    lines: list[str] = []
    for item in snapshot.get("acknowledgements") or []:
        if not isinstance(item, dict):
            continue
        text = item.get("acknowledgement_text") or item.get("text")
        if text and str(text) not in lines:
            lines.append(str(text))
    return {"version_test": True, "disclosure_not_acknowledged": lines}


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
