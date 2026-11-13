from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from src.job_priority import PERSON_STARTED
from src.workflows import form as form_rules
from src.workflows.engine.jobs import kick_run
from src.workflows.engine.runs import RunRefused
from src.workflows.errors import (
    ActivationInactive,
    FormChanged,
    FormIdempotencyConflict,
    FormLimited,
    FormNotAvailable,
    WorkflowPaused,
)

logger = logging.getLogger(__name__)


def _not_found() -> RunRefused:
    return RunRefused("form_not_found", "no such form", 404)


def _active_form(artifact_id: str, caller_user_id: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], bool]:
    from src.repositories import workflow_activations_repo, workflows_repo
    from src.workflows import rights

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise _not_found()
    activation = workflow_activations_repo().get_active(artifact_id)
    if activation is not None and (
        activation["authority_epoch"] != workflow["authority_epoch"]
        or activation["owner_user_id"] != workflow["owner_user_id"]
    ):
        activation = None
    is_owner = workflow["owner_user_id"] == caller_user_id
    pinned = ((activation or {}).get("pins") or {}).get("form") or {}
    if not rights.user_is_active(caller_user_id) or not (
        is_owner or (activation is not None and caller_user_id in (pinned.get("submitter_user_ids") or []))
    ):
        raise _not_found()
    if activation is None:
        raise RunRefused("not_activated", "this workflow has no active version; activate one first")
    version = workflows_repo().get_version(artifact_id, activation["version_number"])
    definition = (version or {}).get("definition") or {}
    schema = form_rules.schema_for(definition)
    if schema is None or pinned.get("schema_digest") != form_rules.schema_digest(schema):
        raise RunRefused("form_not_available", "the active version does not start from a form", 404)
    return workflow, activation, definition, is_owner


def show_form(*, caller_user_id: str, artifact_id: str) -> dict[str, Any]:
    from src.repositories import artifacts_repo

    workflow, activation, definition, _is_owner = _active_form(artifact_id, caller_user_id)
    schema = form_rules.schema_for(definition)
    assert schema is not None
    artifact = artifacts_repo().get(artifact_id) or {}
    return {
        "artifact_id": artifact_id,
        "title": artifact.get("title"),
        "workflow": definition.get("workflow"),
        "goal": definition.get("goal"),
        "activation_id": activation["id"],
        "schema_digest": form_rules.schema_digest(schema),
        "fields": schema,
        "can_submit": workflow["paused_at"] is None,
    }


def _budget_cap(definition: dict[str, Any]) -> Decimal | None:
    usd = (definition.get("budget") or {}).get("usd")
    return Decimal(str(usd)) if usd is not None else None


def submit_form(
    *, caller_user_id: str, artifact_id: str, activation_id: str, raw_input: Any, idempotency_key: str
) -> dict[str, Any]:
    from src.repositories import workflow_runs_repo

    if form_rules.IDEMPOTENCY_KEY.match(idempotency_key) is None:
        raise RunRefused(
            "invalid_idempotency_key",
            f"the idempotency key is 1 to {form_rules.MAX_IDEMPOTENCY_KEY_CHARS} printable characters",
            422,
        )
    _workflow, activation, definition, _is_owner = _active_form(artifact_id, caller_user_id)
    if activation["id"] != activation_id:
        raise RunRefused("form_changed", "the form changed; reload it and submit again")
    schema = form_rules.schema_for(definition)
    assert schema is not None
    cleaned, problems = form_rules.clean_input(schema, raw_input)
    if cleaned is None:
        raise RunRefused("invalid_input", "; ".join(problems), 422)
    try:
        run_id, created = workflow_runs_repo().create_form_run(
            artifact_id=artifact_id,
            activation_id=activation_id,
            user_id=caller_user_id,
            idempotency_key=idempotency_key,
            input_value=cleaned,
            schema_digest=form_rules.schema_digest(schema),
            budget_cap_usd=_budget_cap(definition),
        )
    except FormChanged as exc:
        raise RunRefused("form_changed", exc.message) from exc
    except FormNotAvailable as exc:
        raise _not_found() from exc
    except FormIdempotencyConflict as exc:
        raise RunRefused("idempotency_conflict", exc.message) from exc
    except FormLimited as exc:
        raise RunRefused(exc.code, exc.message, 429, retry_after=exc.retry_after) from exc
    except WorkflowPaused as exc:
        raise RunRefused("workflow_paused", exc.message) from exc
    except ActivationInactive as exc:
        raise RunRefused("activation_inactive", exc.message) from exc
    run = workflow_runs_repo().get(run_id) or {}
    if run.get("state") == "queued":
        try:
            kick_run(run_id, priority=PERSON_STARTED)
        except Exception:
            logger.warning("workflow form: could not start run %s; the sweep will pick it up", run_id, exc_info=True)
    return {"run_id": run_id, "created": created, **_receipt(run)}


def _receipt(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "state": run.get("state"),
        "submitted_at": run.get("created_at"),
        "started_at": run.get("started_at"),
        "finished_at": run.get("finished_at"),
    }


def list_receipts(*, caller_user_id: str, artifact_id: str, limit: int = 50) -> list[dict[str, Any]]:
    from src.repositories import workflow_runs_repo, workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise _not_found()
    is_owner = workflow["owner_user_id"] == caller_user_id
    rows = workflow_runs_repo().list_form_runs(artifact_id, None if is_owner else caller_user_id, limit)
    if not rows and not is_owner:
        _active_form(artifact_id, caller_user_id)
    return [{"run_id": r["id"], **_receipt(r)} for r in rows]
