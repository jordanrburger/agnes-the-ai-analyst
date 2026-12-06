from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from src.job_priority import PERSON_STARTED
from src.repositories.workflow_engine_pg import OpenRunExists
from src.workflows import form as form_rules
from src.workflows import jira_events
from src.workflows.engine.coordinator import OPEN_STATES, TERMINAL_STATES, rerun_key, step_names
from src.workflows.engine.jobs import kick_run
from src.workflows.errors import ActivationInactive, ReplayRefused, SeedNotAllowed, WorkflowError, WorkflowPaused
from src.workflows.rework import steps_in_rework

INTERNAL_STEP_SUFFIXES = (":iter",)
INTERNAL_STEPS = ("__input",)


class RunRefused(WorkflowError):
    status = 409

    def __init__(self, code: str, message: str, status: int = 409, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retry_after = retry_after
        self.run_id: str | None = None


def _workflow(artifact_id: str) -> dict[str, Any]:
    from src.repositories import workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise RunRefused("not_a_workflow", "this artifact is not a workflow", 404)
    return workflow


def _active(artifact_id: str) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo

    activation = workflow_activations_repo().get_active(artifact_id)
    if activation is None:
        raise RunRefused("not_activated", "this workflow has no active version; activate one first")
    return activation


def _budget_cap(activation: dict[str, Any]) -> Decimal | None:
    from src.repositories import workflows_repo

    version = workflows_repo().get_version(activation["artifact_id"], activation["version_number"])
    usd = ((version or {}).get("definition") or {}).get("budget", {}).get("usd")
    return Decimal(str(usd)) if usd is not None else None


def _active_definition(activation: dict[str, Any]) -> dict[str, Any]:
    from src.repositories import workflows_repo

    version = workflows_repo().get_version(activation["artifact_id"], activation["version_number"])
    return (version or {}).get("definition") or {}


def _test_input(definition: dict[str, Any], raw_input: Any, seeded: bool) -> dict[str, Any] | None:
    schema = form_rules.schema_for(definition)
    if seeded:
        if raw_input is not None:
            raise RunRefused("invalid_request", "a test run from a saved run keeps that run's input; send none", 422)
        return None
    if schema is None:
        if raw_input is not None:
            raise RunRefused("invalid_request", "this workflow does not start from a form; send no input", 422)
        return None
    if raw_input is None:
        raise RunRefused(
            "input_required", "this workflow starts from a form; send the input a submission would carry", 422
        )
    cleaned, problems = form_rules.clean_input(schema, raw_input)
    if cleaned is None:
        raise RunRefused("invalid_input", "; ".join(problems), 422)
    return cleaned


def _require_owner(workflow: dict[str, Any], caller_user_id: str, principal: Any, operation: str) -> None:
    from src.workflows.operators import resolve_operator

    try:
        operator = resolve_operator(caller_user_id, workflow["artifact_id"], operation, principal=principal)
    except WorkflowError as exc:
        raise RunRefused("not_owner", "only the workflow's owner starts a run", 403) from exc
    if not operator.has_owner_authority:
        raise RunRefused("not_owner", "only the workflow's owner starts a run", 403)


def may_test_versions(user: Any, workflow: dict[str, Any] | None, caller_user_id: str) -> bool:
    if workflow is None:
        return False
    try:
        _require_tester(workflow, caller_user_id, user, editors=True)
    except RunRefused:
        return False
    return True


def editor_version_refusal(
    workflow: dict[str, Any], version_number: int, saved_by: str | None, activated: bool
) -> str | None:
    if activated or (saved_by is not None and saved_by == workflow.get("owner_user_id")):
        return None
    return (
        f"a test reads with the owner's access, so an Editor tests only a version the owner saved or one that was "
        f"activated; ask the owner to test version {version_number} or to save it"
    )


def version_test_refusals(
    user: Any, workflow: dict[str, Any] | None, caller_user_id: str, versions: list[dict[str, Any]]
) -> dict[int, str]:
    if workflow is None:
        return {}
    try:
        tester = _require_tester(workflow, caller_user_id, user, editors=True)
    except RunRefused:
        return {}
    if tester != "editor":
        return {}
    refusals: dict[int, str] = {}
    for version in versions:
        number = int(version["version_number"])
        reason = editor_version_refusal(
            workflow, number, version.get("created_by"), version.get("last_activation") is not None
        )
        if reason is not None:
            refusals[number] = reason
    return refusals


def _require_editor_may_test(workflow: dict[str, Any], version_number: int) -> None:
    from src.repositories import workflow_activations_repo, workflows_repo

    version = workflows_repo().get_version(workflow["artifact_id"], version_number)
    if version is None:
        return
    activated = bool(workflow_activations_repo().latest_for_versions(workflow["artifact_id"], [version_number]))
    reason = editor_version_refusal(workflow, version_number, version.get("created_by"), activated)
    if reason is not None:
        raise RunRefused("owner_must_test", reason, 403)


def _require_tester(workflow: dict[str, Any], caller_user_id: str, principal: Any, *, editors: bool) -> str:
    from app.artifacts.access import PRINCIPAL_TYPES, at_least
    from src.workflows import exposure

    try:
        _require_owner(workflow, caller_user_id, principal, "test_run")
        return "owner"
    except RunRefused:
        if not editors or exposure.is_instance_workflow(workflow) or isinstance(principal, PRINCIPAL_TYPES):
            raise
    if not at_least(_level(principal, workflow["artifact_id"]), "manage"):
        raise RunRefused("not_owner", "only the workflow's owner or one of its Editors starts a test run", 403)
    return "editor"


def _start_version_test(
    *,
    caller_user_id: str,
    artifact_id: str,
    version_number: int,
    idempotency_key: str | None,
    input_value: Any,
) -> dict[str, Any]:
    import json
    from datetime import UTC

    from src.repositories import workflow_runs_repo, workflows_repo
    from src.workflows.errors import ActivationConflict, EpochMismatch, PayloadConflict
    from src.workflows.readiness import readiness

    version = workflows_repo().get_version(artifact_id, version_number)
    if version is None:
        raise RunRefused("version_not_found", f"this workflow has no version {version_number}", 404)
    definition = version.get("definition") or {}
    test_input = _test_input(definition, input_value, False)
    report = readiness(artifact_id, version_number, probe=True)
    simulated = sum(1 for check in report.checks if check.code == "app_not_runnable" and check.status == "red")
    blocking = report.blocking_count - simulated
    if blocking or not report.checks or report.digest is None or report.authority_epoch is None:
        count = blocking or 1
        raise RunRefused(
            "not_ready",
            f"version {version_number} is not ready to test: its readiness check lists {count} "
            f"{'problem' if count == 1 else 'problems'} to fix first",
        )
    stamp = datetime.now(UTC).isoformat()
    grouped = {item["acknowledgement_id"]: item["text"] for item in report.disclosure.get("acknowledgements") or []}
    disclosure = [
        {
            "pair_id": pair["pair_id"],
            "acknowledgement_id": pair.get("acknowledgement_id"),
            "acknowledgement_text": grouped.get(pair.get("acknowledgement_id") or ""),
            "source": pair["source"],
            "destination": pair["destination"],
            "text": pair["text"],
            "shown_to": caller_user_id,
            "at": stamp,
        }
        for pair in report.disclosure["acknowledgements_required"]
    ]
    usd = (definition.get("budget") or {}).get("usd")
    try:
        run, created = workflow_runs_repo().create_version_test_run(
            artifact_id=artifact_id,
            version_number=version_number,
            expected_digest=report.digest,
            expected_epoch=report.authority_epoch,
            initiator_user_id=caller_user_id,
            pins=json.loads(json.dumps(report.pins, default=str)),
            execution_snapshot=json.loads(json.dumps(report.execution_snapshot, default=str)),
            disclosure=json.loads(json.dumps(disclosure, default=str)),
            trigger_key=f"test:{idempotency_key}" if idempotency_key else None,
            budget_cap_usd=Decimal(str(usd)) if usd is not None else None,
            input_value=test_input,
        )
    except WorkflowPaused as exc:
        raise RunRefused("workflow_paused", exc.message) from exc
    except (EpochMismatch, PayloadConflict) as exc:
        raise RunRefused("readiness_changed", f"{exc.message}; try again") from exc
    except ActivationConflict as exc:
        raise RunRefused("not_ready", exc.message) from exc
    except ActivationInactive as exc:
        raise RunRefused("activation_inactive", exc.message) from exc
    kick_run(run["id"], priority=PERSON_STARTED)
    return {**run, "created": created}


def _refuse_ungranted_job(workflow: dict[str, Any], activation: dict[str, Any], trigger_key: str | None) -> None:
    from src.repositories import workflow_runs_repo
    from src.workflows import exposure, job_grants

    if not exposure.is_instance_workflow(workflow):
        return
    if trigger_key is not None and workflow_runs_repo().find_by_trigger(activation["id"], "manual", trigger_key):
        return
    refusal = job_grants.start_refusal(str(activation["artifact_id"]), _active_definition(activation))
    if refusal is not None:
        raise RunRefused(*refusal)


def start_run(
    *,
    caller_user_id: str,
    artifact_id: str,
    idempotency_key: str | None = None,
    principal: Any = None,
    expected_activation_id: str | None = None,
) -> dict[str, Any]:
    from src.repositories import workflow_runs_repo

    workflow = _workflow(artifact_id)
    _require_owner(workflow, caller_user_id, principal, "start_run")
    activation = _active(artifact_id)
    if expected_activation_id is not None and expected_activation_id != activation["id"]:
        raise RunRefused("version_changed", "the workflow's active version changed; reload and retry", 409)
    if form_rules.declares_form(_active_definition(activation)):
        raise RunRefused("form_required", "this workflow starts from its form; submit the form instead")
    trigger_key = f"live:{idempotency_key}" if idempotency_key else None
    _refuse_ungranted_job(workflow, activation, trigger_key)
    try:
        run, created = workflow_runs_repo().create_root_run(
            activation_id=activation["id"],
            initiator_user_id=caller_user_id,
            trigger_kind="manual",
            trigger_key=trigger_key,
            mode="live",
            budget_cap_usd=_budget_cap(activation),
        )
    except WorkflowPaused as exc:
        raise RunRefused("workflow_paused", exc.message) from exc
    except ActivationInactive as exc:
        raise RunRefused("activation_inactive", exc.message) from exc
    except OpenRunExists as exc:
        raise RunRefused(OpenRunExists.code, exc.message) from exc
    kick_run(run["id"], priority=PERSON_STARTED)
    return {**run, "created": created}


def start_test_run(
    *,
    user: Any,
    caller_user_id: str,
    artifact_id: str,
    from_step: str | None = None,
    seed_run_id: str | None = None,
    idempotency_key: str | None = None,
    input_value: Any = None,
    replay_run_id: str | None = None,
    expected_activation_id: str | None = None,
    version_number: int | None = None,
) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo, workflow_runs_repo, workflows_repo
    from src.workflows import service as workflow_service

    workflow = _workflow(artifact_id)
    plain = from_step is None and seed_run_id is None and replay_run_id is None
    if version_number is not None and not plain:
        raise RunRefused(
            "invalid_request", "version cannot be combined with from_step, seed_run_id or replay_run_id", 422
        )
    if expected_activation_id is not None and version_number is not None:
        raise RunRefused("invalid_request", "expected_activation_id cannot be combined with version", 422)
    tester = _require_tester(workflow, caller_user_id, user, editors=plain)
    if tester == "editor" and version_number is not None:
        _require_editor_may_test(workflow, version_number)
    current = workflow_activations_repo().get_active(artifact_id)
    if version_number is not None and (current is None or int(current["version_number"]) != version_number):
        return _start_version_test(
            caller_user_id=caller_user_id,
            artifact_id=artifact_id,
            version_number=version_number,
            idempotency_key=idempotency_key,
            input_value=input_value,
        )
    if current is None and plain:
        raise RunRefused("not_activated", "this workflow has no active version; name a saved version to test")
    activation = _active(artifact_id)
    if (from_step is None) != (seed_run_id is None):
        raise RunRefused("invalid_request", "from_step and seed_run_id go together", 422)
    if replay_run_id is not None and seed_run_id is not None:
        raise RunRefused("invalid_request", "replay_run_id cannot be combined with from_step or seed_run_id", 422)
    if expected_activation_id is not None and seed_run_id is not None:
        raise RunRefused("invalid_request", "expected_activation_id cannot be combined with from_step", 422)
    if expected_activation_id is not None and expected_activation_id != activation["id"]:
        raise RunRefused("version_changed", "the workflow's active version changed; reload and retry", 409)
    test_input = _test_input(
        _active_definition(activation), input_value, seed_run_id is not None or replay_run_id is not None
    )
    try:
        if replay_run_id is not None:
            run, created = workflow_service.start_replay_test_run(
                user=user,
                activation_id=activation["id"],
                source_run_id=replay_run_id,
                trigger_key=f"replay:{replay_run_id}:{idempotency_key or uuid.uuid4().hex}",
                budget_cap_usd=_budget_cap(activation),
                expected_activation_id=expected_activation_id,
            )
        elif seed_run_id is None:
            run, created = workflow_runs_repo().create_root_run(
                activation_id=activation["id"],
                initiator_user_id=caller_user_id,
                trigger_kind="manual",
                trigger_key=f"test:{idempotency_key}" if idempotency_key else None,
                mode="test",
                budget_cap_usd=_budget_cap(activation),
                input_value=test_input,
            )
        else:
            version = workflows_repo().get_version(artifact_id, activation["version_number"])
            definition = (version or {}).get("definition") or {}
            if from_step not in step_names(definition):
                raise RunRefused("unknown_step", f"the active version has no step {from_step!r}", 422)
            if from_step in steps_in_rework(definition):
                raise RunRefused(
                    "step_in_rework",
                    f"{from_step!r} is inside a rework block: start at the block or before it",
                    422,
                )
            seed = workflow_runs_repo().get(seed_run_id)
            if seed is None or seed["artifact_id"] != artifact_id or seed["parent_run_id"] is not None:
                raise RunRefused("seed_not_allowed", "the saved run belongs to another workflow", 403)
            seed_activation = workflow_service_activation(seed["activation_id"])
            if seed_activation is None or seed_activation["definition_digest"] != activation["definition_digest"]:
                raise RunRefused("seed_version_mismatch", "the saved run used another version of the workflow")
            run, created = workflow_service.start_seeded_test_run(
                user=user,
                activation_id=activation["id"],
                seed_run_id=seed_run_id,
                trigger_key=rerun_key(from_step, idempotency_key or uuid.uuid4().hex),
            )
    except SeedNotAllowed as exc:
        raise RunRefused("seed_not_allowed", exc.message, 403) from exc
    except ReplayRefused as exc:
        raise RunRefused(exc.code, exc.message, exc.status) from exc
    except WorkflowPaused as exc:
        raise RunRefused("workflow_paused", exc.message) from exc
    except ActivationInactive as exc:
        if expected_activation_id is not None and _current_activation_id(artifact_id) != expected_activation_id:
            raise RunRefused("version_changed", "the workflow's active version changed; reload and retry", 409) from exc
        raise RunRefused("activation_inactive", exc.message) from exc
    kick_run(run["id"], priority=PERSON_STARTED)
    return {**run, "created": created}


def _current_activation_id(artifact_id: str) -> str | None:
    from src.repositories import workflow_activations_repo

    activation = workflow_activations_repo().get_active(artifact_id)
    return activation["id"] if activation else None


def workflow_service_activation(activation_id: str) -> dict[str, Any] | None:
    from src.repositories import workflow_activations_repo

    return workflow_activations_repo().get(activation_id)


def run_for(run_id: str) -> dict[str, Any]:
    from src.repositories import workflow_runs_repo

    run = workflow_runs_repo().get(run_id)
    if run is None:
        raise RunRefused("run_not_found", "no such run", 404)
    return run


def _level(user: Any, artifact_id: str) -> str | None:
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo

    artifact = artifacts_repo().get(artifact_id)
    return effective_level(user, artifact) if artifact else None


def deputy_of(artifact_id: str, user_id: str) -> bool:
    from datetime import UTC

    from src.repositories import artifacts_repo, workflow_authority_repo

    artifact = artifacts_repo().get(artifact_id)
    if artifact is None or artifact.get("status") == "trashed":
        return False
    return workflow_authority_repo().is_active_deputy(artifact_id, user_id, datetime.now(UTC))


def authorize_run(
    user: Any,
    run: dict[str, Any],
    caller_user_id: str,
    *,
    whole_tree: bool = False,
    deputy_may_view: bool = False,
) -> dict[str, Any]:
    from app.artifacts.access import PRINCIPAL_TYPES, at_least
    from src.workflows import exposure

    root = run if run["id"] == run["root_run_id"] else run_for(run["root_run_id"])
    level = _level(user, root["artifact_id"])
    is_person = not isinstance(user, PRINCIPAL_TYPES)
    deputy = deputy_may_view and is_person and deputy_of(root["artifact_id"], caller_user_id)
    if level is None and not deputy:
        raise RunRefused("run_not_found", "no such run", 404)
    if exposure.is_instance_owner(root["owner_user_id"]) and not exposure.is_instance_admin(user, stopping=True):
        raise RunRefused("insufficient_level", "only an admin operates a service workflow", 403)
    submitted_by_other = root["trigger_kind"] == "form" and root["initiator_user_id"] != root["owner_user_id"]
    if not (
        at_least(level, "manage")
        or deputy
        or (
            is_person
            and not submitted_by_other
            and root["initiator_user_id"] is not None
            and caller_user_id == root["initiator_user_id"]
        )
    ):
        raise RunRefused("insufficient_level", "only an Editor or the person who started the run may do this", 403)
    if whole_tree:
        from src.repositories import workflow_engine_repo

        for artifact_id in {r["artifact_id"] for r in workflow_engine_repo().tree(root["id"])} - {root["artifact_id"]}:
            if not at_least(_level(user, artifact_id), "manage"):
                raise RunRefused(
                    "insufficient_level", "this run includes a workflow you may not open as an Editor", 403
                )
    return root


def cancel_run(*, user: Any, caller_user_id: str, run_id: str) -> dict[str, Any]:
    from src.repositories import workflow_runs_repo

    run = run_for(run_id)
    try:
        root = authorize_run(user, run, caller_user_id)
    except RunRefused as exc:
        if exc.code == "run_not_found" and _opens_run(user, caller_user_id, run):
            raise RunRefused(
                "insufficient_level",
                "only an Editor of the workflow or the person who started the run can stop it",
                403,
            ) from None
        raise
    root_id = root["id"]
    if root["state"] in TERMINAL_STATES:
        return {"run_id": root_id, "state": root["state"], "already_finished": True}
    workflow_runs_repo().request_cancel(root_id)
    kick_run(root_id, priority=PERSON_STARTED)
    return {"run_id": root_id, "state": "cancelling", "already_finished": False}


def _opens_run(user: Any, caller_user_id: str, run: dict[str, Any]) -> bool:
    try:
        authorize_run(user, run, caller_user_id, deputy_may_view=True)
    except RunRefused:
        return can_settle_any(user, caller_user_id, run)
    return True


def list_runs(
    *,
    artifact_id: str,
    limit: int = 50,
    before: str | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    status_groups: tuple[str, ...] | None = None,
    mode: str | None = None,
    definition_version: int | None = None,
) -> list[dict[str, Any]]:
    from src.repositories import workflow_runs_repo
    from src.workflows.engine import console

    rows = workflow_runs_repo().list_for_artifact(
        artifact_id,
        limit,
        before,
        since=since,
        until=until,
        status_groups=status_groups,
        mode=mode,
        definition_version=definition_version,
    )
    return console.enrich_list([_summary(r) for r in rows])


def _summary(run: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "artifact_id",
        "activation_id",
        "mode",
        "state",
        "trigger_kind",
        "owner_user_id",
        "initiator_user_id",
        "seeded_from_run_id",
        "parent_run_id",
        "replayed_from_run_id",
        "replay_context",
        "rerun_of_run_id",
        "error",
        "error_code",
        "cancel_requested_at",
        "created_at",
        "started_at",
        "finished_at",
        "definition_version",
    )
    started_from = "jira" if jira_events.started_by_jira(run.get("trigger_kind"), run.get("trigger_key")) else None
    return {k: run.get(k) for k in keys} | {"started_from": started_from}


def inspect_run(*, user: Any, caller_user_id: str, run_id: str) -> dict[str, Any]:
    run = run_for(run_id)
    try:
        return _inspect_full(user=user, caller_user_id=caller_user_id, run_id=run_id)
    except RunRefused:
        reduced = _settle_view(user, caller_user_id, run)
        if reduced is None:
            if _was_settler(user, caller_user_id, run):
                raise RunRefused("nothing_to_settle", "Nothing here needs your answer any more.", 403) from None
            raise
        return reduced


def _was_settler(user: Any, caller_user_id: str, run: dict[str, Any]) -> bool:
    from app.artifacts.access import PRINCIPAL_TYPES
    from src.repositories import workflow_engine_repo
    from src.workflows.reconcile import role_for

    if isinstance(user, PRINCIPAL_TYPES):
        return False
    engine = workflow_engine_repo()
    artifacts = {r["id"]: r["artifact_id"] for r in engine.tree(run["root_run_id"])}
    return any(
        role_for(caller_user_id, artifacts[i["run_id"]], i) is not None
        for i in engine.invocations_for_root(run["root_run_id"])
        if i["state"] != "planned"
    )


def can_settle_any(user: Any, caller_user_id: str, run: dict[str, Any]) -> bool:
    return _settle_view(user, caller_user_id, run) is not None or _was_settler(user, caller_user_id, run)


def _settle_view(user: Any, caller_user_id: str, run: dict[str, Any]) -> dict[str, Any] | None:
    from app.artifacts.access import PRINCIPAL_TYPES
    from src.repositories import workflow_engine_repo
    from src.workflows.reconcile import can_reconcile

    if isinstance(user, PRINCIPAL_TYPES):
        return None
    engine = workflow_engine_repo()
    root_id = run["root_run_id"]
    tree = engine.tree(root_id)
    artifacts = {r["id"]: r["artifact_id"] for r in tree}
    mine = [
        i
        for i in engine.invocations_for_root(root_id)
        if i["state"] == "outcome_unknown" and can_reconcile(caller_user_id, artifacts[i["run_id"]], i, user)
    ]
    if not mine:
        return None
    root = tree[0]
    keys = ("id", "run_id", "contract_name", "effect", "state", "payload_hash", "destination_digest", "created_at")
    return {
        "reduced": True,
        "run": _summary(root)
        | {
            "error": None,
            "error_code": None,
            "initiator_user_id": None,
            "replayed_from_run_id": None,
            "replay_context": None,
        },
        "runs": [],
        "steps": [],
        "invocations": [
            {k: i.get(k) for k in keys}
            | {
                "attempts": [],
                "receipts": [
                    {k: r.get(k) for k in ("id", "state", "provider_ref", "recorded_at")} for r in i["receipts"]
                ],
                "can_reconcile": True,
            }
            for i in mine
        ],
        "paths": {},
    }


def _inspect_full(*, user: Any, caller_user_id: str, run_id: str) -> dict[str, Any]:
    from app.artifacts.access import PRINCIPAL_TYPES, at_least
    from src.repositories import workflow_engine_repo
    from src.workflows.reconcile import can_reconcile

    run = run_for(run_id)
    authorize_run(user, run, caller_user_id, deputy_may_view=True)
    root_id = run["root_run_id"]
    engine = workflow_engine_repo()
    from src.workflows.engine import console

    snapshot = engine.snapshot(root_id, console=True)
    tree = snapshot["tree"]
    seen = {r["id"] for r in tree}
    for artifact_id in {r["artifact_id"] for r in tree} - {tree[0]["artifact_id"]}:
        if not at_least(_level(user, artifact_id), "manage"):
            raise RunRefused("insufficient_level", "this run includes a workflow you may not open as an Editor", 403)
    steps = [s for s in snapshot["steps"] if s["run_id"] in seen]
    artifacts = {r["id"]: r["artifact_id"] for r in tree}
    is_person = not isinstance(user, PRINCIPAL_TYPES)
    asked = _approvals_by_invocation(root_id)
    invocations = [
        i
        | {
            "can_reconcile": is_person and can_reconcile(caller_user_id, artifacts[i["run_id"]], i, user),
            "approvals": asked.get(i["id"], []),
        }
        for i in snapshot["invocations"]
        if i["run_id"] in seen
    ]
    definitions = {}
    for tree_run in tree:
        row = (
            snapshot["definition"]
            if tree_run["id"] == tree[0]["id"]
            else engine.definition_for(tree_run["activation_id"])
        )
        definitions[tree_run["id"]] = (row or {}).get("definition") or {}
    shown = [s for s in steps if not internal_step(s["step_path"])]
    bodies = {run_id: _step_bodies(definition) for run_id, definition in definitions.items()}
    result: dict[str, Any] = {
        "run": _summary(tree[0]),
        "runs": [_summary(r) | {"parent_run_id": r["parent_run_id"], "depth": r["depth"]} for r in tree],
        "steps": [
            _step_view(s)
            | {
                "agent_text_fields": agent_text_fields(
                    bodies.get(s["run_id"], {}).get(s["step_path"]), s.get("output")
                ),
                "answer_schema": person_answer_schema(bodies.get(s["run_id"], {}).get(s["step_path"])),
                "person_step": is_person_step(bodies.get(s["run_id"], {}).get(s["step_path"])),
            }
            for s in shown
        ],
        "invocations": invocations,
        "paths": paths_report(tree, definitions, steps, tree[0]["mode"]),
    }
    result["console"] = console.detail_view(snapshot, shown, invocations)
    from src.workflows.engine.rerun import rerun_view

    result["console"]["rerun"] = rerun_view(
        user, caller_user_id, tree[0], tree, steps, snapshot["definition"], snapshot["invocations"]
    )
    if not at_least(_level(user, tree[0]["artifact_id"]), "read"):
        result["console"]["definition"] = None
        result["console"]["agent_runs"] = {}
        for step in result["steps"]:
            if artifacts.get(step["run_id"]) == tree[0]["artifact_id"]:
                step["answer_schema"] = None
    return result


APPROVAL_KEYS = (
    "id",
    "stage",
    "policy",
    "state",
    "owner_routed",
    "approver_agent_id",
    "decided_via",
    "decided_at",
    "decision_reason",
    "decision_code",
    "escalated_from",
    "expires_at",
)


def _approvals_by_invocation(root_run_id: str) -> dict[str, list[dict[str, Any]]]:
    from src.repositories import workflow_approvals_repo

    out: dict[str, list[dict[str, Any]]] = {}
    for row in workflow_approvals_repo().for_root(root_run_id):
        out.setdefault(row["invocation_id"], []).append({key: row.get(key) for key in APPROVAL_KEYS})
    return out


def internal_step(step_path: str) -> bool:
    return step_path in INTERNAL_STEPS or step_path.endswith(INTERNAL_STEP_SUFFIXES)


def _step_bodies(definition: dict[str, Any]) -> dict[str, Any]:
    from src.workflows.validator import iter_steps

    found: dict[str, Any] = {}
    for name, body in iter_steps(definition.get("do") or []):
        found.setdefault(name, body)
    return found


def agent_text_fields(body: Any, output: Any) -> list[str] | None:
    if not isinstance(body, dict) or "agent" not in body:
        return None
    schema = body.get("output_schema")
    if not isinstance(schema, dict) or not isinstance(output, dict):
        return []
    names = [
        key.removesuffix("?")
        for key, kind in schema.items()
        if isinstance(key, str) and isinstance(kind, str) and kind.strip() == "string"
    ]
    return [name for name in names if isinstance(output.get(name), str)]


def is_person_step(body: Any) -> bool:
    from src.workflows.human_tasks import asks_no_answer

    return isinstance(body, dict) and "human" in body and not asks_no_answer(body)


def person_answer_schema(body: Any) -> dict[str, Any] | None:
    from src.workflows.human_tasks import answer_schema_of
    from src.workflows.shorthand import ShorthandError, compile_shorthand

    if not is_person_step(body):
        return None
    schema = answer_schema_of(body)
    if not schema:
        return None
    try:
        return compile_shorthand(schema)
    except ShorthandError:
        return None


def _step_view(step: dict[str, Any]) -> dict[str, Any]:
    keys = (
        "id",
        "run_id",
        "step_path",
        "branch",
        "iteration",
        "state",
        "attempts",
        "max_attempts",
        "decision",
        "output",
        "output_digest",
        "agent_run_id",
        "deadline_at",
        "started_at",
        "finished_at",
    )
    return {k: step.get(k) for k in keys}


def paths_report(
    runs: list[dict[str, Any]], definitions: dict[str, dict[str, Any]], steps: list[dict[str, Any]], mode: str
) -> dict[str, Any]:
    owners = {r["id"]: r for r in runs}

    def label(run_id: str, name: str) -> str:
        run = owners[run_id]
        return name if run["depth"] == 0 else f"{run['artifact_id']}:{name}"

    names = {
        label(run["id"], name)
        for run in runs
        for name in (step_names(definitions.get(run["id"]) or {}) if definitions.get(run["id"]) else [])
    }
    shown = [s for s in steps if not internal_step(s["step_path"]) and s["run_id"] in owners]
    ran = {
        label(s["run_id"], s["step_path"])
        for s in shown
        if s["state"] != "pending" and not (s["state"] == "cancelled" and s.get("output") is None)
    }

    def flagged(key: str) -> list[str]:
        return sorted({label(s["run_id"], s["step_path"]) for s in shown if (s["decision"] or {}).get(key)})

    return {
        "mode": mode,
        "exercised": sorted(ran & names),
        "not_exercised": sorted(names - ran),
        "simulated_writes": flagged("simulated"),
        "seeded": flagged("seeded"),
        "deduped": flagged("deduped"),
    }


def runs_exist() -> bool:
    from src.repositories import workflow_engine_repo

    return bool(workflow_engine_repo().any_run())


__all__ = [
    "OPEN_STATES",
    "RunRefused",
    "authorize_run",
    "cancel_run",
    "inspect_run",
    "list_runs",
    "may_test_versions",
    "paths_report",
    "run_for",
    "runs_exist",
    "start_run",
    "start_test_run",
    "version_test_refusals",
]
