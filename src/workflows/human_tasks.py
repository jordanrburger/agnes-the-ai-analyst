from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from src.job_priority import PERSON_STARTED
from src.workflows.actions.common import digest_of
from src.workflows.approvals import (
    approval_ttl,
    decision_fingerprint,
    person_binding_label,
    person_user_id,
    replayed_decision,
)
from src.workflows.dsl import RUN_STARTER
from src.workflows.engine.evaluate import output_problems, reject_unstorable
from src.workflows.engine.executors import (
    AuthorityVerdict,
    StepBlocked,
    StepContext,
    StepDone,
    StepFailed,
    StepOutcome,
    StepWaiting,
    registry,
)
from src.workflows.errors import InvalidAnswer, NotEligible, TaskClosed
from src.workflows.shorthand import ShorthandError, compile_shorthand
from src.workflows.task_parts import parts_fit

logger = logging.getLogger(__name__)

TASK_KIND = "workflow_task"
TASK_TARGET = "workflow_task"
DEFAULT_ANSWER_SCHEMA: dict[str, Any] = {"answer": "string"}
MAX_TASK_CHARS = 10_000
MAX_ANSWER_CHARS = 50_000
MAX_PENDING = 5000
_HUMAN_REF = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")


def _now() -> datetime:
    return datetime.now(UTC)


def _switch_on() -> bool:
    from app.instance_config import get_agent_workflows_works

    return get_agent_workflows_works()


def task_text(ctx: StepContext) -> str | None:
    task = ctx.resolved.get("task")
    if task is None:
        text = f"The step {ctx.step_name!r} of the workflow needs your answer."
    elif isinstance(task, str):
        text = task
    else:
        text = json.dumps(task, sort_keys=True, default=str, ensure_ascii=False)
    if len(text) > MAX_TASK_CHARS or "\x00" in text:
        return None
    return text


def answer_schema_of(body: Mapping[str, Any]) -> dict[str, Any] | None:
    declared = body.get("output_schema")
    if declared is None:
        return dict(DEFAULT_ANSWER_SCHEMA)
    return dict(declared) if isinstance(declared, Mapping) else None


def assignee_for(ctx: StepContext) -> tuple[str | None, str | None]:
    if ctx.mode == "test":
        return (ctx.initiator_user_id or ctx.owner_user_id), None
    human = str(ctx.body.get("human") or "")
    if human == RUN_STARTER:
        if _started_by_person(ctx.initiator_user_id):
            return ctx.initiator_user_id, None
        fallback = ctx.body.get("fallback")
        if fallback is None:
            return ctx.owner_user_id, None
        human = str(fallback)
    match = _HUMAN_REF.match(human)
    if match is None:
        return None, "the human step does not name a person binding"
    user_id = person_user_id(ctx, match.group(1))
    if user_id is None:
        return None, f"the person binding {person_binding_label(ctx, match.group(1))} names nobody Agnes knows"
    return user_id, None


def _started_by_person(user_id: str | None) -> bool:
    from src.repositories import users_repo
    from src.service_accounts import is_person

    return user_id is not None and is_person(users_repo().get_by_id(user_id))


def _person_is_active(user_id: str) -> bool:
    from src.repositories import users_repo

    user = users_repo().get_by_id(user_id)
    return bool(user) and (user or {}).get("active") is not False


class HumanStepExecutor:
    def authorize(self, ctx: StepContext) -> AuthorityVerdict:
        return AuthorityVerdict(True)

    def run(self, ctx: StepContext) -> StepOutcome:
        from src.repositories import workflow_human_tasks_repo

        if ctx.kind != "human":
            return StepFailed(error=f"the human executor cannot run a {ctx.kind} step")
        if not _switch_on():
            return StepBlocked("workflows are switched off")
        repo = workflow_human_tasks_repo()
        task = repo.for_step(ctx.step_run_id)
        if task is None:
            opened = self._open(ctx, repo)
            if isinstance(opened, StepFailed):
                return opened
            task = opened
        return self._outcome(repo, task, ctx)

    def _open(self, ctx: StepContext, repo: Any) -> dict[str, Any] | StepFailed:
        assignee, problem = assignee_for(ctx)
        if assignee is None:
            return StepFailed(error=problem or "no person can answer this step")
        if not _person_is_active(assignee):
            return StepFailed(error="the person this step is for is no longer active in Agnes")
        text = task_text(ctx)
        if text is None:
            return StepFailed(error=f"the task text is longer than {MAX_TASK_CHARS} characters or holds a NUL")
        schema = answer_schema_of(ctx.body)
        if schema is None:
            return StepFailed(error="a human step's output_schema must describe an object")
        try:
            compile_shorthand(schema)
        except ShorthandError as exc:
            return StepFailed(error=f"the output schema is not valid: {exc}")
        expires = _now() + approval_ttl()
        if ctx.deadline_at is not None and ctx.deadline_at < expires:
            expires = ctx.deadline_at
        parts = ctx.resolved.get("task_parts")
        row, _ = repo.open(
            root_run_id=ctx.root_run_id,
            run_id=ctx.run_id,
            step_run_id=ctx.step_run_id,
            step_name=ctx.step_name,
            assignee_user_id=assignee,
            authority_epoch=ctx.authority_epoch,
            task=text,
            task_parts=parts if parts_fit(parts, MAX_TASK_CHARS) else None,
            output_schema=schema,
            schema_digest=digest_of(schema),
            expires_at=expires,
        )
        return row

    def _outcome(self, repo: Any, task: dict[str, Any], ctx: StepContext) -> StepOutcome:
        state = task["state"]
        if state == "answered":
            return StepDone(output=dict(task["answer"]))
        if state == "open" and task["expires_at"] <= _now():
            if not repo.expire_one(task["id"], _now()):
                current = repo.get(task["id"])
                if current is not None and current["state"] != "open":
                    return self._outcome(repo, current, ctx)
            state = "expired"
        if state == "open":
            notify_assignee(ctx, task)
            return StepWaiting(
                "human",
                resume_at=task["expires_at"],
                detail={"task_id": task["id"], "expires_at": task["expires_at"].isoformat()},
            )
        return StepFailed(error=f"the task was {state} before anyone answered it")

    def confirm_stopped(self, ctx: StepContext) -> bool:
        from src.repositories import workflow_human_tasks_repo

        task = workflow_human_tasks_repo().for_step(ctx.step_run_id)
        return task is None or task["state"] != "open"

    def cancel(self, ctx: StepContext) -> None:
        from src.repositories import workflow_human_tasks_repo

        workflow_human_tasks_repo().cancel_for_step(ctx.root_run_id, ctx.step_run_id)


def notify_assignee(ctx: StepContext, task: Mapping[str, Any]) -> None:
    from src.workflows.approvals import notice_context, step_title
    from src.workflows.notify import deliver, workflow_title

    label = " (test run)" if ctx.mode == "test" else ""
    named = step_title(getattr(ctx, "body", None))
    artifact_id = getattr(ctx, "artifact_id", None)
    if named:
        title = f"{named}{label}"
        workflow = workflow_title(str(artifact_id)) if artifact_id else None
        body = f"{workflow} \u00b7 waits for your answer" if workflow else "Waits for your answer"
    else:
        title = f"A workflow step waits for your answer{label}"
        body = notice_context(artifact_id, task["step_name"]) or f"Step {humanise_step(str(task['step_name']))}"
    if not deliver(
        task["assignee_user_id"],
        {
            "kind": TASK_KIND,
            "title": title,
            "body": body,
            "url": f"/workflow-tasks/{task['id']}",
            "event_key": f"workflow-task:{task['id']}:open",
            "target_type": TASK_TARGET,
            "target_id": str(task["id"]),
        },
    ):
        logger.warning("the person could not be told about workflow task %s", task["id"])


def install_human_executor() -> None:
    current = registry()
    if not isinstance(current.step_executor("human"), HumanStepExecutor):
        current.register_step("human", HumanStepExecutor())


def item_view(
    row: Mapping[str, Any],
    workflow_title: str | None = None,
    step_title: str | None = None,
    final_step: bool = False,
) -> dict[str, Any]:
    return {
        "id": row["id"],
        "artifact_id": row.get("artifact_id"),
        "workflow_title": workflow_title,
        "step_title": step_title,
        "final_step": final_step,
        "state": row["state"],
        "run_id": row["run_id"],
        "step": row["step_name"],
        "task": row["task"],
        "task_parts": row.get("task_parts"),
        "answer_schema": compile_shorthand(row["output_schema"]),
        "test_run": row.get("run_mode") == "test",
        "expires_at": row["expires_at"],
        "created_at": row["created_at"],
    }


def list_pending(
    user_id: str, limit: int = 100, artifact_id: str | None = None, q: str | None = None
) -> list[dict[str, Any]]:
    from src.repositories import artifacts_repo, workflow_human_tasks_repo

    terms = fold(q or "").split()
    rows = workflow_human_tasks_repo().pending_for_user(user_id, _now(), MAX_PENDING, artifact_id)
    if terms:
        rows = [r for r in rows if all(t in fold(f"{humanise_step(r['step_name'])} {r['task']}") for t in terms)]
    rows = rows[:limit]
    artifacts = artifacts_repo().get_many(sorted({str(r["artifact_id"]) for r in rows if r.get("artifact_id")}))
    titles = step_titles(rows)
    finals = final_steps(rows)
    return [
        item_view(
            r,
            (artifacts.get(str(r.get("artifact_id"))) or {}).get("title"),
            titles.get(str(r["id"])),
            finals.get(str(r["id"]), False),
        )
        for r in rows
    ]


def final_steps(rows: list[Mapping[str, Any]]) -> dict[str, bool]:
    from src.repositories import workflow_engine_repo, workflow_runs_repo

    definitions: dict[str, dict[str, Any]] = {}
    found: dict[str, bool] = {}
    for row in rows:
        run_id = str(row["run_id"])
        if run_id not in definitions:
            run = workflow_runs_repo().get(run_id) or {}
            pinned = workflow_engine_repo().definition_for(run["activation_id"]) if run.get("activation_id") else None
            definitions[run_id] = (pinned or {}).get("definition") or {}
        steps = definitions[run_id].get("do")
        leaf = str(row["step_name"]).rsplit("/", 1)[-1]
        last = steps[-1] if isinstance(steps, list) and steps else None
        found[str(row["id"])] = isinstance(last, dict) and list(last.keys()) == [leaf]
    return found


def step_titles(rows: list[Mapping[str, Any]]) -> dict[str, str | None]:
    from src.repositories import workflow_engine_repo, workflow_runs_repo
    from src.workflows.approvals import step_title
    from src.workflows.definition_view import step_body

    definitions: dict[str, dict[str, Any]] = {}
    found: dict[str, str | None] = {}
    for row in rows:
        run_id = str(row["run_id"])
        if run_id not in definitions:
            run = workflow_runs_repo().get(run_id) or {}
            pinned = workflow_engine_repo().definition_for(run["activation_id"]) if run.get("activation_id") else None
            definitions[run_id] = (pinned or {}).get("definition") or {}
        leaf = str(row["step_name"]).rsplit("/", 1)[-1]
        found[str(row["id"])] = step_title(step_body(definitions[run_id], leaf))
    return found


def run_url(user: Any, user_id: str, row: Mapping[str, Any]) -> str | None:
    from urllib.parse import quote

    from src.workflows.engine.runs import RunRefused, authorize_run, run_for
    from src.workflows.exposure import is_instance_owner

    try:
        root = run_for(str(row["root_run_id"]))
        authorize_run(user, root, user_id, deputy_may_view=True)
    except RunRefused:
        return None
    page = "/admin/service-workflows" if is_instance_owner(root["owner_user_id"]) else "/workflows"
    return f"{page}/{quote(str(root['artifact_id']), safe='')}?tab=runs&run={quote(str(root['id']), safe='')}"


def fold(text: str) -> str:
    stripped = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return stripped.lower()


def humanise_step(name: str) -> str:
    return name.replace("_", " ").replace("-", " ")


def given_answer(row: Mapping[str, Any]) -> dict[str, Any] | None:
    if row.get("state") != "answered":
        return None
    given = row.get("answer")
    if isinstance(given, str):
        try:
            given = json.loads(given)
        except ValueError:
            return None
    return given if isinstance(given, dict) else None


def view_task(task_id: str, user_id: str, user: Any = None) -> dict[str, Any]:
    from src.repositories import artifacts_repo, workflow_human_tasks_repo

    repo = workflow_human_tasks_repo()
    row = repo.get(task_id)
    if row is None or row["assignee_user_id"] != user_id:
        raise NotEligible("no such task")
    context = repo.context_for(task_id) or {}
    artifact = artifacts_repo().get(context["artifact_id"]) if context.get("artifact_id") else None
    view = item_view(
        {**row, **context},
        (artifact or {}).get("title"),
        step_titles([row]).get(str(row["id"])),
        final_steps([row]).get(str(row["id"]), False),
    )
    view["run_url"] = run_url(user, user_id, row) if user is not None else None
    view["answer"] = given_answer(row)
    return view


def answer_problems(task: Mapping[str, Any], answer: Any) -> list[str]:
    problem = reject_unstorable(answer)
    if problem:
        return [problem]
    if not isinstance(answer, dict):
        return ["the answer must be an object"]
    dumped = json.dumps(answer, ensure_ascii=False)
    if len(dumped) > MAX_ANSWER_CHARS:
        return [f"the answer is longer than {MAX_ANSWER_CHARS} characters"]
    if "\\u0000" in json.dumps(answer):
        return ["the answer holds a NUL character"]
    return output_problems(task["output_schema"], answer)


def answer_task(*, task_id: str, user_id: str, answer: Any, idempotency_key: str | None = None) -> dict[str, Any]:
    from src.repositories import workflow_human_tasks_repo

    repo = workflow_human_tasks_repo()

    def check(row: dict[str, Any]) -> None:
        problems = answer_problems(row, answer)
        if problems:
            raise InvalidAnswer("the answer does not fit: " + "; ".join(problems[:3]))

    fingerprint = decision_fingerprint(answer)
    try:
        row = repo.answer(
            task_id,
            user_id=user_id,
            answer=answer,
            now=_now(),
            check=check,
            idempotency_key=idempotency_key,
            idempotency_fingerprint=fingerprint,
        )
    except TaskClosed:
        replay = replayed_decision(repo.get(task_id), user_id, idempotency_key, fingerprint, "answered_by_user_id")
        if replay is None:
            raise
        return {**replay, "state": "answered"}
    wake_run(row["root_run_id"])
    resolve_notices([row["id"]], "Answered")
    return row


def wake_run(root_run_id: str) -> None:
    try:
        from src.workflows.engine.jobs import kick_run

        kick_run(root_run_id, priority=PERSON_STARTED)
    except Exception:
        logger.warning("the run %s could not be woken after a task was answered", root_run_id, exc_info=True)


def resolve_notices(task_ids: list[str], resolution: str) -> None:
    from app.notifications import resolve_target_notifications

    for task_id in task_ids:
        resolve_target_notifications(TASK_KIND, TASK_TARGET, task_id, resolution)


def close_stale_notices(limit: int = 200) -> int:
    from src.repositories import workflow_human_tasks_repo

    closed = workflow_human_tasks_repo().closed_with_open_notice(limit)
    for state, ids in closed.items():
        resolve_notices(ids, state.capitalize())
    return sum(len(ids) for ids in closed.values())
