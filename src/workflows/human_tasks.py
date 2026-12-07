from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError

from src.job_priority import PERSON_STARTED
from src.workflows.actions.common import digest_of
from src.workflows.approvals import (
    approval_ttl,
    decision_fingerprint,
    person_binding_label,
    person_user_id,
    replayed_decision,
)
from src.workflows.dsl import ANSWER_NONE, ESCALATE_ADD, ESCALATE_HAND_OVER, ESCALATE_TO_MANAGER, RUN_STARTER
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
from src.workflows.errors import InvalidAnswer, NotEligible, StepNotStored, TaskClosed
from src.workflows.shorthand import ShorthandError, compile_shorthand
from src.workflows.task_parts import parts_fit

logger = logging.getLogger(__name__)

TASK_KIND = "workflow_task"
TASK_TARGET = "workflow_task"
MESSAGE_KIND = "workflow_message"
ESCALATED_KIND = "workflow_task_escalated"
NOT_ESCALATED_KIND = "workflow_task_not_escalated"
MESSAGE_NOT_STORED = "the message could not be put in the person's Inbox"
PERSON_INACTIVE = "the person this step is for is no longer active in Agnes"
DEFAULT_ANSWER_SCHEMA: dict[str, Any] = {"answer": "string"}
MAX_TASK_CHARS = 10_000
TASK_CUT_RESERVE = 200
TASK_CUT_NOTE = "\n\n[Shortened: the full text has {total:,} characters, the first {kept:,} are shown here.]"
MAX_ANSWER_CHARS = 50_000
MAX_PENDING = 5000
_HUMAN_REF = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")


def _now() -> datetime:
    return datetime.now(UTC)


def _switch_on() -> bool:
    from app.instance_config import get_agent_workflows_works

    return get_agent_workflows_works()


def rendered_task(ctx: StepContext) -> str:
    task = ctx.resolved.get("task")
    if task is None:
        return f"The step {ctx.step_name!r} of the workflow needs your answer."
    if isinstance(task, str):
        return task
    return json.dumps(task, sort_keys=True, default=str, ensure_ascii=False)


def task_text(ctx: StepContext) -> str | None:
    text = rendered_task(ctx)
    if "\x00" in text:
        return None
    if len(text) > MAX_TASK_CHARS:
        kept = MAX_TASK_CHARS - TASK_CUT_RESERVE
        text = text[:kept] + TASK_CUT_NOTE.format(total=len(text), kept=kept)
    return text


def asks_no_answer(body: Mapping[str, Any]) -> bool:
    return body.get("answer") == ANSWER_NONE


def answer_schema_of(body: Mapping[str, Any]) -> dict[str, Any] | None:
    if asks_no_answer(body):
        return {}
    declared = body.get("output_schema")
    if declared is None:
        return dict(DEFAULT_ANSWER_SCHEMA)
    return dict(declared) if isinstance(declared, Mapping) else None


def escalation_of(ctx: StepContext) -> Mapping[str, Any] | None:
    escalate = ctx.body.get("escalate")
    if ctx.mode == "test" or asks_no_answer(ctx.body) or not isinstance(escalate, Mapping):
        return None
    return escalate


def escalation_target(
    ctx: StepContext, task: Mapping[str, Any], escalate: Mapping[str, Any]
) -> tuple[str | None, str | None]:
    from src.people.switch import people_enabled
    from src.repositories import users_repo
    from src.workflows.role_bindings import role_holder_user_id

    first = str(task["assignee_user_id"])
    to = str(escalate.get("to") or "")
    if to == ESCALATE_TO_MANAGER:
        if not people_enabled():
            return None, "a manager is looked up in the People section, which is switched off"
        email = (users_repo().get_by_id(first) or {}).get("email")
        second = role_holder_user_id(ctx, ESCALATE_TO_MANAGER, f"manager:{email}") if email else None
        if second is None:
            return None, f"the People directory names no active manager for {_person_name(first)}"
    else:
        match = _HUMAN_REF.match(to)
        second = person_user_id(ctx, match.group(1)) if match else None
        if second is None:
            label = person_binding_label(ctx, match.group(1)) if match else repr(to)
            return None, f"the binding {label} names nobody with an account here"
    if not _person_is_active(second):
        return None, f"{_person_name(second)} is no longer an active person"
    if second == first:
        return None, f"it would go back to {_person_name(first)}, who was asked first"
    return second, None


def _person_name(user_id: str) -> str:
    from src.workflows.step_waits import person_names

    return person_names([user_id]).get(user_id) or "someone"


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
            if asks_no_answer(ctx.body):
                return self._message(ctx, repo)
            opened = self._open(ctx, repo)
            if isinstance(opened, StepFailed):
                return opened
            task = opened
        return self._outcome(repo, task, ctx)

    def _message(self, ctx: StepContext, repo: Any) -> StepOutcome:
        from src.workflows import notify

        assignee, problem = assignee_for(ctx)
        if assignee is None:
            return StepFailed(error=problem or "no person can get this message")
        if not _person_is_active(assignee):
            return StepFailed(error=PERSON_INACTIVE)
        text = task_text(ctx)
        if text is None:
            return StepFailed(error="the task text holds a NUL character")
        parts = ctx.resolved.get("task_parts")
        whole = len(rendered_task(ctx)) <= MAX_TASK_CHARS
        body = notice_text(ctx, ctx.step_name)
        sent: dict[str, Any] = {}

        def store(conn: Any) -> None:
            try:
                row, _ = repo.open_in(
                    conn,
                    root_run_id=ctx.root_run_id,
                    run_id=ctx.run_id,
                    step_run_id=ctx.step_run_id,
                    step_name=ctx.step_name,
                    assignee_user_id=assignee,
                    authority_epoch=ctx.authority_epoch,
                    task=text,
                    task_parts=parts if whole and parts_fit(parts, MAX_TASK_CHARS) else None,
                    output_schema={},
                    schema_digest=digest_of({}),
                    expires_at=_now() + approval_ttl(),
                    delivered=True,
                )
                sent.update(notice_payload(ctx, row, body))
                stored = notify.store_in(conn, assignee, sent)
            except (OperationalError, InterfaceError):
                raise
            except DBAPIError as exc:
                logger.warning("the message of workflow step %s could not be stored", ctx.step_run_id, exc_info=True)
                raise StepNotStored(MESSAGE_NOT_STORED) from exc
            if not stored:
                raise StepNotStored(MESSAGE_NOT_STORED)

        def tell() -> None:
            if sent:
                notify.publish(assignee, sent)

        return StepDone(output={}, in_txn=store, after_commit=tell)

    def _open(self, ctx: StepContext, repo: Any) -> dict[str, Any] | StepFailed:
        assignee, problem = assignee_for(ctx)
        if assignee is None:
            return StepFailed(error=problem or "no person can answer this step")
        if not _person_is_active(assignee):
            return StepFailed(error=PERSON_INACTIVE)
        text = task_text(ctx)
        if text is None:
            return StepFailed(error="the task text holds a NUL character")
        schema = answer_schema_of(ctx.body)
        if schema is None:
            return StepFailed(error="a human step's output_schema must describe an object")
        try:
            compile_shorthand(schema)
        except ShorthandError as exc:
            return StepFailed(error=f"the output schema is not valid: {exc}")
        expires = _now() + approval_ttl()
        for limit in (ctx.deadline_at, ctx.run_deadline_at):
            if limit is not None and limit < expires:
                expires = limit
        parts = ctx.resolved.get("task_parts")
        whole = len(rendered_task(ctx)) <= MAX_TASK_CHARS
        escalate = escalation_of(ctx)
        escalate_at = _now() + timedelta(hours=int(escalate["after_hours"])) if escalate else None
        row, _ = repo.open(
            root_run_id=ctx.root_run_id,
            run_id=ctx.run_id,
            step_run_id=ctx.step_run_id,
            step_name=ctx.step_name,
            assignee_user_id=assignee,
            authority_epoch=ctx.authority_epoch,
            task=text,
            task_parts=parts if whole and parts_fit(parts, MAX_TASK_CHARS) else None,
            output_schema=schema,
            schema_digest=digest_of(schema),
            expires_at=expires,
            escalate_at=escalate_at if escalate_at is not None and escalate_at < expires else None,
        )
        return row

    def _escalated(self, repo: Any, task: dict[str, Any], ctx: StepContext) -> dict[str, Any]:
        due = task.get("escalate_at")
        if due is None or task.get("escalated_at") is not None or due > _now():
            return task
        escalate = escalation_of(ctx)
        second, problem = (
            escalation_target(ctx, task, escalate)
            if escalate is not None
            else (None, "the step no longer declares an escalation")
        )
        if second is None:
            tell_owner_not_escalated(ctx, task, problem or "nobody could be found")
        repo.escalate(task["id"], now=_now(), to_user_id=second, mode=str((escalate or {}).get("mode") or ESCALATE_ADD))
        return repo.get(task["id"]) or task

    def _outcome(self, repo: Any, task: dict[str, Any], ctx: StepContext) -> StepOutcome:
        state = task["state"]
        if state == "answered":
            return StepDone(output=dict(task["answer"]))
        if state == "delivered":
            return StepDone(output={})
        if state == "open" and task["expires_at"] <= _now():
            if not repo.expire_one(task["id"], _now()):
                current = repo.get(task["id"])
                if current is not None and current["state"] != "open":
                    return self._outcome(repo, current, ctx)
            state = "expired"
        if state == "open":
            task = self._escalated(repo, task, ctx)
            if task["state"] != "open":
                return self._outcome(repo, task, ctx)
            notify_people(ctx, task)
            wake = task["expires_at"]
            if task.get("escalate_at") is not None and task.get("escalated_at") is None:
                wake = min(wake, task["escalate_at"])
            return StepWaiting(
                "human",
                resume_at=wake,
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


def notice_text(ctx: StepContext, step_name: str) -> str:
    from src.workflows.approvals import notice_context, step_title

    context = notice_context(getattr(ctx, "artifact_id", None), step_name, step_title(getattr(ctx, "body", None)))
    return context or f"Step {humanise_step(str(step_name))}"


def _task_title_and_body(ctx: StepContext, task: Mapping[str, Any], label: str) -> tuple[str, str]:
    from src.workflows.approvals import step_title
    from src.workflows.notify import workflow_title

    named = step_title(getattr(ctx, "body", None))
    if not named:
        return f"A workflow step waits for your answer{label}", notice_text(ctx, task["step_name"])
    artifact_id = getattr(ctx, "artifact_id", None)
    workflow = workflow_title(str(artifact_id)) if artifact_id else None
    body = f"{workflow} \u00b7 waits for your answer" if workflow else "Waits for your answer"
    return f"{named}{label}", body


def notice_payload(ctx: StepContext, task: Mapping[str, Any], body: str | None = None) -> dict[str, Any]:
    label = " (test run)" if ctx.mode == "test" else ""
    message = task["state"] == "delivered"
    if message:
        title = f"A workflow sent you a message{label}"
        text = body if body is not None else notice_text(ctx, task["step_name"])
    else:
        title, text = _task_title_and_body(ctx, task, label)
        if body is not None:
            text = body
    return {
        "kind": MESSAGE_KIND if message else TASK_KIND,
        "title": title,
        "body": text,
        "url": f"/workflow-tasks/{task['id']}",
        "event_key": f"workflow-task:{task['id']}:{task['state']}",
        "target_type": TASK_TARGET,
        "target_id": str(task["id"]),
    }


def notify_assignee(ctx: StepContext, task: Mapping[str, Any]) -> None:
    from src.workflows.notify import deliver

    if not deliver(task["assignee_user_id"], notice_payload(ctx, task)):
        logger.warning("the person could not be told about workflow task %s", task["id"])


def handed_over(task: Mapping[str, Any]) -> bool:
    return task.get("escalated_to_user_id") is not None and task.get("escalation_mode") == ESCALATE_HAND_OVER


def notify_people(ctx: StepContext, task: Mapping[str, Any]) -> None:
    from app.notifications import resolve_target_notifications
    from src.workflows.notify import deliver

    second = task.get("escalated_to_user_id")
    first = str(task["assignee_user_id"])
    if not handed_over(task):
        notify_assignee(ctx, task)
    if second is None:
        return
    if handed_over(task):
        resolve_target_notifications(TASK_KIND, TASK_TARGET, str(task["id"]), "Handed over", user_id=first)
    where = notice_text(ctx, task["step_name"])
    shared = {
        "url": f"/workflow-tasks/{task['id']}",
        "target_type": TASK_TARGET,
        "target_id": str(task["id"]),
    }
    asked = deliver(
        str(second),
        {
            **shared,
            "kind": TASK_KIND,
            "title": "A workflow question was escalated to you",
            "body": f"{where} \u00b7 {_person_name(first)} was asked first",
            "event_key": f"workflow-task:{task['id']}:escalated",
        },
    )
    what = (
        f"{_person_name(str(second))} answers it now; nothing more is needed from you"
        if handed_over(task)
        else f"{_person_name(str(second))} can answer it too; the first answer counts"
    )
    told = deliver(
        first,
        {
            **shared,
            "kind": ESCALATED_KIND,
            "title": "Your workflow question was escalated",
            "body": f"{where} \u00b7 {what}",
            "event_key": f"workflow-task:{task['id']}:escalated-told",
        },
    )
    if not (asked and told):
        logger.warning("the escalation of workflow task %s could not be told to everyone", task["id"])


def tell_owner_not_escalated(ctx: StepContext, task: Mapping[str, Any], problem: str) -> None:
    from src.workflows.notify import deliver, workflow_url

    artifact_id = getattr(ctx, "artifact_id", None)
    where = notice_text(ctx, task["step_name"])
    payload = {
        "kind": NOT_ESCALATED_KIND,
        "title": "A workflow question could not be escalated",
        "body": f"{where}: {problem}. The question stays with {_person_name(str(task['assignee_user_id']))}.",
        "event_key": f"workflow-task:{task['id']}:not-escalated",
    }
    if artifact_id:
        payload.update(url=workflow_url(str(artifact_id)), target_type="artifact", target_id=str(artifact_id))
    if not deliver(ctx.owner_user_id, payload):
        logger.warning("the owner could not be told that workflow task %s was not escalated", task["id"])


def install_human_executor() -> None:
    current = registry()
    if not isinstance(current.step_executor("human"), HumanStepExecutor):
        current.register_step("human", HumanStepExecutor())


def escalation_view(row: Mapping[str, Any], viewer_id: str | None) -> dict[str, Any] | None:
    second = row.get("escalated_to_user_id")
    if second is None:
        return None
    return {
        "mode": row.get("escalation_mode") or ESCALATE_ADD,
        "escalated_at": row.get("escalated_at"),
        "first_person": _person_name(str(row["assignee_user_id"])),
        "second_person": _person_name(str(second)),
        "yours": viewer_id is not None and viewer_id == second,
    }


def item_view(
    row: Mapping[str, Any],
    workflow_title: str | None = None,
    step_title: str | None = None,
    final_step: bool = False,
    viewer_id: str | None = None,
) -> dict[str, Any]:
    from src.repositories.workflow_human_tasks_pg import may_answer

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
        "answer_schema": compile_shorthand(row["output_schema"])
        if row["output_schema"]
        else {"type": "object", "properties": {}, "required": [], "additionalProperties": False},
        "test_run": row.get("run_mode") == "test",
        "expires_at": row["expires_at"],
        "created_at": row["created_at"],
        "can_answer": row["state"] == "open"
        and row["expires_at"] > _now()
        and (viewer_id is None or may_answer(dict(row), viewer_id)),
        "escalation": escalation_view(row, viewer_id),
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
            user_id,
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


def workflow_url(user: Any, user_id: str, artifact_id: str | None) -> str | None:
    from urllib.parse import quote

    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo, workflow_authority_repo, workflows_repo
    from src.workflows.exposure import is_instance_owner

    artifact = artifacts_repo().get(artifact_id) if artifact_id else None
    if artifact is None or artifact_id is None:
        return None
    level = effective_level(user, artifact)
    readable = level is not None and at_least(level, "read")
    deputy = artifact.get("status") != "trashed" and workflow_authority_repo().is_active_deputy(
        artifact_id, user_id, _now()
    )
    if not (readable or deputy):
        return None
    owner = (workflows_repo().get(artifact_id) or {}).get("owner_user_id")
    page = "/admin/service-workflows" if owner and is_instance_owner(owner) else "/workflows"
    return f"{page}/{quote(artifact_id, safe='')}"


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
    from src.repositories.workflow_human_tasks_pg import may_view

    repo = workflow_human_tasks_repo()
    row = repo.get(task_id)
    if row is None or not may_view(row, user_id):
        raise NotEligible("no such task")
    context = repo.context_for(task_id) or {}
    artifact = artifacts_repo().get(context["artifact_id"]) if context.get("artifact_id") else None
    view = item_view(
        {**row, **context},
        (artifact or {}).get("title"),
        step_titles([row]).get(str(row["id"])),
        final_steps([row]).get(str(row["id"]), False),
        user_id,
    )
    view["run_url"] = run_url(user, user_id, row) if user is not None else None
    view["workflow_url"] = workflow_url(user, user_id, context.get("artifact_id")) if user is not None else None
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
