from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any


def _ref(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def waiting_on(step: dict[str, Any]) -> tuple[str, str] | None:
    decision = step.get("decision")
    if not isinstance(decision, dict):
        return None
    detail = decision.get("detail")
    if not isinstance(detail, dict):
        return None
    task_id = _ref(detail.get("task_id"))
    if decision.get("waiting") == "human" and task_id:
        return "question", task_id
    approval_id = _ref(detail.get("approval_id"))
    if step.get("state") == "waiting_for_approval" and approval_id:
        return "approval", approval_id
    return None


def person_names(user_ids: Iterable[str | None]) -> dict[str, str]:
    from src.repositories import users_repo

    ids = sorted({u for u in user_ids if u})
    if not ids:
        return {}
    rows = users_repo().get_info_by_ids(ids)
    listed = _directory_names([str((row or {}).get("email") or "") for row in rows.values()])
    named: dict[str, str] = {}
    for uid, row in rows.items():
        email = str((row or {}).get("email") or "")
        account = " ".join(str((row or {}).get("name") or "").split())
        name = listed.get(email.lower()) or account or email
        if name:
            named[uid] = name
    return named


def _directory_names(emails: list[str]) -> dict[str, str]:
    from src.directory.resolve import directory_enabled
    from src.repositories import RequiresPostgresBackend, directory_repo

    wanted = sorted({email.lower() for email in emails if email})
    if not wanted or not directory_enabled():
        return {}
    try:
        found = directory_repo().names_by_email(wanted)
    except RequiresPostgresBackend:
        return {}
    return {str(email).lower(): " ".join(str(name).split()) for email, name in found.items() if str(name).strip()}


def _approval_wait(row: dict[str, Any], context: dict[str, Any] | None, caller: str | None) -> dict[str, Any]:
    from src.repositories import workflows_repo
    from src.workflows.approvals import approver_name, visible_to

    you = caller is not None and visible_to(row, context, caller, datetime.now(UTC))
    if row["policy"] == "agent":
        return {"kind": "approval", "who": "agent", "name": approver_name(row), "you": you}
    if row.get("assignee_user_id"):
        return {"kind": "approval", "who": "person", "user": str(row["assignee_user_id"]), "you": you}
    artifact_id = (context or {}).get("artifact_id")
    workflow = workflows_repo().get(str(artifact_id)) if artifact_id else None
    return {"kind": "approval", "who": "owner", "user": (workflow or {}).get("owner_user_id"), "you": you}


def add_waits_for(steps: list[dict[str, Any]], caller: str | None) -> None:
    from src.repositories import workflow_approvals_repo, workflow_human_tasks_repo
    from src.repositories.workflow_human_tasks_pg import may_answer
    from src.workflows.human_tasks import handed_over

    refs = {str(step["id"]): found for step in steps if (found := waiting_on(step))}
    approvals = workflow_approvals_repo()
    contexts = approvals.context_for([ref for kind, ref in refs.values() if kind == "approval"]) if refs else {}
    waits: dict[str, dict[str, Any]] = {}
    for step_id, (kind, ref) in refs.items():
        if kind == "question":
            task = workflow_human_tasks_repo().get(ref)
            if task is not None and task["state"] == "open":
                second = task.get("escalated_to_user_id")
                first = str(task["assignee_user_id"])
                passed = handed_over(task)
                waits[step_id] = {
                    "kind": kind,
                    "who": "person",
                    "user": str(second) if passed else first,
                    "also": str(second) if second is not None and not passed else None,
                    "from": first if passed else None,
                    "you": caller is not None and may_answer(task, caller),
                }
            continue
        row = approvals.get(ref)
        if row is not None and row["state"] == "pending":
            waits[step_id] = _approval_wait(row, contexts.get(ref), caller)
    names = person_names(
        user for wait in waits.values() for user in (wait.get("user"), wait.get("also"), wait.get("from"))
    )
    for step in steps:
        wait = waits.get(str(step["id"]))
        step["waits_for"] = None if wait is None else _shown_wait(wait, names)


def _shown_wait(wait: dict[str, Any], names: dict[str, str]) -> dict[str, Any]:
    name = wait.get("name") or names.get(wait.get("user") or "")
    also = names.get(wait.get("also") or "")
    before = names.get(wait.get("from") or "")
    if name and also:
        name = f"{name} or {also}"
    elif name and before:
        name = f"{name} (handed over from {before})"
    shown = {
        "kind": wait["kind"],
        "who": wait["who"],
        "name": name,
        "you": wait["you"],
    }
    return {**shown, "either": bool(name and also)} if wait["kind"] == "question" else shown
