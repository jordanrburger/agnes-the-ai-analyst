from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote

from src.workflows import form as form_rules
from src.workflows.errors import WorkflowError

LIFETIME = timedelta(hours=24)
SUMMARY_CHARS = 240
_OFFER = re.compile(r"\A([0-9]{9,11})-([0-9a-f]{16})\Z")


class CardNotFound(Exception):
    pass


class BadOffer(Exception):
    pass


def new_offer_id(now: datetime) -> str:
    return f"{int(now.timestamp())}-{secrets.token_hex(8)}"


def offered_at(offer_id: str) -> datetime:
    match = _OFFER.match(offer_id)
    if match is None:
        raise BadOffer(offer_id)
    return datetime.fromtimestamp(int(match.group(1)), UTC)


def idempotency_key(offer_id: str) -> str:
    return f"run-card:{offer_id}"


def workflow_path(artifact_id: str, instance: bool = False) -> str:
    home = "/admin/service-workflows" if instance else "/workflows"
    return f"{home}/{quote(artifact_id, safe='')}"


def _one_line(text: Any) -> str | None:
    if not isinstance(text, str):
        return None
    line = " ".join(text.split())
    if not line:
        return None
    return line if len(line) <= SUMMARY_CHARS else f"{line[: SUMMARY_CHARS - 1].rstrip()}…"


def _definition(activation: dict[str, Any] | None) -> dict[str, Any]:
    from src.repositories import workflows_repo

    if activation is None:
        return {}
    version = workflows_repo().get_version(activation["artifact_id"], activation["version_number"])
    return (version or {}).get("definition") or {}


def _current(workflow: dict[str, Any], activation: dict[str, Any] | None) -> bool:
    return (
        activation is not None
        and activation.get("authority_epoch") == workflow.get("authority_epoch")
        and activation.get("owner_user_id") == workflow.get("owner_user_id")
    )


def _named_submitter(
    workflow: dict[str, Any], activation: dict[str, Any] | None, definition: dict[str, Any], person_id: str
) -> bool:
    from src.workflows import rights

    if activation is None or not _current(workflow, activation) or not rights.user_is_active(person_id):
        return False
    pinned = (activation.get("pins") or {}).get("form") or {}
    schema = form_rules.schema_for(definition)
    return (
        schema is not None
        and pinned.get("schema_digest") == form_rules.schema_digest(schema)
        and person_id in (pinned.get("submitter_user_ids") or [])
    )


def _may_start_live(
    workflow: dict[str, Any], person: dict[str, Any], person_id: str, declares: bool, submitter: bool
) -> str | None:
    from src.workflows import exposure
    from src.workflows.operators import resolve_operator

    if declares and not exposure.is_instance_workflow(workflow):
        if person_id == workflow.get("owner_user_id") or submitter:
            return None
        return "Only its owner and the people its form names start a live run."
    try:
        operator = resolve_operator(person_id, workflow["artifact_id"], "start_run", principal=person)
    except WorkflowError:
        operator = None
    if operator is not None and operator.has_owner_authority:
        return None
    return "Only its owner starts a live run."


def _may_test(workflow: dict[str, Any], person: dict[str, Any], person_id: str) -> str | None:
    from src.workflows.engine import runs as engine_runs

    if engine_runs.may_test_versions(person, workflow, person_id):
        return None
    return "Only its owner or one of its Editors starts a test run."


def _refusal(
    workflow: dict[str, Any], activation: dict[str, Any] | None, person: dict[str, Any]
) -> tuple[str, str] | None:
    from src.workflows import exposure

    if exposure.is_instance_workflow(workflow) and not exposure.is_instance_admin(person):
        return "instance_admin_only", "Only an admin runs a service workflow."
    if activation is None:
        return (
            "not_activated",
            "It has no active version yet, so nothing can run. Activate a version on its page first.",
        )
    if workflow.get("paused_at") is not None:
        return "workflow_paused", "It is paused. It can run again once its owner or a deputy resumes it on its page."
    if not _current(workflow, activation):
        return (
            "needs_reactivation",
            "Its owner has to activate it again first: what it may do changed since it was activated.",
        )
    return None


def _no_start(owner_name: str | None, deputy: bool) -> tuple[str, str]:
    if deputy:
        return (
            "deputy_cannot_start",
            "As a deputy you can pause it, resume it and run a failed run again, but only its owner starts a run.",
        )
    ask = f" Ask its owner, {owner_name}." if owner_name else " Ask its owner."
    return "not_owner", f"Only its owner starts a run, and its Editors start a test run.{ask}"


def _run_ref(
    row: dict[str, Any] | None, person_id: str, artifact_id: str, opens: bool, instance: bool
) -> dict[str, Any] | None:
    if row is None or row.get("initiator_user_id") != person_id:
        return None
    run = quote(str(row["id"]), safe="")
    href = (
        f"{workflow_path(artifact_id, instance)}?tab=runs&run={run}" if opens else f"{workflow_path(artifact_id)}/form"
    )
    return {"id": row["id"], "mode": row["mode"], "state": row["state"], "href": href}


def _started(
    offer_id: str, activation_ids: list[str], artifact_id: str, person_id: str, opens: bool, instance: bool
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    from src.repositories import workflow_activations_repo, workflow_runs_repo

    key = idempotency_key(offer_id)
    repo = workflow_runs_repo()
    live = test = None
    for activation_id in dict.fromkeys(activation_ids):
        activation = workflow_activations_repo().get(activation_id)
        if activation is None or activation.get("artifact_id") != artifact_id:
            continue
        live = live or _run_ref(
            repo.find_by_trigger(activation_id, "form", f"form:{person_id}:{key}")
            or repo.find_by_trigger(activation_id, "manual", f"live:{key}"),
            person_id,
            artifact_id,
            opens,
            instance,
        )
        test = test or _run_ref(
            repo.find_latest_by_trigger_family(activation_id, "manual", f"test:{key}"),
            person_id,
            artifact_id,
            opens,
            instance,
        )
    return live, test


def card(
    *,
    caller: Any,
    person: dict[str, Any],
    artifact_id: str,
    offer_id: str | None = None,
    activation_id: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    from app.artifacts.access import at_least, effective_level
    from src.repositories import artifacts_repo, users_repo, workflow_activations_repo, workflows_repo
    from src.workflows import exposure
    from src.workflows.engine import runs as engine_runs

    moment = now or datetime.now(UTC)
    offer = offer_id or new_offer_id(moment)
    expires_at = offered_at(offer) + LIFETIME
    person_id = str(person["id"])
    workflow = workflows_repo().get(artifact_id)
    artifact = artifacts_repo().get(artifact_id)
    if workflow is None or artifact is None or artifact.get("status") == "trashed":
        raise CardNotFound(artifact_id)
    activation = workflow_activations_repo().get_active(artifact_id)
    caller_level = effective_level(caller, artifact) if exposure.can_see(caller, workflow) else None
    person_level = effective_level(person, artifact) if exposure.can_see(person, workflow) else None
    deputy = engine_runs.deputy_of(artifact_id, person_id)
    definition = _definition(activation)
    submitter = _named_submitter(workflow, activation, definition, person_id)
    if caller_level is None and not deputy and not submitter:
        raise CardNotFound(artifact_id)
    declares = form_rules.declares_form(definition)
    reads = caller_level is not None
    schema = form_rules.schema_for(definition) if declares and (reads or submitter) else None
    owner_id = workflow.get("owner_user_id")
    owner = users_repo().get_info_by_ids([owner_id]).get(owner_id) or {} if owner_id else {}
    owner_name = owner.get("name") or owner.get("email") or None
    instance = exposure.is_instance_workflow(workflow)
    refusal = _refusal(workflow, activation, person)
    live_reason = test_reason = None
    if refusal is None:
        live_reason = _may_start_live(workflow, person, person_id, declares, submitter)
        test_reason = _may_test(workflow, person, person_id)
        if live_reason is not None and test_reason is not None:
            refusal = _no_start(None if instance else owner_name, deputy)
    if refusal is not None:
        live_reason = live_reason or refusal[1]
        test_reason = test_reason or refusal[1]
    opens = deputy or (person_level is not None and at_least(person_level, "manage"))
    offered = [value for value in (activation_id, (activation or {}).get("id")) if value]
    started_live, started_test = (
        _started(offer, offered, artifact_id, person_id, opens, instance) if offer_id else (None, None)
    )
    path = workflow_path(artifact_id)
    usd = (definition.get("budget") or {}).get("usd") if reads else None
    to_form = declares and (submitter or person_id == owner_id)
    return {
        "offer_id": offer,
        "artifact_id": artifact_id,
        "title": (artifact.get("title") or "").strip() or definition.get("workflow") or "Workflow",
        "owner_name": None if instance or owner_id == person_id else owner_name,
        "yours": not instance and owner_id == person_id,
        "instance": instance,
        "version": (activation or {}).get("version_number"),
        "activation_id": (activation or {}).get("id"),
        "summary": _one_line(definition.get("goal")) if reads or submitter else None,
        "fields": schema,
        "budget_usd": None if usd is None else str(usd),
        "live": {"allowed": live_reason is None, "reason": live_reason},
        "test": {"allowed": test_reason is None, "reason": test_reason},
        "refusal": None if refusal is None else {"code": refusal[0], "message": refusal[1]},
        "started_live": started_live,
        "started_test": started_test,
        "href": f"{path}/form" if to_form else workflow_path(artifact_id, instance),
        "expires_at": expires_at,
        "expired": moment >= expires_at,
    }
