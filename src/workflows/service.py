from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from src.artifacts.lifecycle import visible_status
from src.workflows import contracts as contract_registry
from src.workflows import edits
from src.workflows.canonical import DefinitionParseError, canonical_json, parse_definition_text, to_yaml
from src.workflows.dsl import (
    DSL_VERSION,
    MAX_DEFINITION_BYTES,
    MAX_DOCUMENT_DEPTH,
    editor_catalogue,
    workflow_json_schema,
)
from src.workflows.validator import (
    ResolvedWorkflow,
    ValidationContext,
    ValidationResult,
    iter_steps,
    validate_definition,
)


class DefinitionInvalid(Exception):
    def __init__(self, result: ValidationResult):
        super().__init__("the workflow definition is not valid")
        self.result = result


class NotAWorkflow(Exception):
    pass


class BadInput(Exception):
    pass


class InputRefused(BadInput):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class VersionNotFound(Exception):
    pass


def parse_input(definition: Any, yaml_text: str | None) -> Any:
    if (definition is None) == (yaml_text is None):
        raise BadInput("send exactly one of definition or yaml")
    if yaml_text is not None:
        try:
            return parse_definition_text(yaml_text)
        except DefinitionParseError as exc:
            raise BadInput(str(exc)) from exc
    return definition


def parse_edit_start(definition: Any, yaml_text: str | None) -> dict[str, Any] | None:
    if definition is None and yaml_text is None:
        return None
    if definition is not None and yaml_text is not None:
        raise BadInput("send at most one of definition or yaml")
    start = parse_input(definition, yaml_text)
    if not isinstance(start, dict):
        raise BadInput("a workflow definition is an object")
    if edits.too_deep(start):
        raise InputRefused("too_deep", f"a definition nests at most {MAX_DOCUMENT_DEPTH} levels")
    try:
        size = len(canonical_json(start))
    except (TypeError, ValueError) as exc:
        raise BadInput("a definition holds only text, numbers, booleans, lists and objects") from exc
    if size > MAX_DEFINITION_BYTES:
        raise InputRefused("too_large", f"a definition is at most {MAX_DEFINITION_BYTES // 1024} KB")
    return start


def preview_edits(
    *,
    actor: dict[str, Any],
    artifact_id: str,
    base_version: int | None,
    start: dict[str, Any] | None,
    ops: list[dict[str, Any]],
    scope_for: list[str],
    made_on: dict[str, int] | None = None,
) -> dict[str, Any]:
    from src.repositories import workflows_repo
    from src.workflows.changes import step_changes
    from src.workflows.engine.jobs import upcoming_slots

    if any(edits.too_deep(op) for op in ops):
        raise InputRefused("too_deep", "an operation nests too deeply")
    if len(canonical_json(ops)) > MAX_DEFINITION_BYTES:
        raise InputRefused("too_large", f"the operations are at most {MAX_DEFINITION_BYTES // 1024} KB")
    repo = workflows_repo()
    workflow = repo.get(artifact_id)
    if workflow is None:
        raise NotAWorkflow(artifact_id)
    head = repo.latest_version(artifact_id)
    base = head if base_version is None else repo.get_version(artifact_id, base_version)
    if head is None or base is None:
        raise VersionNotFound(base_version)
    moved: frozenset[str] = frozenset()
    checked = 0
    if start is None and made_on is not None and made_on["version"] != int(base["version_number"]):
        older = repo.get_version(artifact_id, made_on["version"])
        before = edits.case_lists(older["definition"]) if older is not None else {}
        after = edits.case_lists(base["definition"])
        moved = frozenset(step for step, cases in after.items() if before.get(step) != cases)
        checked = made_on["count"]
    edited, results = edits.apply_edits(
        base["definition"] if start is None else start, ops, moved_cases=moved, checked=checked
    )
    result = validate(edited, owner_user_id=workflow["owner_user_id"], artifact_id=artifact_id, actor=actor)
    shown = result.normalized if result.normalized is not None else edited
    return {
        "base_version": int(base["version_number"]),
        "head_version": int(head["version_number"]),
        "definition": shown,
        "valid": result.valid,
        "errors": [issue.public() for issue in result.errors],
        "warnings": [issue.public() for issue in result.warnings],
        "yaml": to_yaml(shown),
        "changes": step_changes(base["definition"], shown),
        "ops": results,
        "scope": edits.scopes_at(edited, scope_for),
        "next_runs": upcoming_slots(shown.get("trigger"), datetime.now(UTC)) if isinstance(shown, dict) else [],
    }


def _resolver(actor: dict[str, Any] | None):
    from app.artifacts.access import effective_level
    from src.repositories import artifacts_repo, workflows_repo

    subject = (actor or {}).get("principal") or actor

    def resolve(artifact_id: str, digest: str) -> ResolvedWorkflow | None:
        repo = workflows_repo()
        workflow = repo.get(artifact_id)
        version = repo.get_version_by_digest(artifact_id, digest) if workflow else None
        if workflow is None or version is None:
            return None
        artifact = artifacts_repo().get(artifact_id)
        if artifact is None or subject is None or effective_level(subject, artifact) is None:
            return None
        return ResolvedWorkflow(artifact_id, workflow["owner_user_id"], version["definition"], version["digest"])

    return resolve


def _agent_profile_resolver(owner_user_id: str | None):
    if owner_user_id is None:
        return None

    def resolve(slug: str, owner_email: str | None = None) -> dict[str, Any] | None:
        from app.agent_execution_policy import load_effective_profile
        from src.repositories import users_repo
        from src.workflows.rights import owned_agent

        agent_owner = owner_user_id
        if owner_email:
            person = users_repo().get_by_email_ci(owner_email)
            if person is None:
                return None
            agent_owner = str(person["id"])
        agent = owned_agent(agent_owner, slug)
        return load_effective_profile(agent["id"]) if agent else None

    return resolve


def _job_params_resolver(app_slug: str, job_name: str) -> tuple[bool, dict[str, Any] | None]:
    from src.repositories import data_app_jobs_repo, data_apps_repo

    app = data_apps_repo().get_by_slug(app_slug)
    job = data_app_jobs_repo().get_job(app["id"], job_name) if app else None
    return (job is not None, job.get("params") if job else None)


def build_context(
    owner_user_id: str | None,
    artifact_id: str | None,
    actor: dict[str, Any] | None = None,
    instance: bool | None = None,
) -> ValidationContext:
    from app.agent_execution_policy import get_execution_policy
    from src.workflows import exposure

    return ValidationContext(
        policy=get_execution_policy(),
        resolve_workflow=_resolver(actor),
        resolve_agent_profile=_agent_profile_resolver(owner_user_id),
        resolve_job_params=_job_params_resolver,
        owner_user_id=owner_user_id,
        artifact_id=artifact_id,
        instance_only=exposure.is_instance_owner(owner_user_id) if instance is None else instance,
    )


def validate(
    raw: Any,
    *,
    owner_user_id: str | None,
    artifact_id: str | None = None,
    actor: dict[str, Any] | None = None,
    instance: bool | None = None,
) -> ValidationResult:
    return validate_definition(raw, build_context(owner_user_id, artifact_id, actor, instance))


def _kind_label(body: dict[str, Any]) -> str:
    for key, label in (
        ("agent", "agent step"),
        ("call", "call"),
        ("human", "human step"),
        ("workflow", "nested workflow"),
        ("by", "dedupe"),
        ("switch", "switch"),
        ("fork", "fork"),
        ("for", "loop"),
        ("rework", "rework block"),
        ("do", "sequence"),
    ):
        if key in body:
            return label
    return "step"


def render_markdown(normalized: dict[str, Any], digest: str) -> str:
    trigger = normalized.get("trigger", {})
    if "schedule" in trigger:
        zone = trigger.get("timezone")
        trigger_line = f"schedule `{trigger['schedule']}`" + (f" in `{zone}`" if zone else "")
    elif "webhook" in trigger:
        trigger_line = "webhook"
    elif "event" in trigger:
        event = trigger["event"]
        trigger_line = f"Jira issue created in `{event['project']}` on `{event['site']}`"
    elif "form" in trigger:
        trigger_line = "form"
    else:
        trigger_line = "manual"
    outline = [
        f"- `{name}`: {_kind_label(body)}" + (f" `{body['call']}`" if "call" in body else "")
        for name, body in iter_steps(normalized["do"])
    ]
    body_yaml = to_yaml(normalized)
    fence = "~~~~~~"
    while fence in body_yaml:
        fence += "~~"
    return "\n".join(
        [
            f"# {normalized['workflow']}",
            "",
            f"Definition digest `{digest}`. Trigger: {trigger_line}. Steps: {len(outline)}.",
            "",
            "## Outline",
            "",
            *outline,
            "",
            "## Definition",
            "",
            f"{fence}yaml",
            body_yaml.rstrip("\n"),
            fence,
            "",
        ]
    )


_BRIEF_KEYS = ("name", "title", "effect", "description")


def dsl_description(*, instance: bool = False, names: list[str] | None = None, brief: bool = False) -> dict[str, Any]:
    contracts = contract_registry.list_contracts()
    wanted = set(names or ())
    shown = [c.public() for c in contracts if not wanted or c.name in wanted]
    out: dict[str, Any] = {
        "dsl_version": DSL_VERSION,
        "contracts": [{key: c[key] for key in _BRIEF_KEYS} for c in shown] if brief and not wanted else shown,
    }
    if not wanted:
        out["json_schema"] = workflow_json_schema()
    if not wanted and not brief:
        from src.workflows.agent_steps import default_step_usd

        out["editor"] = editor_catalogue(
            contracts,
            _unavailable_actions(instance=instance),
            step_budget_default_usd=float(default_step_usd()),
        )
    return out


def _unavailable_actions(*, instance: bool) -> list[tuple[contract_registry.ActionContract, str]]:
    job = contract_registry.REGISTRY[contract_registry.APP_JOB_CONTRACT]
    reason = _app_job_unavailable(job, instance=instance)
    return [] if reason is None else [(job, reason)]


def _app_job_unavailable(job: contract_registry.ActionContract, *, instance: bool) -> str | None:
    if not contract_registry.switch_on(job):
        return "App jobs aren't turned on here. An admin turns them on in Settings first."
    if not instance:
        return "Only a service workflow runs a job of an app. An admin creates one on the Service workflows tab."
    if not _service_app_ready():
        return (
            "No app runs as a service account yet. Bind an app to a service account under Data identity on its "
            "page and deploy it so its jobs exist."
        )
    return None


def _service_app_ready() -> bool:
    from src.data_apps.identity import service_account_of
    from src.repositories import data_apps_repo
    from src.service_accounts import active_service_account

    for app in data_apps_repo().list(include_drafts=False):
        ref = service_account_of(app)
        if ref and active_service_account(ref) is not None:
            return True
    return False


def _in_txn_creating(owner_user_id: str, result: ValidationResult, created_by: str | None):
    def hook(conn: Any, artifact_id: str, number: int) -> None:
        from src.repositories import artifacts_repo, workflows_repo

        if owner_user_id != created_by:
            artifacts_repo().update_settings_in(conn, artifact_id, owner_user_id=owner_user_id)
        repo = workflows_repo()
        repo.create_in(conn, artifact_id, owner_user_id, DSL_VERSION)
        repo.add_version_in(
            conn,
            artifact_id=artifact_id,
            version_number=number,
            definition=result.normalized or {},
            digest=result.digest or "",
            schema_version=DSL_VERSION,
            contract_fingerprints=result.contracts,
            created_by=created_by,
        )

    return hook


def _in_txn_versioning(result: ValidationResult, created_by: str | None, restored_from: int | None = None):
    def hook(conn: Any, artifact_id: str, number: int) -> None:
        from src.repositories import workflows_repo

        workflows_repo().add_version_in(
            conn,
            artifact_id=artifact_id,
            version_number=number,
            definition=result.normalized or {},
            digest=result.digest or "",
            schema_version=DSL_VERSION,
            contract_fingerprints=result.contracts,
            created_by=created_by,
            restored_from=restored_from,
        )

    return hook


def create_workflow(
    *, actor: dict[str, Any], title: str | None, raw: Any, artifacts_service: Any, instance: bool = False
) -> dict[str, Any]:
    from app.instance_config import artifacts_config
    from src.artifacts.service import RefChange

    owner = str(actor["id"])
    if instance:
        from app.auth.system_users import ensure_agnes_instance_user

        owner = str(ensure_agnes_instance_user()["id"])
    result = validate(raw, owner_user_id=owner, actor=actor)
    if not result.valid:
        raise DefinitionInvalid(result)
    assert result.normalized is not None and result.digest is not None
    cfg = artifacts_config()
    created = artifacts_service.create(
        actor=actor,
        title=title or result.normalized["workflow"],
        content={"markdown": render_markdown(result.normalized, result.digest)},
        visibility="instance",
        instance_audience="shared",
        reader_menu=cfg["reader_menu_default"],
        password=None,
        design_system_ref=RefChange.of(None),
        in_version_txn=_in_txn_creating(owner, result, str(actor["id"])),
    )
    return {
        "artifact_id": created["id"],
        "version_number": created.get("head_version") or 1,
        "digest": result.digest,
        "warnings": [i.public() for i in result.warnings],
    }


def add_version(
    *,
    actor: dict[str, Any],
    artifact_id: str,
    raw: Any,
    base_version: int,
    note: str | None,
    artifacts_service: Any,
    restored_from: int | None = None,
) -> dict[str, Any]:
    from src.artifacts.service import RefChange
    from src.repositories import workflows_repo

    workflow = workflows_repo().get(artifact_id)
    if workflow is None:
        raise NotAWorkflow(artifact_id)
    result = validate(raw, owner_user_id=workflow["owner_user_id"], artifact_id=artifact_id, actor=actor)
    if not result.valid:
        raise DefinitionInvalid(result)
    assert result.normalized is not None and result.digest is not None
    written = artifacts_service.submit_version(
        actor=actor,
        artifact_id=artifact_id,
        content={"markdown": render_markdown(result.normalized, result.digest)},
        note=note,
        base_version=base_version,
        title=None,
        design_system_ref=RefChange.of(None),
        require_head=True,
        in_version_txn=_in_txn_versioning(result, str(actor["id"]), restored_from),
    )
    return {
        "artifact_id": artifact_id,
        "version_number": written["number"],
        "digest": result.digest,
        "warnings": [i.public() for i in result.warnings],
    }


def _last_activation_view(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "activation_id": row["id"],
        "activated_at": row["activated_at"],
        "activated_by": row["activated_by"],
        "note": row["note"],
        "state": row["state"],
    }


def restore_version(
    *, actor: dict[str, Any], artifact_id: str, version_number: int, base_version: int, artifacts_service: Any
) -> dict[str, Any]:
    from src.repositories import workflows_repo

    if workflows_repo().get(artifact_id) is None:
        raise NotAWorkflow(artifact_id)
    source = workflows_repo().get_version(artifact_id, version_number)
    if source is None:
        raise VersionNotFound(version_number)
    origin = root_origin(workflows_repo().restored_from_map(artifact_id), version_number)
    saved = add_version(
        actor=actor,
        artifact_id=artifact_id,
        raw=source["definition"],
        base_version=base_version,
        note=f"Restored from version {version_number}",
        artifacts_service=artifacts_service,
        restored_from=origin,
    )
    return {**saved, "restored_from": origin}


def root_origin(lineage: dict[int, int | None], number: int) -> int:
    seen: set[int] = set()
    current = number
    while current not in seen:
        seen.add(current)
        origin = lineage.get(current)
        if origin is None or origin >= current:
            break
        current = origin
    return current


def undo_target_in(lineage: dict[int, int | None]) -> int | None:
    if not lineage:
        return None
    from bisect import bisect_left

    numbers = sorted(lineage)
    current = numbers[-1]
    seen: set[int] = set()
    while current not in seen:
        seen.add(current)
        origin = lineage.get(current)
        if origin is not None and origin < current:
            current = origin
            continue
        below = bisect_left(numbers, current)
        return numbers[below - 1] if below else None
    return None


def undo_target(artifact_id: str) -> int | None:
    from src.repositories import workflows_repo

    return undo_target_in(workflows_repo().restored_from_map(artifact_id))


def _version_view(
    row: dict[str, Any], *, with_definition: bool, last_activation: dict[str, Any] | None = None
) -> dict[str, Any]:
    drift = contract_registry.detect_drift(row.get("contract_fingerprints") or {})
    out = {
        "version_number": row["version_number"],
        "digest": row["digest"],
        "created_by": row.get("created_by"),
        "restored_from": row.get("restored_from"),
        "created_at": row["created_at"],
        "contract_drift": [d.public() for d in drift],
        "last_activation": _last_activation_view(last_activation),
    }
    if with_definition:
        from src.workflows import form as form_rules

        out["definition"] = row["definition"]
        out["yaml"] = to_yaml(row["definition"])
        out["form_fields"] = form_rules.schema_for(row["definition"])
    return out


def show_workflow(
    artifact: dict[str, Any],
    version_number: int | None,
    versions_before: int | None = None,
    versions_limit: int = 50,
) -> dict[str, Any]:
    from src.repositories import workflow_activations_repo, workflows_repo

    repo = workflows_repo()
    workflow = repo.get(artifact["id"])
    if workflow is None:
        raise NotAWorkflow(artifact["id"])
    versions = repo.list_versions(artifact["id"], versions_limit, versions_before)
    chosen = (
        repo.get_version(artifact["id"], version_number)
        if version_number is not None
        else repo.latest_version(artifact["id"])
    )
    if version_number is not None and chosen is None:
        raise VersionNotFound(version_number)
    active = workflow_activations_repo().get_active(artifact["id"])
    numbers = {int(v["version_number"]) for v in versions}
    if chosen:
        numbers.add(int(chosen["version_number"]))
    latest_activations = workflow_activations_repo().latest_for_versions(artifact["id"], sorted(numbers))
    return {
        "artifact_id": artifact["id"],
        "title": artifact.get("title"),
        "artifact_status": visible_status(artifact.get("status")),
        "owner_user_id": workflow["owner_user_id"],
        "authority_epoch": workflow["authority_epoch"],
        "paused": (
            {"at": workflow["paused_at"], "reason": workflow["paused_reason"]} if workflow["paused_at"] else None
        ),
        "active_version": active["version_number"] if active else None,
        "versions": [
            _version_view(v, with_definition=False, last_activation=latest_activations.get(int(v["version_number"])))
            for v in versions
        ],
        "versions_next_before": versions[-1]["version_number"] if len(versions) == versions_limit else None,
        "version": (
            _version_view(
                chosen, with_definition=True, last_activation=latest_activations.get(int(chosen["version_number"]))
            )
            if chosen
            else None
        ),
    }


WORKFLOW_LIST_CAP = 10000
_ARTIFACT_BATCH = 500
_SCAN_CAP = 10 * WORKFLOW_LIST_CAP


def list_workflows(user: Any, limit: int = WORKFLOW_LIST_CAP) -> list[dict[str, Any]]:
    return list_visible_workflows(user, limit)[0]


def list_visible_workflows(
    user: Any,
    cap: int = WORKFLOW_LIST_CAP,
    *,
    query: str | None = None,
    active: bool | None = None,
    owner_user_id: str | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    from datetime import UTC, datetime

    from src.workflows.human_tasks import fold

    from app.artifacts.access import at_least, effective_level, human_id
    from app.auth.session_principal import PRINCIPAL_TYPES
    from src.repositories import artifacts_repo, workflow_authority_repo, workflows_repo
    from src.workflows import exposure

    shown = exposure.workflow_filter(user)
    person = None if isinstance(user, PRINCIPAL_TYPES) else human_id(user)
    deputy_of = workflow_authority_repo().deputy_artifact_ids(person, datetime.now(UTC)) if person else set()
    terms = fold(query or "").split()

    def wanted(row: dict[str, Any], title: str | None) -> bool:
        if owner_user_id is not None and row["owner_user_id"] != owner_user_id:
            return False
        if active is not None and (row["active_version"] is not None) != active:
            return False
        return all(term in fold(title or "") for term in terms)

    out: list[dict[str, Any]] = []
    after = None
    scanned = 0
    while scanned < _SCAN_CAP:
        batch = workflows_repo().list_workflows_after(_ARTIFACT_BATCH, after)
        if not batch:
            return out, False
        scanned += len(batch)
        after = (batch[-1]["updated_at"], batch[-1]["artifact_id"])
        artifacts = artifacts_repo().get_many([row["artifact_id"] for row in batch])
        for row in batch:
            artifact = artifacts.get(row["artifact_id"])
            if artifact is None or artifact.get("status") == "trashed" or not shown(row):
                continue
            if not wanted(row, artifact.get("title")):
                continue
            level = effective_level(user, artifact)
            deputy = row["artifact_id"] in deputy_of
            if level is None and not deputy:
                continue
            if len(out) >= cap:
                return out, True
            out.append(
                {
                    "artifact_id": row["artifact_id"],
                    "title": artifact.get("title"),
                    "owner_user_id": row["owner_user_id"],
                    "latest_version": row["latest_version"],
                    "active_version": row["active_version"],
                    "paused_reason": row["paused_reason"],
                    "created_at": row.get("created_at"),
                    "updated_at": row["updated_at"],
                    "runs_visible": deputy or at_least(level, "manage"),
                    "definition_visible": level is not None,
                    "viewer_is_deputy": deputy,
                    "needs_reactivation": row.get("active_authority_epoch") is not None
                    and row["active_authority_epoch"] != row.get("authority_epoch"),
                }
            )
        if len(batch) < _ARTIFACT_BATCH:
            return out, False
    return out, True


STEP_OUTLINE_CAP = 8


def _outline_kind(body: dict[str, Any]) -> str:
    for key, kind in (
        ("agent", "agent"),
        ("call", "call"),
        ("action", "call"),
        ("human", "human"),
        ("workflow", "workflow"),
        ("by", "dedupe"),
        ("switch", "switch"),
        ("fork", "fork"),
        ("for", "loop"),
        ("rework", "rework"),
    ):
        if key in body:
            return kind
    return "group"


def _step_outline(steps: Any) -> tuple[list[dict[str, Any]], int]:
    out: list[dict[str, Any]] = []
    for item in steps if isinstance(steps, list) else []:
        if not isinstance(item, dict) or len(item) != 1:
            continue
        name, body = next(iter(item.items()))
        body = body if isinstance(body, dict) else {}
        title = body.get("title")
        call = body.get("call")
        out.append(
            {
                "name": str(name),
                "title": title if isinstance(title, str) and title.strip() else None,
                "kind": _outline_kind(body),
                "call": call if isinstance(call, str) else None,
            }
        )
    return out[:STEP_OUTLINE_CAP], len(out)


PREVIEW_TEXT_CAP = 160


def _clipped(value: Any) -> Any:
    if isinstance(value, str):
        return value if len(value) <= PREVIEW_TEXT_CAP else value[:PREVIEW_TEXT_CAP]
    if isinstance(value, list):
        return [_clipped(item) for item in value]
    if isinstance(value, dict):
        return {key: _clipped(item) for key, item in value.items()}
    return value


def list_outlines(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    from src.repositories import workflows_repo

    pairs = [
        (row["artifact_id"], int(row["active_version"] or row["latest_version"]))
        for row in rows
        if row.get("active_version") or row.get("latest_version")
    ]
    found = workflows_repo().version_outlines(pairs)
    out: dict[str, dict[str, Any]] = {}
    for artifact_id, shown in found.items():
        steps, count = _step_outline(shown.get("steps"))
        trigger = shown.get("trigger") if isinstance(shown.get("trigger"), dict) else {}
        schedule = trigger.get("schedule")
        zone = trigger.get("timezone")
        out[artifact_id] = {
            "steps": steps,
            "step_count": count,
            "schedule": schedule if isinstance(schedule, str) else None,
            "timezone": zone if isinstance(zone, str) else None,
            "preview": _clipped({"trigger": trigger, "do": shown.get("steps") or []}),
        }
    return out


def start_seeded_test_run(
    *, user: Any, activation_id: str, seed_run_id: str, trigger_key: str
) -> tuple[dict[str, Any], bool]:
    from src.repositories import workflow_activations_repo, workflow_runs_repo
    from src.workflows.errors import SeedNotAllowed
    from src.workflows.grants import SeedGrant

    runs = workflow_runs_repo()
    seed = runs.get(seed_run_id)
    activation = workflow_activations_repo().get(activation_id)
    if seed is None or activation is None or seed["artifact_id"] != activation["artifact_id"]:
        raise SeedNotAllowed("the seed run belongs to another workflow")
    grant = SeedGrant.from_principal(user, seed["artifact_id"])
    _require_run_access(user, seed)
    return runs.create_seeded_test_run(
        grant=grant, activation_id=activation_id, seed_run_id=seed_run_id, trigger_key=trigger_key
    )


def start_replay_test_run(
    *,
    user: Any,
    activation_id: str,
    source_run_id: str,
    trigger_key: str,
    budget_cap_usd: Any,
    expected_activation_id: str | None,
) -> tuple[dict[str, Any], bool]:
    from src.repositories import workflow_activations_repo, workflow_runs_repo
    from src.workflows.errors import ReplayRefused, SeedNotAllowed
    from src.workflows.grants import ReplayGrant

    runs = workflow_runs_repo()
    source = runs.get(source_run_id)
    activation = workflow_activations_repo().get(activation_id)
    if source is None:
        raise ReplayRefused("run_not_found", "no such run", 404)
    if activation is None or source["artifact_id"] != activation["artifact_id"] or source["parent_run_id"] is not None:
        raise ReplayRefused("replay_not_allowed", "only a run of this workflow that was not nested can be replayed")
    grant = ReplayGrant.from_principal(user, source["artifact_id"], source_run_id)
    try:
        _require_run_access(user, source)
    except SeedNotAllowed as exc:
        raise ReplayRefused("replay_not_allowed", exc.message) from exc
    return runs.create_replay_run(
        grant=grant,
        activation_id=activation_id,
        trigger_key=trigger_key,
        budget_cap_usd=budget_cap_usd,
        expected_activation_id=expected_activation_id,
    )


def read_seed_outputs(*, user: Any, run_id: str) -> dict[str, Any]:
    from src.repositories import workflow_runs_repo
    from src.workflows.errors import SeedNotAllowed
    from src.workflows.grants import SeedGrant

    runs = workflow_runs_repo()
    run = runs.get(run_id)
    if run is None:
        raise SeedNotAllowed("no such run")
    grant = SeedGrant.from_principal(user, run["artifact_id"])
    source = runs.get(run["seeded_from_run_id"]) if run.get("seeded_from_run_id") else None
    if source is None:
        return {}
    _require_run_access(user, source)
    return runs.seed_outputs(run_id, grant=grant)


def _require_run_access(user: Any, run: dict[str, Any]) -> None:
    from datetime import UTC, datetime

    from app.artifacts.access import at_least, effective_level, human_id
    from src.repositories import artifacts_repo, workflow_authority_repo
    from src.workflows.errors import SeedNotAllowed

    artifact = artifacts_repo().get(run["artifact_id"])
    level = effective_level(user, artifact) if artifact else None
    caller = human_id(user)
    if (
        at_least(level, "owner")
        or run.get("initiator_user_id") == caller
        or workflow_authority_repo().is_active_deputy(run["artifact_id"], caller, datetime.now(UTC))
    ):
        return
    raise SeedNotAllowed("this run belongs to someone else; its outputs are not yours to read")
