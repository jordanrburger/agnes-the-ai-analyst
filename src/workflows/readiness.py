from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import threading
import time
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from fnmatch import fnmatchcase
from typing import Any, Literal
from urllib.parse import quote

from src.service_accounts import is_person
from src.workflows import contracts as contract_registry
from src.workflows import definition_view as view
from src.workflows import form as form_rules
from src.workflows import readiness_fix as fixes
from src.workflows import rights, shared_agents, web_sources
from src.workflows.dsl import ESCALATE_TO_MANAGER, RUN_STARTER

logger = logging.getLogger(__name__)

FRESH_SECONDS = 900
PROBE_TIMEOUT_S = 8.0
PROBE_CONCURRENCY = 4
PROBE_MAX_CONNECTIONS = 12
PROBE_BUDGET_S = 20.0
MAX_NESTED_READINESS_DEPTH = 3

CheckStatus = Literal["ok", "warning", "red", "unknown"]
PASSING: frozenset[str] = frozenset({"ok", "warning"})
CheckKind = Literal["local", "probe"]
ReadinessState = Literal["needs_attention", "active_ok", "ready_to_activate"]


@dataclass(frozen=True)
class Check:
    code: str
    status: CheckStatus
    kind: CheckKind
    message: str
    path: str = ""
    subject: str | None = None
    fix: fixes.Fix | None = None

    def public(
        self, *, admin: bool = False, owner: bool = False, manage: bool = True, settings: bool = True
    ) -> dict[str, Any]:
        projection = (
            self.fix.project(admin=admin, owner=owner, manage=manage, settings=settings)
            if self.fix
            else fixes.EMPTY_PROJECTION
        )
        return {
            "code": self.code,
            "status": self.status,
            "kind": self.kind,
            "message": self.message,
            "path": self.path,
            "subject": self.subject,
            **projection,
            "fix_url": fixes.absolute_url(projection["fix_link"]),
        }


@dataclass
class ReadinessReport:
    artifact_id: str
    version_number: int | None
    digest: str | None
    ready: bool
    authority_epoch: int | None
    current_activation_id: str | None = None
    changes: dict[str, Any] | None = None
    checks: list[Check] = field(default_factory=list)
    disclosure: dict[str, Any] = field(
        default_factory=lambda: {"acknowledgements_required": [], "blocked": [], "acknowledgements": []}
    )
    pins: dict[str, Any] = field(default_factory=dict)
    execution_snapshot: dict[str, Any] = field(default_factory=dict)
    duration_ms: int = 0
    probed_connections: int = 0
    blocking_count: int = 0
    to_confirm_count: int = 0
    probe_scope: Literal["local", "recent", "live"] = "local"
    readiness_state: ReadinessState = "needs_attention"
    owner_user_id: str | None = field(default=None, repr=False)
    active_snapshot: dict[str, Any] | None = field(default=None, repr=False)

    def public(
        self, *, admin: bool = False, viewer_id: str | None = None, manage: bool = True, settings: bool = True
    ) -> dict[str, Any]:
        owner = viewer_id is not None and viewer_id == self.owner_user_id
        return {
            "artifact_id": self.artifact_id,
            "version_number": self.version_number,
            "digest": self.digest,
            "ready": self.ready,
            "readiness_state": self.readiness_state,
            "authority_epoch": self.authority_epoch,
            "current_activation_id": self.current_activation_id,
            "changes": self.changes,
            "checks": [c.public(admin=admin, owner=owner, manage=manage, settings=settings) for c in self.checks],
            "disclosure": self.disclosure,
            "duration_ms": self.duration_ms,
            "probed_connections": self.probed_connections,
            "blocking_count": self.blocking_count,
            "to_confirm_count": self.to_confirm_count,
            "probe_scope": self.probe_scope,
        }


@dataclass(frozen=True)
class ProbeResult:
    status: CheckStatus
    message: str = ""


Prober = Callable[[dict[str, Any], str], Awaitable[ProbeResult]]


def probe_failure_reason(exc: BaseException) -> str:
    from src.mcp_source_health import diagnose, failure_leaf

    diag = diagnose(exc)
    if diag is not None:
        status = f", HTTP {diag.http_status}" if diag.http_status else ""
        return f"{diag.error_class}{status}"
    leaf = failure_leaf(exc)
    return type(leaf).__name__ if leaf is not None else "Error"


async def default_prober(source: dict[str, Any], user_id: str) -> ProbeResult:
    from src.mcp_source_health import is_auth_failure

    try:
        from connectors.mcp.client import list_tools_async

        await asyncio.wait_for(list_tools_async(source, caller_user_id=user_id), PROBE_TIMEOUT_S)
    except TimeoutError:
        return ProbeResult("unknown", f"did not answer within {int(PROBE_TIMEOUT_S)} seconds")
    except Exception as exc:  # noqa: BLE001
        if is_auth_failure(exc):
            return ProbeResult("red", "rejected the credentials")
        return ProbeResult("red", f"could not be reached ({probe_failure_reason(exc)})")
    return ProbeResult("ok")


def pair_id(pair: dict[str, Any]) -> str:
    payload = json.dumps(pair, sort_keys=True, separators=(",", ":"), default=str)
    return "pair_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _resolved_pair(definition: dict[str, Any], pair: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for side in ("source", "destination"):
        item = pair[side]
        value = item.get("value")
        if item.get("binding"):
            found = view.binding_entry(definition, f"$bindings.{item['binding']}")
            value = found[1] if found else value
        out[side] = {"kind": item["kind"], "value": value}
    return out


_SOURCE_WORDS = {
    "linear_project": "Data from the Linear project",
    "slack_channel": "Messages from the Slack channel",
    "agnes_table": "Data from the table",
    "collection": "Data from the collection",
    "web": "Content from the web page",
    "email_reply": "Email replies from",
    "connection": "Data read with a tool of the connection",
}

_DESTINATION_WORDS = {
    "linear_issue": ("in the Linear issue", "Anyone who can see that issue could read the shared data."),
    "slack_channel": ("in the Slack channel", "Anyone who can read that channel could see the shared data."),
    "jira_project": ("in the Jira project", "Anyone who can see that project could read the shared data."),
    "artifact": ("in the artifact", "Anyone who can open that artifact could read the shared data."),
    "email": ("by email to", "That recipient would receive the shared data."),
    "phone": ("in a phone call to", "Whoever answers that call could hear the shared data."),
    "connection": (
        "through a tool the workflow calls on the connection",
        "Wherever that tool puts it, people with access there could see the shared data.",
    ),
}


_DISCLOSURE_PREFIXES = {
    "disclosure_blocked": "this pair is not supported, so it is blocked: ",
    "disclosure_acknowledged": "the owner acknowledged this: ",
    "disclosure_unacknowledged": "the owner has to acknowledge this: ",
}


_SOURCE_WORDS_PLURAL = {
    "linear_project": "Data from the Linear projects",
    "slack_channel": "Messages from the Slack channels",
    "agnes_table": "Data from the tables",
    "collection": "Data from the collections",
    "web": "Content from the web pages",
    "email_reply": "Email replies from",
    "connection": "Data read with tools of the connections",
}


def disclosure_message(code: str, text: str) -> str:
    return _DISCLOSURE_PREFIXES[code] + text


def _listed(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _source_name(source: dict[str, Any]) -> str:
    return str(source.get("label") or source.get("value") or "(unspecified)")


def _describe(sources: list[dict[str, Any]], destination: dict[str, Any], destination_title: str | None = None) -> str:
    target_value = destination.get("value") or "(unspecified)"
    if destination_title:
        target_value = f"\u201c{destination_title}\u201d ({target_value})"
    where = _DESTINATION_WORDS.get(destination["kind"])
    if isinstance(destination.get("value"), str) and destination["value"].startswith("data:") and where is not None:
        step = destination["value"][len("data:") :]
        target_value = f"the people step {step} finds (up to its max per run, on a list a person approves each run)"
        where = (where[0], "Everyone on that list would receive the shared data.")
    kinds: list[Any] = []
    for source in sources:
        if source["kind"] not in kinds:
            kinds.append(source["kind"])
    if where is None or any(kind not in _SOURCE_WORDS for kind in kinds):
        seen = ", ".join(f"{source['kind']} {_source_name(source)}" for source in sources)
        return f"{destination['kind']} {target_value} may see {seen}"
    phrases = []
    for kind in kinds:
        names = [_source_name(source) for source in sources if source["kind"] == kind]
        words = _SOURCE_WORDS[kind] if len(names) == 1 else _SOURCE_WORDS_PLURAL[kind]
        phrases.append(f"{words} {_listed(names)}")
    lead = _listed([phrases[0], *(phrase[0].lower() + phrase[1:] for phrase in phrases[1:])])
    return f"{lead} may be shared {where[0]} {target_value}. {where[1]}"


def _describe_pair(pair: dict[str, Any], destination_title: str | None = None) -> str:
    return _describe([pair["source"]], pair["destination"], destination_title)


def describe_acknowledgement(acknowledgement: dict[str, Any], destination_title: str | None = None) -> str:
    return _describe(list(acknowledgement["sources"]), acknowledgement["destination"], destination_title)


def acknowledgement_id(destination: dict[str, Any], sources: list[dict[str, Any]]) -> str:
    sides = sorted(
        json.dumps({"kind": s.get("kind"), "value": s.get("value")}, sort_keys=True, default=str) for s in sources
    )
    payload = json.dumps(
        {"destination": {"kind": destination.get("kind"), "value": destination.get("value")}, "sources": sides},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return "ack_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _registry_labels(table_ids: list[str]) -> dict[str, str]:
    from src.registry_view_name import display_name_for_registry_row
    from src.repositories import table_registry_repo
    from src.table_registry_read_scope import table_registry_read_scope

    labels: dict[str, str] = {}
    try:
        with table_registry_read_scope():
            registry = table_registry_repo()
            for table_id in table_ids:
                row = registry.get(table_id)
                if row is not None:
                    labels[table_id] = display_name_for_registry_row(row)
    except Exception:
        logger.warning("workflow readiness: table names for the disclosures could not be read", exc_info=True)
    return labels


def _collection_labels(corpus_ids: list[str]) -> dict[str, str]:
    from src.registry_view_name import collection_label
    from src.repositories import file_corpora_repo

    labels: dict[str, str] = {}
    try:
        corpora = file_corpora_repo()
        for corpus_id in corpus_ids:
            row = corpora.get(corpus_id)
            if row is not None and row.get("name"):
                labels[corpus_id] = collection_label(str(row["name"]), corpus_id)
    except Exception:
        logger.warning("workflow readiness: collection names for the disclosures could not be read", exc_info=True)
    return labels


def source_labels(sources: list[dict[str, Any]]) -> dict[tuple[Any, Any], str]:
    wanted: dict[str, list[str]] = {"agnes_table": [], "collection": []}
    for source in sources:
        value = source.get("value")
        if source.get("kind") in wanted and isinstance(value, str) and value not in wanted[source["kind"]]:
            wanted[source["kind"]].append(value)
    found = {
        "agnes_table": _registry_labels(wanted["agnes_table"]) if wanted["agnes_table"] else {},
        "collection": _collection_labels(wanted["collection"]) if wanted["collection"] else {},
    }
    labels: dict[tuple[Any, Any], str] = {}
    for kind, names in found.items():
        for value, name in names.items():
            clean = " ".join(str(name).split())
            if clean and clean != value:
                labels[(kind, value)] = clean
    shown: dict[tuple[Any, str], list[Any]] = {}
    for kind, values in wanted.items():
        for value in values:
            shown.setdefault((kind, labels.get((kind, value), value)), []).append(value)
    for (kind, name), values in shown.items():
        if len(values) > 1:
            for value in values:
                if (kind, value) in labels:
                    labels[(kind, value)] = f"{name} ({value})"
    return labels


def _step_network_state() -> str:
    from src.workflows import step_network

    return step_network.sidecar_state()


def _sandbox_config() -> Any | None:
    try:
        from app.chat.config import load_chat_config
        from app.secrets import _state_dir

        return load_chat_config(_state_dir() / "instance.yaml")
    except Exception:
        logger.warning("workflow readiness: the sandbox configuration could not be read", exc_info=True)
        return None


class _Run:
    def __init__(self, artifact_id: str, now: datetime) -> None:
        self.artifact_id = artifact_id
        self.now = now
        self.checks: list[Check] = []
        self.asked = 0
        self.job_grant: dict[str, Any] | None = None

    def ok(
        self,
        code: str,
        message: str,
        *,
        path: str = "",
        subject: str | None = None,
        kind: CheckKind = "local",
        fix: fixes.Fix | None = None,
    ):
        self.checks.append(Check(code, "ok", kind, message, path, subject, fix))

    def red(
        self,
        code: str,
        message: str,
        *,
        path: str = "",
        subject: str | None = None,
        kind: CheckKind = "local",
        fix: fixes.Fix | None = None,
        person: str | None = None,
    ):
        fix = fix or fixes.default_fix(code, self.artifact_id, person)
        self.checks.append(Check(code, "red", kind, message, path, subject, fix))

    def warning(self, code: str, message: str, *, path: str = "", subject: str | None = None):
        fix = fixes.default_fix(code, self.artifact_id)
        self.checks.append(Check(code, "warning", "local", message, path, subject, fix))

    def unknown(
        self, code: str, message: str, *, path: str = "", subject: str | None = None, fix: fixes.Fix | None = None
    ):
        fix = fix or fixes.default_fix(code, self.artifact_id)
        self.checks.append(Check(code, "unknown", "probe", message, path, subject, fix))


def readiness(
    artifact_id: str,
    version_number: int | None = None,
    *,
    acknowledged: Collection[str] = (),
    probe: bool = True,
    now: datetime | None = None,
    prober: Prober | None = None,
    job_grant: dict[str, Any] | None = None,
    _depth: int = 0,
    _visited: frozenset[str] = frozenset(),
) -> ReadinessReport:
    started = time.perf_counter()
    clock = now or datetime.now(UTC)
    run = _Run(artifact_id, clock)
    run.job_grant = job_grant
    report = ReadinessReport(artifact_id, version_number, None, False, None)
    try:
        _evaluate(run, report, version_number, set(acknowledged), probe, prober, _depth, _visited)
    except Exception as exc:
        logger.exception("workflow readiness failed for %s", artifact_id)
        run.red("readiness_failed", f"the readiness check could not finish ({type(exc).__name__})")
    report.checks = run.checks
    report.ready = bool(run.checks) and all(c.status in PASSING for c in run.checks) and report.digest is not None
    report.probe_scope = _probe_scope(report, run, probe)
    report.to_confirm_count = sum(1 for c in run.checks if c.code == "disclosure_unacknowledged")
    report.blocking_count = sum(
        1 for c in run.checks if c.status not in PASSING and c.code != "disclosure_unacknowledged"
    )
    report.readiness_state = _readiness_state(report)
    report.duration_ms = int((time.perf_counter() - started) * 1000)
    if _depth == 0:
        logger.info(
            "workflow readiness artifact=%s version=%s ready=%s checks=%d red=%d unknown=%d probed=%d duration_ms=%d",
            artifact_id,
            report.version_number,
            report.ready,
            len(report.checks),
            sum(1 for c in report.checks if c.status == "red"),
            sum(1 for c in report.checks if c.status == "unknown"),
            report.probed_connections,
            report.duration_ms,
        )
    return report


def _readiness_state(report: ReadinessReport) -> ReadinessState:
    if report.blocking_count > 0 or report.digest is None or not report.checks:
        return "needs_attention"
    active = report.active_snapshot
    if (
        active is not None
        and report.current_activation_id == active["id"]
        and report.version_number == int(active["version_number"])
        and report.digest == active["definition_digest"]
        and report.authority_epoch is not None
        and int(active["authority_epoch"]) == report.authority_epoch
        and active.get("owner_user_id") == report.owner_user_id
        and ((active.get("pins") or {}).get("tools") or {}) == (report.pins.get("tools") or {})
    ):
        recorded = {
            item["pair_id"]
            for item in active.get("acknowledgements") or []
            if isinstance(item, dict) and item.get("pair_id")
        }
        required = {pair["pair_id"] for pair in report.disclosure["acknowledgements_required"]}
        if required <= recorded:
            return "active_ok"
    return "ready_to_activate"


def _probe_scope(report: ReadinessReport, run: _Run, probe: bool) -> Literal["local", "recent", "live"]:
    if not probe:
        return "local"
    if report.probed_connections > 0 or run.asked > 0:
        return "live"
    if any(c.code == "connection_reachable" for c in run.checks):
        return "recent"
    return "local"


def _evaluate(
    run: _Run,
    report: ReadinessReport,
    version_number: int | None,
    acknowledged: set[str],
    probe: bool,
    prober: Prober | None,
    depth: int,
    visited: frozenset[str],
) -> None:
    from src.repositories import workflow_activations_repo, workflows_repo

    workflow = workflows_repo().get(run.artifact_id)
    if workflow is None:
        run.red("not_a_workflow", "this artifact is not a workflow")
        return
    report.authority_epoch = int(workflow["authority_epoch"])
    owner = workflow["owner_user_id"]
    report.owner_user_id = owner
    active = workflow_activations_repo().get_active(run.artifact_id)
    report.current_activation_id = active["id"] if active else None
    report.active_snapshot = active
    if version_number is None:
        version_number = active["version_number"] if active else None
    version = (
        workflows_repo().get_version(run.artifact_id, version_number)
        if version_number is not None
        else workflows_repo().latest_version(run.artifact_id)
    )
    if version is None:
        run.red("version_missing", "that version does not exist")
        return
    report.version_number = int(version["version_number"])
    report.digest = version["digest"]
    definition = version["definition"]
    report.changes = _changes_against(run.artifact_id, active, version)

    if workflow["paused_at"] is not None:
        from src.workflows.errors import paused_message

        run.red("workflow_paused", paused_message(workflow["paused_reason"]))
    else:
        run.ok("workflow_running", "the workflow is not paused")
    if owner is None or not rights.user_is_active(owner):
        run.red("owner_inactive", "the workflow's owner is not an active account")
        return
    run.ok("owner_active", "the owner's account is active")

    validated = _definition_checks(run, version, owner)
    _steps_check(run, definition)
    _budget_check(run, definition)
    contracts_used = view.used_contracts(definition)
    report.pins["contracts"] = contract_registry.fingerprints_for(contracts_used)
    borrowed = _borrowed_connections(definition)
    _binding_checks(run, definition, owner, borrowed)
    _starter_checks(run, definition, owner)
    _escalation_checks(run, definition, owner)
    _form_checks(run, report, definition, owner)
    _data_read_checks(run, report, definition, owner)
    _agent_data_checks(run, report, definition, owner)
    _web_read_checks(run, report, definition)
    agents = _agent_checks(run, report, definition, owner)
    loans, loaned_agents = _borrowed_checks(run, definition, owner)
    agents.update(loaned_agents)
    _step_budget_checks(run, definition, agents)
    _sandbox_checks(run, definition)
    connection_sources = _connection_checks(run, definition, owner)
    consent_pins = _consent_checks(run, report, definition, owner, connection_sources)
    report.pins["consents"] = consent_pins
    _email_checks(run, report, definition, owner, validated, probe)
    _phone_checks(run, definition, owner)
    _job_grant_checks(run, definition, owner)
    report.pins["connections"] = {
        rights.norm_connection(name): source["id"] for (_who, name), source in connection_sources.items()
    }
    _mutation_checks(run, definition, owner)
    _tool_checks(run, report, definition, owner)
    _agent_contract_read_checks(run, definition, owner)
    _jira_checks(run, definition, owner, probe)
    _nested_checks(run, report, definition, owner, probe, prober, depth, visited | {run.artifact_id})
    _disclosure_checks(run, report, validated.disclosure, acknowledged, definition)
    report.pins["agents"] = {slug: data["agent_id"] for slug, data in agents.items()}
    if loans:
        report.pins["borrowed_agents"] = loans
    report.execution_snapshot["agents"] = _snapshot_agents(definition, agents, owner)
    if validated.valid:
        _redo_budget_checks(run, definition, report.execution_snapshot["agents"])
    report.execution_snapshot["approvers"] = _approver_checks(run, definition, owner, loans, loaned_agents)
    if probe:
        _probe_checks(run, report, connection_sources, prober)


def _changes_against(artifact_id: str, active: dict[str, Any] | None, version: dict[str, Any]) -> dict[str, Any]:
    from src.repositories import workflows_repo
    from src.workflows.changes import step_changes

    if active is None:
        return {"against_version": None, "against_activation_id": None, **step_changes(None, version["definition"])}
    base_number = int(active["version_number"])
    if base_number == int(version["version_number"]):
        diff: dict[str, Any] = {"steps": [], "other": []}
    else:
        base = workflows_repo().get_version(artifact_id, base_number)
        diff = step_changes(base["definition"] if base else None, version["definition"])
    return {"against_version": base_number, "against_activation_id": active["id"], **diff}


def _definition_checks(run: _Run, version: dict[str, Any], owner: str) -> Any:
    from src.workflows import service

    result = service.validate(
        version["definition"], owner_user_id=owner, artifact_id=run.artifact_id, actor={"id": owner}
    )
    if result.valid and result.digest == version["digest"]:
        run.ok("definition_valid", "the definition is valid")
    elif result.valid:
        run.red("definition_changed", "the definition no longer matches its saved digest")
    else:
        for issue in result.errors[:20]:
            run.red("definition_invalid", issue.message, path=issue.path)
    drift = contract_registry.detect_drift(version.get("contract_fingerprints") or {})
    if drift:
        for item in drift:
            run.red(
                "contract_drift", f"action {item.name} has {item.code} since the version was saved", subject=item.name
            )
    else:
        run.ok("contracts_current", "every action contract is as it was when the version was saved")
    return result


def _steps_check(run: _Run, definition: dict[str, Any]) -> None:
    if definition.get("do"):
        run.ok("has_steps", "the workflow has steps", path="do")
    else:
        run.red("no_steps", "the workflow has no steps yet: add one", path="do")


def _budget_check(run: _Run, definition: dict[str, Any]) -> None:
    cap = (definition.get("budget") or {}).get("usd")
    if cap is not None:
        run.ok("budget_cap", f"the run is capped at {cap} USD", path="budget")
        return
    spenders = view.spending_steps(definition)
    if spenders:
        run.red("budget_cap_missing", budget_cap_message(spenders), path="budget", subject=spenders[0])
    else:
        run.ok("budget_cap_not_needed", "no step can spend money, so the run needs no dollar cap", path="budget")


def budget_cap_message(spenders: list[str]) -> str:
    named = ", ".join(spenders[:3]) + (f" and {len(spenders) - 3} more" if len(spenders) > 3 else "")
    return (
        f"the workflow has no dollar cap, but step {named} can spend money (an agent, an agent approver, a phone "
        "call or a nested workflow): add budget.usd"
    )


def _step_budget_checks(run: _Run, definition: dict[str, Any], agents: dict[str, dict[str, Any]]) -> None:
    from decimal import Decimal, InvalidOperation

    from app.agent_execution_policy import get_execution_policy
    from src.workflows.agent_steps import step_reservation_bound
    from src.workflows.profiles import compose_step_profile

    raw_cap = (definition.get("budget") or {}).get("usd")
    if raw_cap is None:
        return
    try:
        cap = Decimal(str(raw_cap))
        ceiling = Decimal(str(get_execution_policy().run_budget_usd_ceiling))
    except (InvalidOperation, ValueError):
        return
    for step_name, body in view.iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or "agent" not in body:
            continue
        agent = next((a for a in view.agent_steps(definition) if a.name == step_name), None)
        data = agents.get(agent.slug) if agent else None
        if data is None:
            continue
        profile = compose_step_profile(data["profile"], body.get("profile")) or {}
        bound = step_reservation_bound(profile.get("run_budget_usd"), (body.get("budget") or {}).get("usd"), ceiling)
        if bound > cap:
            run.red(
                "step_budget_exceeds_run",
                f"Step {body.get('title') or step_name} may spend up to {bound} USD, more than the workflow's "
                f"budget of {cap} USD a run, so it could not start. Lower the step's budget or raise the "
                f"workflow's.",
                path=f"do.{step_name}.budget",
                subject=step_name,
            )


def _agent_bounds(definition: dict[str, Any], snapshot: dict[str, dict[str, Any]]) -> dict[str, Any]:
    from decimal import Decimal, InvalidOperation

    from app.agent_execution_policy import get_execution_policy
    from src.workflows.agent_steps import step_reservation_bound

    try:
        ceiling = Decimal(str(get_execution_policy().run_budget_usd_ceiling))
    except (InvalidOperation, ValueError):
        return {}
    bounds: dict[str, Any] = {}
    for name, body in view.iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or "agent" not in body:
            continue
        resolved = snapshot.get(name)
        if resolved is None:
            continue
        profile = resolved.get("profile") or {}
        try:
            bounds[name] = step_reservation_bound(
                profile.get("run_budget_usd"), (body.get("budget") or {}).get("usd"), ceiling
            )
        except (InvalidOperation, ValueError):
            continue
    return bounds


def _has_approval(item: Any) -> bool:
    from src.workflows.approval_policy import parse_policy

    return any(
        isinstance(body, dict) and bool(parse_policy(body.get("approval"))) for _, body in view.iter_steps([item])
    )


def _rework_blocks(steps: list[Any], found: list[tuple[str, dict]]) -> None:
    for item in steps:
        if not isinstance(item, dict):
            continue
        for name, body in item.items():
            if not isinstance(body, dict):
                continue
            if isinstance(body.get("rework"), dict):
                found.append((name, body["rework"]))
            if isinstance(body.get("do"), list):
                _rework_blocks(body["do"], found)
            for case in body.get("switch") or []:
                if not isinstance(case, dict):
                    continue
                for key in ("do", "default"):
                    if isinstance(case.get(key), list):
                        _rework_blocks(case[key], found)
            for branch_name, branch in (body.get("fork") or {}).items():
                if isinstance(branch, dict):
                    _rework_blocks([{branch_name: branch}], found)


class _RoundScan:
    def __init__(self) -> None:
        self.first: str | None = None
        self.stopped = False

    def walk(self, steps: list[Any]) -> None:
        for item in steps:
            if self.stopped:
                return
            if not isinstance(item, dict):
                continue
            for name, body in item.items():
                if self.stopped:
                    return
                if not isinstance(body, dict):
                    continue
                if "agent" in body:
                    self.first = name
                    self.stopped = True
                    return
                if isinstance(body.get("do"), list):
                    self.walk(body["do"])
                    continue
                if _has_approval({name: body}):
                    self.stopped = True
                    return


def _redo_budget_checks(run: _Run, definition: dict[str, Any], snapshot: dict[str, dict[str, Any]]) -> None:
    from decimal import Decimal, InvalidOperation

    try:
        cap = Decimal(str((definition.get("budget") or {}).get("usd")))
    except (InvalidOperation, ValueError):
        return
    bounds = _agent_bounds(definition, snapshot)
    blocks: list[tuple[str, dict]] = []
    _rework_blocks(list(definition.get("do") or []), blocks)
    for block_name, block in blocks:
        scan = _RoundScan()
        scan.walk(block.get("do") or [])
        first_agent = scan.first
        if first_agent is None or first_agent not in bounds:
            continue
        bound = bounds[first_agent]
        if cap <= bound:
            run.red(
                "budget_redo_unfundable",
                f"If you send the text back, the workflow cannot afford to rewrite it: {first_agent} can start only "
                f"while its whole bound of {bound} USD still fits in the budget on top of what the run has already "
                f"spent, the first round always spends something, and the budget is {cap} USD",
                path=f"do.{block_name}.rework",
                subject=first_agent,
                fix=fixes.designer_fix(_redo_budget_fix(first_agent, cap, bound), workflow_id=run.artifact_id),
            )


def _redo_budget_fix(step: str, cap: Any, bound: Any) -> str:
    half = cap / 2
    return (
        f"set step {step}'s budget below the workflow budget, leaving room for what the steps before the rewrite "
        f"spend (for example budget: {{usd: {_usd(half)}}}), or raise the workflow budget above {_usd(bound)} USD"
    )


def _usd(amount: Any) -> str:
    return format(amount.normalize(), "f")


def _borrowed_connections(definition: dict[str, Any]) -> set[tuple[str, str]]:
    from src.workflows.consents import required_consents

    out: set[tuple[str, str]] = set()
    for req in required_consents(definition):
        source = rights.find_connection(req.connection_ref or req.connection)
        out.add((req.connection, str(source["id"]) if source is not None else ""))
    return out


def _is_borrowed(name: str, ref: str, borrowed: set[tuple[str, str]]) -> bool:
    wanted = rights.norm_connection(name)
    source = rights.find_connection(ref)
    sid = str(source["id"]) if source is not None else None
    if any(p == wanted and (s == "" or s == sid) for p, s in borrowed):
        return True
    if wanted in rights.PROVIDER_CONNECTIONS:
        return False
    return any(p == rights.norm_connection(ref) for p, _s in borrowed)


def _role_check(run: _Run, owner: str, address: str, path: str) -> None:
    from src.people import roles
    from src.people.switch import people_enabled
    from src.repositories import users_repo

    if not people_enabled():
        run.red(
            "role_unresolved", f"{address}: role bindings need the People section, which is switched off", path=path
        )
        return
    try:
        found = roles.resolve(address, users_repo().get_by_id(owner) or {})
    except roles.RoleRefused as refusal:
        run.red("role_unresolved", f"{refusal.message} ({refusal.code})", path=path)
        return
    person = found["person"]
    run.ok("binding_role", f"{address} is {person.get('name') or person['email']} today", path=path)


def _binding_checks(run: _Run, definition: dict[str, Any], owner: str, borrowed: set[tuple[str, str]]) -> None:
    escalation_only = _escalation_only_bindings(definition)
    for name, entry in (definition.get("bindings") or {}).items():
        kind = next((k for k in entry if k != "owner"), None)
        value = str(entry.get(kind)) if kind else ""
        path = f"bindings.{name}"
        if name in escalation_only:
            continue
        if kind == "person":
            person = rights.user_by_email(value) if isinstance(value, str) else None
            if person is None or not rights.user_is_active(person["id"]):
                run.red("binding_person", f"{value} is not an active person", path=path)
            else:
                run.ok("binding_person", f"{value} is an active person", path=path)
        elif kind == "role":
            _role_check(run, owner, value, path)
        elif kind == "artifact":
            result = rights.artifact_rights(owner, value, "manage")
            if result.ok:
                run.ok("binding_artifact", "the owner can change the artifact", path=path)
            else:
                run.red("binding_artifact", result.message, path=path)
        elif kind == "connection" and _is_borrowed(name, value, borrowed):
            run.ok("binding_connection", f"connection {value} is lent by a consenter", path=path)
        elif kind == "connection":
            result = rights.connection_rights(owner, value)
            if result.ok:
                run.ok("binding_connection", f"connection {value} is available to the owner", path=path)
            else:
                run.red("binding_connection", result.message, path=path)
        elif kind in ("agent", "collection"):
            continue
        elif kind == "web_domain":
            problem = web_sources.binding_problem(value)
            if problem is None:
                run.ok("binding_web_domain", f"public pages of {value} may be read", path=path)
            else:
                run.red("binding_web_domain", problem, path=path)
        else:
            run.ok("binding_resolves", f"{kind} {value} is fixed in the definition", path=path)


def _escalations(definition: dict[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    return [
        (name, body, body["escalate"])
        for name, body in view.iter_steps(definition.get("do") or [])
        if isinstance(body, dict) and "human" in body and isinstance(body.get("escalate"), dict)
    ]


def _escalation_only_bindings(definition: dict[str, Any]) -> set[str]:
    targets = set()
    for _name, _body, escalate in _escalations(definition):
        found = view.binding_entry(definition, escalate.get("to"))
        if found is not None and found[0] in ("person", "role"):
            targets.add(str(escalate["to"]).removeprefix("$bindings."))
    if not targets:
        return set()
    return targets - view.referenced_bindings(_without_escalations(definition))


def _without_escalations(item: Any) -> Any:
    if isinstance(item, dict):
        return {key: _without_escalations(value) for key, value in item.items() if key != "escalate"}
    if isinstance(item, list):
        return [_without_escalations(value) for value in item]
    return item


def _person_at(definition: dict[str, Any], owner: str, ref: Any) -> tuple[dict[str, Any] | None, str]:
    from src.people import roles
    from src.people.switch import people_enabled
    from src.repositories import users_repo

    found = view.binding_entry(definition, ref)
    if found is None:
        return None, f"{ref} names no person"
    kind, address = found[0], str(found[1])
    if kind == "role":
        if not people_enabled():
            return None, f"{address} needs the People section, which is switched off"
        try:
            person = roles.resolve(address, users_repo().get_by_id(owner) or {})["person"]
        except roles.RoleRefused as refusal:
            return None, refusal.message
        user = users_repo().get_by_id(person["user_id"]) if person.get("user_id") else None
    else:
        user = users_repo().get_by_id(address) or users_repo().get_by_email_ci(address)
    if user is None or user.get("active") is False:
        return None, f"{address} is not an active person"
    return user, ""


def _manager_of(person: dict[str, Any], owner: str) -> tuple[dict[str, Any] | None, str]:
    from src.people import roles
    from src.people.switch import people_enabled
    from src.repositories import users_repo

    if not people_enabled():
        return None, "a manager is looked up in the People section, which is switched off"
    try:
        found = roles.resolve(f"manager:{person['email']}", users_repo().get_by_id(owner) or {})["person"]
    except roles.RoleRefused as refusal:
        return None, refusal.message
    user = users_repo().get_by_id(found["user_id"]) if found.get("user_id") else None
    if user is None or user.get("active") is False:
        return None, f"the manager of {person['email']} is not an active person"
    return user, ""


def _escalation_checks(run: _Run, definition: dict[str, Any], owner: str) -> None:
    for name, body, escalate in _escalations(definition):
        step = fixes.step_label(name)
        path = f"do.{name}.escalate"
        to = escalate.get("to")
        first, _ = (None, "") if body.get("human") == RUN_STARTER else _person_at(definition, owner, body.get("human"))
        if to == ESCALATE_TO_MANAGER:
            if first is None:
                continue
            second, problem = _manager_of(first, owner)
        else:
            second, problem = _person_at(definition, owner, to)
        if second is not None and first is not None and second["id"] == first["id"]:
            second, problem = None, f"it would go back to {first.get('name') or first['email']}, who is asked first"
        if second is None:
            run.warning(
                "escalation_unresolved",
                f"{step} has nobody to escalate to today: {problem.rstrip('.')}. An unanswered question stays with "
                "the first person and the owner is told",
                path=path,
                subject=name,
            )
        else:
            run.ok(
                "escalation",
                f"{step} goes to {second.get('name') or second['email']} after {escalate.get('after_hours')} hours "
                "without an answer",
                path=path,
                subject=name,
            )


_STARTS_BY_ITSELF = {"schedule": "a schedule", "webhook": "a webhook", "event": "a Jira event"}


def _starter_checks(run: _Run, definition: dict[str, Any], owner: str) -> None:
    trigger = definition.get("trigger")
    start = next(iter(trigger), None) if isinstance(trigger, dict) and len(trigger) == 1 else None
    for name, body in view.iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or body.get("human") != RUN_STARTER:
            continue
        who = _fallback_name(definition, body.get("fallback"), owner)
        step = fixes.step_label(name)
        if start in _STARTS_BY_ITSELF:
            text = (
                f"{step} asks whoever started the run; {_STARTS_BY_ITSELF[start]} starts this workflow, "
                f"so {who} answers its live runs"
            )
        else:
            text = (
                f"{step} asks whoever started the run; a run nobody started, such as one nested in a "
                f"scheduled workflow, goes to {who}"
            )
        run.ok("human_starter", text, path=f"do.{name}.human", subject=name)


def _fallback_name(definition: dict[str, Any], fallback: Any, owner: str) -> str:
    if fallback is None:
        return f"the owner {person_name(owner)}"
    found = view.binding_entry(definition, fallback)
    if found is None:
        return str(fallback)
    kind, address = found[0], str(found[1])
    if kind == "person":
        person = rights.user_by_email(address)
        return str((person or {}).get("name") or address)
    return f"whoever holds {address}"


def _form_checks(run: _Run, report: ReadinessReport, definition: dict[str, Any], owner: str) -> None:
    spec = form_rules.form_spec(definition)
    if spec is None:
        return
    schema = form_rules.schema_for(definition)
    if schema is None:
        run.red("form_schema", "the form's fields are not valid", path="trigger.form.fields")
        return
    run.ok("form_schema", "the form's fields are valid", path="trigger.form.fields")
    submitters: set[str] = set()
    bindings = definition.get("bindings") or {}
    for name in form_rules.submitter_bindings(spec):
        email = (bindings.get(name) or {}).get("person")
        person = rights.user_by_email(email) if isinstance(email, str) else None
        if person is None or not rights.user_is_active(person["id"]) or not is_person(person):
            run.red(
                "form_submitter", f"{email} may submit the form but is not an active person", path="trigger.form.by"
            )
        else:
            submitters.add(person["id"])
            run.ok("form_submitter", f"{email} may submit the form", path="trigger.form.by")
    approvers: set[str] = set()
    for name in form_rules.approver_bindings(definition):
        email = (bindings.get(name) or {}).get("person")
        person = rights.user_by_email(email) if isinstance(email, str) else None
        if person is not None:
            approvers.add(person["id"])
    overlap = (submitters & approvers) - {owner}
    if overlap:
        run.red(
            "form_submitter_approves",
            "a person who may submit the form is also named as an approver: a submitter does not approve their own submission",
            path="trigger.form.by",
        )
    report.pins["form"] = {"schema_digest": form_rules.schema_digest(schema), "submitter_user_ids": sorted(submitters)}


def _data_read_checks(run: _Run, report: ReadinessReport, definition: dict[str, Any], owner: str) -> None:
    from src.workflows import data_sources
    from src.workflows.actions.errors import ActionRefused

    tables: dict[str, list[str]] = {}
    for name, contract_name, call_input in view.call_steps(definition):
        if contract_name not in data_sources.SQL_CONTRACTS:
            continue
        if contract_name == data_sources.RECIPIENTS:
            _recipients_cap_check(run, name, call_input)
        where = f"do.{name}.input.sql"
        sql = call_input.get("sql") if isinstance(call_input, dict) else None
        problem = data_sources.static_sql_problem(sql)
        if problem is not None:
            run.red("data_sql_invalid", problem, path=where, subject=name)
            continue
        try:
            found = data_sources.table_identities(str(sql))
        except ActionRefused as exc:
            run.red("data_tables_unresolved", exc.message, path=where, subject=name)
            continue
        except Exception:
            logger.warning("workflow readiness: the tables of step %s could not be read", name, exc_info=True)
            run.red("data_tables_unresolved", "the tables this query reads could not be looked up", path=where)
            continue
        denied = sorted(table for table in found if not data_sources.owner_can_read_table(owner, table))
        if denied:
            run.red(
                "data_table_access",
                f"the workflow's owner cannot read {', '.join(denied)}",
                path=where,
                subject=name,
            )
            continue
        tables[name] = sorted(found.values())
        run.ok(
            "data_tables_pinned", f"{name} reads {len(found)} table(s), pinned by identity", path=where, subject=name
        )
    collections: dict[str, str] = {}
    used = view.referenced_bindings(definition)
    for binding, entry in (definition.get("bindings") or {}).items():
        if not isinstance(entry, dict) or "collection" not in entry or binding not in used:
            continue
        collection = str(entry["collection"])
        path = f"bindings.{binding}"
        if data_sources.owner_can_read_collection(owner, collection):
            collections[binding] = collection
            run.ok("binding_collection", f"the owner can read collection {collection}", path=path)
            _tabular_collection_check(run, binding, collection, path)
        else:
            run.red("binding_collection", f"the owner cannot read collection {collection}", path=path)
    report.pins["tables"] = tables
    report.pins["collections"] = collections


TABULAR_SAMPLE = 200


def tables_instead_of(collection: str) -> list[str] | None:
    from src.ingest.formats import TABULAR_EXTS
    from src.repositories import corpus_files_repo

    try:
        files = corpus_files_repo().list_for_corpus(collection, limit=TABULAR_SAMPLE + 1)
    except Exception:
        logger.warning("workflow readiness: the files of collection %s could not be listed", collection, exc_info=True)
        return None
    if not files or len(files) > TABULAR_SAMPLE:
        return None
    tables: list[str] = []
    for row in files:
        detail = row.get("processing_detail")
        detail = detail if isinstance(detail, dict) else {}
        if row.get("processing_status") in ("pending", "processing"):
            name = str(row.get("filename") or "")
            if (name.rsplit(".", 1)[-1].lower() if "." in name else "") not in TABULAR_EXTS:
                return None
        elif detail.get("kind") != "tabular":
            return None
        tables.extend(str(t) for t in detail.get("derived_table_ids") or [] if t)
    return sorted(set(tables))


def _tabular_collection_check(run: _Run, binding: str, collection: str, path: str) -> None:
    tables = tables_instead_of(collection)
    if tables is None:
        return
    named = ", ".join(tables[:5]) + (f" and {len(tables) - 5} more" if len(tables) > 5 else "")
    where = f" ({named})" if named else ""
    run.red(
        "collection_files_are_tables",
        f"collection {collection} holds only files that Agnes turns into tables (CSV, XLSX, Parquet and similar), "
        f"so a search finds no passages in it. These files are tables; bind them as tables{where}",
        path=path,
        subject=binding,
        fix=fixes.designer_fix(
            f"remove the collection binding {binding} and list its tables under the agent step's data.tables{where}",
            workflow_id=run.artifact_id,
        )
        if named
        else None,
    )


def _agent_data_checks(run: _Run, report: ReadinessReport, definition: dict[str, Any], owner: str) -> None:
    from src.repositories import table_registry_repo
    from src.table_registry_read_scope import table_registry_read_scope
    from src.workflows import data_sources, step_data

    tables: dict[str, list[str]] = report.pins.setdefault("tables", {})
    for name, body in view.iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or "agent" not in body:
            continue
        wanted = step_data.declared(body)
        if wanted is None:
            continue
        where = f"do.{name}.data.tables"
        if not wanted["tables"]:
            run.ok("agent_data_collections", f"{name} reads only collections", path=f"do.{name}.data", subject=name)
            continue
        try:
            with table_registry_read_scope():
                registry = table_registry_repo()
                rows = {table: registry.get(table) for table in wanted["tables"]}
        except Exception:
            logger.warning("workflow readiness: the tables of agent step %s could not be read", name, exc_info=True)
            run.red("data_tables_unresolved", "the tables this agent step reads could not be looked up", path=where)
            continue
        missing = sorted(table for table, row in rows.items() if row is None)
        if missing:
            run.red(
                "data_table_missing",
                f"{', '.join(missing)} is not a registered table; pick tables from the catalog",
                path=where,
                subject=name,
            )
            continue
        denied = sorted(table for table in rows if not data_sources.owner_can_read_table(owner, table))
        if denied:
            run.red(
                "data_table_access",
                f"the workflow's owner cannot read {', '.join(denied)}",
                path=where,
                subject=name,
            )
            continue
        tables[name] = sorted(data_sources._identity(table, row) for table, row in rows.items())
        run.ok(
            "data_tables_pinned",
            f"{name} may query {len(rows)} table(s), pinned by identity",
            path=where,
            subject=name,
        )


def _recipients_cap_check(run: _Run, name: str, call_input: Any) -> None:
    from src.workflows.actions.recipients import ceiling

    limit = call_input.get("max") if isinstance(call_input, dict) else None
    allowed = ceiling()
    if isinstance(limit, int) and not isinstance(limit, bool) and limit > allowed:
        run.red(
            "recipients_over_ceiling",
            f"step {name} may contact up to {limit} people per run, but this instance allows at most {allowed}: "
            f"set max to {allowed} or less, or ask an admin to raise workflows.recipients_max_per_run",
            path=f"do.{name}.input.max",
            subject=name,
        )


def _web_read_checks(run: _Run, report: ReadinessReport, definition: dict[str, Any]) -> None:
    domains: dict[str, list[str]] = {}
    for name, contract_name, call_input in view.call_steps(definition):
        if contract_name != web_sources.FETCH:
            continue
        where = f"do.{name}.input.domains"
        scope: set[str] = set()
        for ref in (call_input.get("domains") if isinstance(call_input, dict) else None) or []:
            found = view.binding_entry(definition, ref) if isinstance(ref, str) else None
            if found and found[0] == web_sources.BINDING_KIND and web_sources.binding_problem(found[1]) is None:
                scope.add(found[1])
        if not scope:
            run.red("web_domains_missing", f"{name} names no valid web_domain binding", path=where, subject=name)
            continue
        domains[name] = sorted(scope)
        run.ok(
            "web_domains_pinned",
            f"{name} may read pages of {', '.join(domains[name])}, pinned at activation",
            path=where,
            subject=name,
        )
    report.pins["web_domains"] = domains


def _agent_owner(definition: dict[str, Any], step: view.AgentStep, owner: str) -> tuple[str | None, str | None]:
    if step.owner_ref is None:
        return owner, None
    found = view.binding_entry(definition, step.owner_ref)
    person = rights.user_by_email(found[1]) if found else None
    if person is None:
        return None, "the agent's owner is not a known person"
    return person["id"], None


def _agent_problem(result: rights.RightsResult, binding: str | None, slug: str, agent: dict[str, Any] | None) -> str:
    name = str((agent or {}).get("name") or "").strip() or slug
    if result.code == "agent_missing" and binding:
        return f"{fixes.step_label(binding)} is set to an agent that does not exist"
    if result.code == "agent_not_ready":
        return f"agent {name} is a draft"
    if result.code == "agent_paused":
        return f"agent {name} is paused"
    return result.message


def _agent_checks(
    run: _Run, report: ReadinessReport, definition: dict[str, Any], owner: str
) -> dict[str, dict[str, Any]]:
    from app.agent_execution_policy import load_effective_profile

    found: dict[str, dict[str, Any]] = {}
    for step in view.agent_steps(definition):
        path = f"do.{step.name}.agent"
        agent_owner, problem = _agent_owner(definition, step, owner)
        if problem or agent_owner is None:
            run.red("agent_owner", problem or "unknown agent owner", path=path, subject=step.slug)
            continue
        if agent_owner != owner:
            continue
        result, agent = rights.agent_rights(owner, step.slug)
        if not result.ok or agent is None:
            fix = fixes.default_fix(result.code, run.artifact_id)
            run.red(
                result.code,
                _agent_problem(result, step.binding, step.slug, agent),
                path=path,
                subject=step.slug,
                fix=replace(fix, steps=((step.name, fixes.step_label(step.name)),)) if fix else None,
            )
            continue
        run.ok("agent_ready", f"agent {step.slug} is ready", path=path, subject=step.slug)
        found[step.slug] = {
            "agent_id": agent["id"],
            "digest": rights.agent_digest(agent),
            "profile": load_effective_profile(agent["id"]),
        }
    return found


def _borrowed_checks(
    run: _Run, definition: dict[str, Any], owner: str
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    from app.agent_execution_policy import load_effective_profile
    from src.repositories import workflow_authority_repo

    pins: dict[str, dict[str, Any]] = {}
    found: dict[str, dict[str, Any]] = {}
    requirements = shared_agents.lent_requirements(definition, owner)
    if not requirements:
        return pins, found
    live = workflow_authority_repo().live_consents(run.artifact_id, run.now)
    for req in requirements:
        path = f"bindings.{req.binding}"
        if req.person_user_id is None or not rights.user_is_active(req.person_user_id):
            run.red(
                "agent_lender_unknown",
                f"{req.person_label} is not an active person",
                path=path,
                subject=req.slug,
            )
            continue
        result, agent = rights.agent_rights(req.person_user_id, req.slug)
        if not result.ok or agent is None:
            run.red(
                result.code,
                f"{req.person_label}: {result.message}",
                path=path,
                subject=req.slug,
                person=req.person_label,
            )
            continue
        row = next(
            (
                r
                for r in live
                if r["person_user_id"] == req.person_user_id
                and r["connection_ref"] == shared_agents.agent_connection(req.slug)
                and (r.get("scope") or {}).get("kind") == shared_agents.CONSENT_KIND
                and (r.get("scope") or {}).get("agent_id") == agent["id"]
                and all(shared_agents.covers((r.get("scope") or {}).get("operations"), op) for op in req.operations)
            ),
            None,
        )
        if row is None:
            run.red(
                "agent_loan_missing",
                f"{req.person_label} has not agreed to lend agent {req.slug} for {', '.join(req.operations)}",
                path=path,
                subject=req.slug,
                person=req.person_label,
            )
            continue
        try:
            spec = shared_agents.build_spec(agent, req.person_user_id)
        except shared_agents.SpecRefused as exc:
            run.red("agent_not_lendable", str(exc), path=path, subject=req.slug)
            continue
        run.ok("agent_lent", f"{req.person_label} lent agent {req.slug}", path=path)
        try:
            clone_id = shared_agents.pick_copy_id(spec, owner, run.artifact_id)
        except shared_agents.SpecRefused as exc:
            run.red("agent_not_lendable", str(exc), path=path, subject=req.slug)
            continue
        borrowed = {
            "consent_id": row["id"],
            "lender_user_id": req.person_user_id,
            "source_agent_id": agent["id"],
            "spec_digest": spec.digest,
            "agent_id": clone_id,
            "copy_digest": spec.copy_digest(),
            "borrower_user_id": owner,
        }
        pins[req.binding] = {**borrowed, "slug": shared_agents.slug_for(clone_id), "operations": list(req.operations)}
        found[f"{req.person_user_id}/{req.slug}"] = {
            "agent_id": clone_id,
            "digest": spec.agent_digest(clone_id),
            "profile": load_effective_profile(agent["id"]),
            "exec_slug": shared_agents.slug_for(clone_id),
            "borrowed": borrowed,
            "approver_view": {"system_prompt": spec.instructions, "model": spec.model},
        }
    return pins, found


def _agent_key(slug: str, agent_owner: str, owner: str) -> str:
    return slug if agent_owner == owner else f"{agent_owner}/{slug}"


def _approver_checks(
    run: _Run,
    definition: dict[str, Any],
    owner: str,
    loans: dict[str, dict[str, Any]] | None = None,
    loaned_agents: dict[str, dict[str, Any]] | None = None,
) -> dict[str, dict[str, Any]]:
    loans = loans or {}
    loaned_agents = loaned_agents or {}
    from connectors.llm.factory import _load_ai_config_or_none
    from src.workflows.approval_policy import parse_policy
    from src.workflows.approvals import approver_agent_problem
    from src.workflows.validator import iter_steps

    bindings = definition.get("bindings") or {}
    pins: dict[str, dict[str, Any]] = {}
    for name, body in iter_steps(definition.get("do") or []):
        if not isinstance(body, dict) or "approval" not in body:
            continue
        for stage in parse_policy(body["approval"]):
            binding = stage.binding if stage.mode == "agent" else None
            slug = (bindings.get(binding) or {}).get("agent") if binding else None
            if not slug or binding in pins:
                continue
            path = f"do.{name}.approval"
            lender = shared_agents.binding_owner(definition, binding) if binding else None
            if binding not in loans and lender is not None and lender[1] != owner:
                continue
            if binding in loans:
                loan = loans[binding]
                lent = next(v for v in loaned_agents.values() if v["agent_id"] == loan["agent_id"])
                problem = approver_agent_problem(lent["approver_view"], _load_ai_config_or_none())
                if problem:
                    run.red("approver_unusable", problem, path=path, subject=slug)
                    continue
                run.ok("approver_ready", f"lent approver agent {slug} is ready", path=path, subject=slug)
                pins[binding] = {"agent_id": loan["agent_id"], "slug": loan["slug"], "digest": lent["digest"]}
                continue
            result, agent = rights.agent_rights(owner, slug)
            if not result.ok or agent is None:
                fix = fixes.default_fix(result.code, run.artifact_id)
                run.red(
                    result.code,
                    _agent_problem(result, binding, slug, agent),
                    path=path,
                    subject=slug,
                    fix=replace(fix, steps=((name, fixes.step_label(name)),)) if fix else None,
                )
                continue
            problem = approver_agent_problem(agent, _load_ai_config_or_none())
            if problem:
                run.red("approver_unusable", problem, path=path, subject=slug)
                continue
            run.ok("approver_ready", f"approver agent {slug} is ready", path=path, subject=slug)
            pins[binding] = {"agent_id": agent["id"], "slug": slug, "digest": rights.agent_digest(agent)}
    return pins


def _snapshot_agents(
    definition: dict[str, Any], agents: dict[str, dict[str, Any]], owner: str
) -> dict[str, dict[str, Any]]:
    from src.workflows.profiles import compose_step_profile

    out: dict[str, dict[str, Any]] = {}
    for step in view.agent_steps(definition):
        agent_owner, _problem = _agent_owner(definition, step, owner)
        data = agents.get(_agent_key(step.slug, agent_owner or owner, owner))
        if data is None:
            continue
        out[step.name] = {
            "agent_id": data["agent_id"],
            "slug": step.slug,
            "agent_digest": data["digest"],
            "profile": compose_step_profile(data["profile"], step.profile),
            "sandbox": step.sandbox,
        }
        if data.get("borrowed"):
            out[step.name]["exec_slug"] = data["exec_slug"]
            out[step.name]["borrowed"] = data["borrowed"]
    return out


def _sandbox_checks(run: _Run, definition: dict[str, Any]) -> None:
    steps = view.agent_steps(definition)
    if not steps:
        return
    cfg = _sandbox_config()
    if cfg is None:
        run.red("sandbox_config_unreadable", "the sandbox configuration could not be read")
        return
    provider = getattr(cfg, "provider", None)
    if provider != "docker":
        run.red(
            "provider_cannot_confine",
            f"agent steps need the docker chat provider to confine the session; this instance runs {provider!r}",
            path=f"do.{steps[0].name}.agent",
        )
    if provider == "docker":
        state = _step_network_state()
        if state != "ok":
            from src.workflows import step_network

            run.red(
                "step_network_unavailable",
                step_network.unavailable_message(state),
                path=f"do.{steps[0].name}.agent",
            )
    for step in steps:
        path = f"do.{step.name}"
        profile = step.profile or {}
        template = profile.get("sandbox_template")
        if template:
            mapped = getattr(cfg, "docker_images", {}) if cfg is not None else {}
            if template not in mapped:
                run.red(
                    "template_unmapped",
                    f"sandbox template {template!r} has no image on this server and would silently use the default",
                    path=f"{path}.profile.sandbox_template",
                    fix=fixes.designer_fix(
                        "pick an available sandbox template or remove it",
                        f"add an image mapping for '{template}'",
                        fixes.SERVER_CONFIG,
                        run.artifact_id,
                    ),
                )
    if not any(
        c.code in {"provider_cannot_confine", "step_network_unavailable", "template_unmapped"} for c in run.checks
    ):
        run.ok("step_profiles_enforceable", "every step profile can be enforced")


def _lender_covers(operations: Collection[str]) -> Callable[[str], bool]:
    from src.workflows.consents import operation_matches

    return lambda name: operation_matches(tuple(operations), name)


def _connection_red(
    run: _Run,
    result: rights.RightsResult,
    ref: str,
    steps: tuple[tuple[str, str], ...],
    *,
    owner_id: str = "",
    message: str | None = None,
    path: str = "",
    subject: str | None = None,
    person_label: str | None = None,
) -> None:
    code = result.code
    fix: fixes.Fix | None = None
    if result.code == "connection_unknown":
        code = "connection_not_configured"
        fix = fixes.admin_fix(f"set up a connection named {ref}", "/admin/mcp-sources/new", steps)
    elif result.code == "connection_not_connected":
        if person_label is None:
            fix = fixes.Fix(
                text=f"Connect your own account to {ref}",
                actor="owner",
                link=fixes.own_connection_link(result.source_id) if result.source_id else None,
                steps=steps,
                owner_only=True,
                others_text=f"The owner {person_name(owner_id)} has to connect their {ref} account",
            )
        else:
            fix = fixes.Fix(
                text=f"{person_label} needs to connect their own account to {ref}",
                actor=f"person:{person_label}",
                steps=steps,
            )
    run.red(code, message or result.message, path=path, subject=subject, fix=fix)


def _connection_checks(run: _Run, definition: dict[str, Any], owner: str) -> dict[tuple[str, str], dict[str, Any]]:
    borrowed = _borrowed_connections(definition)
    sources: dict[tuple[str, str], dict[str, Any]] = {}
    for key, ref in sorted(view.owner_connections(definition).items()):
        if _is_borrowed(key, ref, borrowed):
            run.ok("connection_borrowed", f"connection {key} is lent by a consenter", subject=key)
            continue
        result = rights.connection_rights(owner, ref)
        if result.ok:
            run.ok("connection_available", f"connection {ref} is available to the owner", subject=key)
            source = rights.find_connection(ref)
            if source is not None:
                sources[(owner, key)] = source
        else:
            _connection_red(run, result, ref, fixes.steps_for_provider(definition, key), owner_id=owner, subject=key)
    return sources


def _reactivate_fix(
    artifact_id: str, version: int | None, text: str, others: str, steps: tuple[tuple[str, str], ...] = ()
) -> fixes.Fix:
    link = f"/workflows/{quote(artifact_id, safe='')}?activate={version}" if version is not None else None
    return fixes.Fix(text=text, actor="owner", link=link, steps=steps, owner_only=True, others_text=others)


def _rebind_fix(artifact_id: str, provider: str) -> fixes.Fix:
    what = f"point the {provider} binding at an existing connection, then activate this version again"
    return fixes.Fix(
        text=f"In the workflow designer, {what}. This blocked run keeps its old connection and ends as replaced",
        actor="owner",
        link=fixes.DESIGNER.format(wf=quote(artifact_id, safe="")),
        designer=True,
        manage_ask_text=fixes.ask_owner_to_change(what),
    )


def pinned_connection_problems(
    artifact_id: str, definition: dict[str, Any], owner: str, activation: dict[str, Any]
) -> list[Check]:
    run = _Run(artifact_id, datetime.now(UTC))
    pins = activation.get("pins") or {}
    version = activation.get("version_number")
    pinned = pins.get("connections") or {}
    lent: dict[str, list[dict[str, Any]]] = {}
    for consent in pins.get("consents") or []:
        lent.setdefault(rights.norm_connection(consent["connection"]), []).append(consent)
    for provider in sorted({rights.norm_connection(name) for name in view.owner_connections(definition)}):
        if provider not in pinned:
            run.red(
                "connection_not_pinned",
                f"this version was activated without a {provider} connection",
                subject=provider,
                fix=_reactivate_fix(
                    artifact_id,
                    version,
                    f"Activate this version again to pin the {provider} connection",
                    f"The owner has to activate this version again to pin the {provider} connection",
                ),
            )
    for provider, source_id in sorted(pinned.items()):
        steps = fixes.steps_for_provider(definition, provider)
        for consent in lent.get(provider) or [None]:
            subject = consent["person_user_id"] if consent else owner
            result = rights.source_rights(subject, source_id, provider)
            if result.ok:
                continue
            if result.code == "connection_unknown":
                if any(
                    c.code == "connection_pin_gone" and c.message.startswith(f"the {provider} ") for c in run.checks
                ):
                    continue
                bound = isinstance(((definition.get("bindings") or {}).get(provider) or {}).get("connection"), str)
                run.red(
                    "connection_pin_gone",
                    f"the {provider} connection this version was activated with no longer exists",
                    subject=provider,
                    fix=_rebind_fix(artifact_id, provider)
                    if bound
                    else _reactivate_fix(
                        artifact_id,
                        version,
                        f"Set up a {provider} connection, then activate this version again. "
                        "This blocked run keeps its old connection and ends as replaced; start a new run afterwards",
                        f"The owner has to set up a {provider} connection and activate this version again",
                    ),
                )
                continue
            _connection_red(
                run,
                result,
                provider,
                fixes.steps_for_provider(definition, provider, _lender_covers(consent["operations"]))
                if consent
                else steps,
                owner_id=owner,
                subject=person_name(subject) if consent else provider,
                person_label=person_name(subject) if consent else None,
            )
    return run.checks


def _parse_expiry(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _consent_checks(
    run: _Run,
    report: ReadinessReport,
    definition: dict[str, Any],
    owner: str,
    sources: dict[tuple[str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    from src.workflows.consents import operation_matches as consent_rules_matches
    from src.workflows.consents import required_consents, row_covers

    pins: list[dict[str, Any]] = []
    from src.repositories import workflow_authority_repo

    live = workflow_authority_repo().live_consents(run.artifact_id, run.now)
    for index, req in enumerate(required_consents(definition)):
        path = f"consents[{index}]"
        if req.person_user_id is None:
            run.red("consent_person_unknown", f"{req.person_label} is not a known person", path=path)
            continue
        if not rights.user_is_active(req.person_user_id):
            run.red("consent_person_inactive", f"{req.person_label} is not an active account", path=path)
            continue
        match = next(
            (
                row
                for row in live
                if row["person_user_id"] == req.person_user_id
                and rights.norm_connection(row["connection_ref"]) == req.connection
                and row_covers(row, req)
            ),
            None,
        )
        if match is None:
            run.red(
                "consent_missing",
                f"{req.person_label} has not agreed to lend {req.connection} for {', '.join(req.operations)}",
                path=path,
                subject=req.person_label,
                person=req.person_label,
            )
            continue
        wanted = view.destinations_for_connection(definition, req.connection, req.operations)
        scope_resources = match["scope"].get("resources")
        if scope_resources is not None:
            uncovered = sorted(d for d in wanted if not any(fnmatchcase(d, str(p)) for p in scope_resources))
            if uncovered:
                run.red(
                    "consent_resources",
                    f"{req.person_label}'s consent does not cover {', '.join(uncovered)}",
                    path=path,
                    subject=req.person_label,
                    person=req.person_label,
                )
                continue
        held_outputs = match["scope"].get("outputs")
        if isinstance(held_outputs, dict):
            fixed = view.fixed_outputs_for_connection(definition, req.connection, req.operations)
            clash = sorted(
                f"{field_name}={value}"
                for field_name, allowed in held_outputs.items()
                if allowed is not None
                for value in fixed.get(field_name, set()) - set(allowed)
            )
            if clash:
                run.red(
                    "consent_outputs",
                    f"{req.person_label}'s consent does not allow sending {', '.join(clash)}",
                    path=path,
                    subject=req.person_label,
                    person=req.person_label,
                )
                continue
        access = rights.connection_rights(req.person_user_id, req.connection_ref or req.connection)
        if not access.ok:
            _connection_red(
                run,
                access,
                req.connection_ref or req.connection,
                fixes.steps_for_provider(definition, req.connection, _lender_covers(req.operations)),
                message=f"{req.person_label}: {access.message}",
                path=path,
                subject=req.person_label,
                person_label=req.person_label,
            )
            continue
        run.ok("consent_given", f"{req.person_label} agreed to lend {req.connection}", path=path)
        source = rights.find_connection(req.connection_ref or req.connection)
        if source is not None:
            sources[(req.person_user_id, req.connection)] = source
        pins.append(
            {
                "person_user_id": req.person_user_id,
                "connection": req.connection,
                "operations": list(req.operations),
                "outputs": {k: list(v) for k, v in req.outputs.items()} if req.outputs is not None else None,
                "consent_id": match["id"],
            }
        )
    called = {name for _step, name, _input in view.call_steps(definition)}
    for provider, used in view.used_operations_by_provider(definition).items():
        provider_pins = [p for p in pins if rights.norm_connection(p["connection"]) == provider]
        if not provider_pins:
            continue
        for operation in sorted(used & called):
            if not any(consent_rules_matches(p["operations"], operation) for p in provider_pins):
                run.red(
                    "consent_operation_uncovered",
                    f"{operation} uses a lent connection but no given consent covers it",
                    subject=operation,
                )
    return pins


def _email_checks(
    run: _Run,
    report: ReadinessReport,
    definition: dict[str, Any],
    owner: str,
    validated: Any,
    probe: bool,
) -> None:
    from app.auth._common import smtp_configured
    from src.repositories import workflow_authority_repo
    from src.workflows import sender_identity as si

    used = view.used_contracts(definition) & {si.SEND_CONTRACT, si.REPLIES_CONTRACT}
    if not used:
        return
    if si.SEND_CONTRACT in used:
        if smtp_configured():
            run.ok("mail_relay_configured", "the instance has a mail relay")
        else:
            run.red(
                "mail_not_configured",
                "the instance has no usable mail relay configured (host missing or SMTP_PORT malformed), so no email can be sent",
            )
        from app.auth._common import smtp_settings

        if smtp_settings().insecure_login:
            run.red("mail_insecure", "the mail relay needs a login but TLS is off; no email is sent without TLS")
        from src.workflows import reply_mailbox as routing

        if si.REPLIES_CONTRACT not in used:
            if not routing.reply_address_template():
                run.ok(
                    "replies_not_received",
                    "no reply address is set, so emails go out without one: replies reach only the sender and "
                    "Agnes does not receive them",
                )
            elif problem := routing.routing_problem():
                run.red("replies_template_invalid", problem)
            else:
                run.ok("replies_template_set", "every email carries a reply address that the reply mailbox can search")
    if si.REPLIES_CONTRACT in used:
        _reply_mailbox_checks(run, probe)
    disclosure = getattr(validated, "disclosure", None) or {"acknowledgements_required": [], "blocked": []}
    email = si.sender_email(definition)
    user = rights.user_by_email(email) if email else None
    if email is None or user is None:
        run.red("sender_unknown", "the sender person is not a known account", subject=email)
        return
    if not rights.user_is_active(user["id"]):
        run.red("sender_inactive", f"{email} is not an active account", subject=email)
        return
    req = si.requirement(definition, disclosure) if si.SEND_CONTRACT in used else None
    if user["id"] == owner:
        run.ok("sender_is_owner", "the email is sent in the owner's own name")
    elif req is not None:
        live = workflow_authority_repo().live_consents(run.artifact_id, run.now)
        row = si.live_sender_row(live, req)
        recipients = ", ".join(req.recipients)
        replies = (
            f"replies are received and processed by Agnes at {req.reply_domain}"
            if req.reply_domain
            else "replies are not received by Agnes"
        )
        if row is None:
            run.red(
                "sender_consent_missing",
                f"{email} has not agreed to send to {recipients}; with the consent the sender confirms workflow "
                f"version {report.version_number}, the email action {req.contract_fingerprint}, that {replies} "
                f"and the digest {req.disclosure_digest} of the data that can reach the email",
                subject=email,
                person=email,
            )
        else:
            run.ok("sender_consent_given", f"{email} agreed to send to {recipients}", subject=email)
            report.pins["sender_identity"] = si.pin_for(req, row)


def _phone_checks(run: _Run, definition: dict[str, Any], owner: str) -> None:
    from app.switches import switch_value
    from src.repositories import users_repo
    from src.voice.config import outbound_config, twilio_credentials, voice_config, voice_credentials
    from src.voice.outbound import agent_problem, caller_id_for, public_url_problem
    from src.workflows.actions.phone import PHONE_CONTRACT

    steps = [
        (name, call_input) for name, contract, call_input in view.call_steps(definition) if contract == PHONE_CONTRACT
    ]
    if not steps:
        return
    if not switch_value(contract_registry.PHONE_SWITCH):
        run.red("voice_switched_off", "voice calls are not turned on on this instance")
        return
    run.ok("phone_switches_on", "voice calls are turned on")
    if voice_credentials() is None:
        run.red("voice_gemini_missing", "the Gemini API key for voice calls is not set")
    else:
        run.ok("voice_gemini_set", "the Gemini API key for voice calls is set")
    if twilio_credentials() is None:
        run.red("voice_twilio_missing", "the Twilio credentials for voice calls are not set")
    else:
        run.ok("voice_twilio_set", "the Twilio credentials for voice calls are set")
    try:
        from app.worker.kinds_voice import _extractor

        _extractor()
        run.ok("phone_extraction_llm", "an extraction model is configured for call summaries")
    except ValueError:
        run.red("phone_extraction_llm_missing", "no extraction model is configured, so a call cannot be summarised")
    url_problem = public_url_problem()
    if url_problem is not None:
        run.red(url_problem[0], url_problem[1])
    else:
        run.ok("phone_public_url_set", "Twilio can call this instance back over https at its public URL")
    if outbound_config().max_calls_per_day <= 0:
        run.red("phone_daily_cap_zero", "voice.outbound.max_calls_per_day is 0, so no call can be placed")
    config = voice_config()
    for name, call_input in steps:
        target = view.resolve_value(definition, (call_input or {}).get("agent"))
        if not isinstance(target, str):
            run.red("phone_agent_unknown", "the agent that makes the call is not bound", subject=name)
            continue
        result, agent = rights.agent_rights(owner, target)
        if not result.ok or agent is None:
            run.red("phone_agent_unavailable", result.message, subject=name)
            continue
        user = users_repo().get_by_id(owner)
        problem = agent_problem(dict(user), agent) if user else ("owner_missing", "the owner account is gone")
        if problem is not None:
            run.red("phone_agent_not_allowed", problem[1], subject=name)
        elif not caller_id_for(str(agent["id"]), config.enrolment_from_number):
            run.red("phone_caller_id_missing", "no number is set to ring from for this agent", subject=name)
        else:
            run.ok("phone_agent_ready", f"agent {target} may call and has a number to ring from", subject=name)


def _job_grant_checks(run: _Run, definition: dict[str, Any], owner: str) -> None:
    from app.services.data_app_jobs import schedulable
    from src.repositories import data_app_jobs_repo, data_apps_repo
    from src.workflows import exposure, job_grants

    steps = [
        (name, call_input)
        for name, contract, call_input in view.call_steps(definition)
        if contract == contract_registry.APP_JOB_CONTRACT
    ]
    if not steps or not exposure.is_instance_owner(owner):
        return
    grant = run.job_grant or job_grants.job_grant(run.artifact_id)
    if grant is None:
        run.red("job_not_granted", "no app job is granted to this workflow", subject=steps[0][0])
        return
    granted = f"job {grant['job_name']!r} of app {grant['app_slug']!r}"
    for name, call_input in steps:
        app = view.resolve_value(definition, (call_input or {}).get("app"))
        job = view.resolve_value(definition, (call_input or {}).get("job"))
        if isinstance(app, str) and isinstance(job, str) and (app, job) != (grant["app_slug"], grant["job_name"]):
            run.red(
                "job_not_granted",
                f"the step starts job {job!r} of app {app!r}, but the workflow is granted {granted}",
                subject=name,
            )
            continue
        app_row = data_apps_repo().get(grant["app_id"])
        runnable = app_row is not None and schedulable(app_row)
        if not runnable:
            run.red(
                "app_not_runnable",
                f"app {grant['app_slug']!r} is not deployed and running, so the {granted} cannot start",
                subject=name,
            )
        job_row = data_app_jobs_repo().get_job(grant["app_id"], grant["job_name"])
        if job_row is None:
            run.red("job_not_found", f"the app no longer declares the granted {granted}", subject=name)
            continue
        from src.workflows.param_schema import MISSING, literal_problems

        missing = [
            message
            for _param, message, kind in literal_problems(job_row.get("params"), (call_input or {}).get("params"))
            if kind == MISSING
        ]
        if missing:
            run.red(
                "job_params_invalid",
                f"the step does not set every param the {granted} needs: {missing[0]}",
                subject=name,
            )
            continue
        problem = job_grants.check_job_start(run.artifact_id, grant["app_id"], grant["job_name"], grant=grant)
        if problem == job_grants.JOB_HAS_SCHEDULE:
            run.red(
                "job_has_schedule",
                f"the granted {granted} still starts on its own schedule, so it would run twice",
                subject=name,
            )
        elif problem == job_grants.SERVICE_ACCOUNT_CHANGED:
            run.red(
                "service_account_changed",
                "the app is no longer bound to the service account the job was granted with",
                subject=name,
            )
        elif problem == job_grants.SERVICE_ACCOUNT_INACTIVE:
            run.red("service_account_inactive", "the service account the job runs as is not active", subject=name)
        elif problem is not None:
            run.red("job_not_granted", f"the {granted} cannot be started by this workflow", subject=name)
        elif runnable:
            run.ok("job_granted", f"the workflow may start the {granted}", subject=name)


def _reply_mailbox_checks(run: _Run, probe: bool) -> None:
    from src.workflows import reply_mailbox as rm

    problem = rm.routing_problem()
    if problem:
        run.red("replies_template_invalid", problem)
    else:
        run.ok("replies_template_set", "replies are received at the configured reply address")
    if not rm.trusted_authserv_id():
        run.red(
            "replies_authserv_missing",
            "workflows.email_trusted_authserv_id is not set, so no reply can be accepted",
        )
    else:
        run.ok("replies_authserv_set", "replies are accepted only with a DMARC pass from the trusted server")
    secret = rm.load_secret()
    if secret is None:
        run.red("replies_mailbox_missing", "the reply mailbox credentials are not set")
        return
    if not probe:
        run.ok("replies_mailbox_configured", "the reply mailbox credentials are set")
        return
    run.asked += 1
    try:
        rm.open_mailbox(secret).close()
    except rm.MailboxError as exc:
        run.red("replies_mailbox_unreachable", str(exc))
    else:
        run.ok("replies_mailbox_reachable", "the reply mailbox accepts the login and opens read-only")


def _tool_checks(run: _Run, report: ReadinessReport, definition: dict[str, Any], owner: str) -> None:
    from src.repositories import workflows_repo
    from src.workflows.actions.tools import tool_pin
    from src.workflows.consents import required_consents

    pins: dict[str, dict[str, Any]] = {}
    active = ((report.active_snapshot or {}).get("pins") or {}).get("tools") or {}
    requirements = required_consents(definition)
    for step, binding, tool, contract_name in view.tool_steps(definition):
        where = f"do.{step}.input.tool"
        steps = ((step, fixes.step_label(step)),)
        source = rights.find_connection(view.connection_ref(definition, binding))
        if source is None:
            continue
        who, whose = _credential_subject(requirements, binding, contract_name, owner) or (None, "")
        with workflows_repo().engine.connect() as conn:
            row, problem = rights.registered_tool(conn, str(source["id"]), tool)
            if row is None:
                run.red("tool_unavailable", problem or f"tool {tool} is not available", path=where, subject=step)
                continue
            read_gap = write_gap = None
            if who is not None and contract_name == contract_registry.TOOL_READ:
                read_gap = rights.read_tool_gap(conn, str(source["id"]), who, tool)
            elif who is not None:
                contract = view.effective_contract(definition, step, contract_registry.get_contract(contract_name))
                write_gap = rights.mutating_tool_gap_detail(conn, str(source["id"]), who, contract)
        if read_gap:
            run.red("tool_not_readable", f"step {step}: {read_gap} (checked for {whose})", path=where, subject=step)
            continue
        if write_gap:
            run.red(
                "mutating_tool_not_granted",
                f"Step '{step}' uses tool {tool}, which changes things outside: {write_gap.message} "
                f"(missing for {whose})",
                path=where,
                subject=step,
                fix=fixes.mutating_fix(write_gap, source, whose, steps),
            )
            continue
        pin = tool_pin(str(source["id"]), tool, row)
        pins[step] = pin
        before = active.get(step)
        if isinstance(before, dict) and before.get("tool") == tool and before != pin:
            _tool_changed(
                run,
                report,
                f"tool {tool} of step {step} changed since the active version was activated (its inputs or "
                "whether it changes things), so runs of the active version stop before calling it",
                where,
                step,
                steps,
            )
            continue
        run.ok("tool_pinned", f"step {step} uses tool {tool}, pinned with its inputs", path=where, subject=step)
    agent_of = {found.name: found for found in view.agent_steps(definition)}
    reads = view.agent_tool_reads(definition)
    borrowed = _borrowed_connections(definition) if reads else set()
    for step, binding, tool in reads:
        where = f"do.{step}.tools"
        steps = ((step, fixes.step_label(step)),)
        key = view.agent_tool_key(step, binding, tool)
        ref = view.connection_ref(definition, binding)
        source = rights.find_connection(ref)
        if source is None:
            continue
        if _is_borrowed(binding, ref, borrowed) and not _agent_reads_as_owner(run, owner, step, ref, source):
            continue
        with workflows_repo().engine.connect() as conn:
            row, problem = rights.registered_tool(conn, str(source["id"]), tool)
            agent_gap = rights.read_tool_gap(conn, str(source["id"]), owner, tool) if row is not None else None
        if row is None:
            run.red("tool_unavailable", problem or f"tool {tool} is not available", path=where, subject=step)
            continue
        if agent_gap:
            run.red("tool_not_readable", f"step {step}: {agent_gap}", path=where, subject=step)
            continue
        pin = tool_pin(str(source["id"]), tool, row)
        pins[key] = pin
        stepper = agent_of.get(step)
        policy_gap = (
            rights.agent_tool_gap(owner, stepper.slug, str(row["tool_id"]))
            if stepper is not None and stepper.owner_ref is None
            else None
        )
        if policy_gap:
            run.red("agent_tool_not_allowed", f"step {step}: {policy_gap}", path=where, subject=step)
            continue
        before = active.get(key)
        if isinstance(before, dict) and before != pin:
            _tool_changed(
                run,
                report,
                f"tool {tool} that step {step}'s agent may read changed since the active version was activated, "
                "so runs of the active version stop before this step starts",
                where,
                step,
                steps,
            )
            continue
        run.ok("tool_pinned", f"step {step}'s agent may read with tool {tool}, pinned", path=where, subject=step)
    report.pins["tools"] = pins


def _agent_reads_as_owner(run: _Run, owner: str, step: str, ref: str, source: dict[str, Any]) -> bool:
    access = rights.source_rights(owner, str(source["id"]), ref)
    if access.ok:
        return True
    _connection_red(
        run,
        access,
        ref,
        ((step, fixes.step_label(step)),),
        owner_id=owner,
        message=f"step {step}'s agent reads {ref} with the owner's own login, never a lent one, so the owner needs "
        f"their own access: {access.message}",
        path=f"do.{step}.tools",
        subject=step,
    )
    return False


def _agent_contract_read_checks(run: _Run, definition: dict[str, Any], owner: str) -> None:
    borrowed = _borrowed_connections(definition)
    if not borrowed:
        return
    for agent in view.agent_steps(definition):
        seen: set[str] = set()
        for name in (view.step_body(definition, agent.name) or {}).get("tools") or []:
            contract = contract_registry.get_contract(name) if isinstance(name, str) else None
            if contract is None or contract.credential_source != "owner_connection" or contract.provider in seen:
                continue
            seen.add(contract.provider)
            ref = view.connection_ref(definition, contract.provider)
            source = rights.find_connection(ref)
            if source is not None and _is_borrowed(contract.provider, ref, borrowed):
                _agent_reads_as_owner(run, owner, agent.name, ref, source)


def _tool_changed(
    run: _Run, report: ReadinessReport, what: str, where: str, step: str, steps: tuple[tuple[str, str], ...]
) -> None:
    version = report.version_number
    run.ok(
        "tool_changed_since_activation",
        f"{what}. This does not block activating version {version}, which pins the tool as it is now",
        path=where,
        subject=step,
        fix=_reactivate_fix(
            run.artifact_id,
            version,
            f"Check the step against the tool's current inputs, then activate version {version} to pin the tool as "
            "it is now",
            f"The owner has to activate version {version} to pin the tool as it is now",
            steps,
        ),
    )


def _credential_subject(requirements: list[Any], provider: str, operation: str, owner: str) -> tuple[str, str] | None:
    from src.workflows.consents import operation_matches

    lent = [r for r in requirements if r.connection == rights.norm_connection(provider)]
    if not lent:
        return owner, f"the owner {person_name(owner)}"
    lender = next((r for r in lent if r.person_user_id and operation_matches(r.operations, operation)), None)
    if lender is None or lender.person_user_id is None:
        return None
    return lender.person_user_id, f"the lender {lender.person_label}"


def _mutation_checks(run: _Run, definition: dict[str, Any], owner: str) -> None:
    from src.repositories import workflows_repo
    from src.workflows.consents import required_consents

    requirements = required_consents(definition)
    for provider, used in view.used_operations_by_provider(definition).items():
        source = rights.find_connection(view.connection_ref(definition, provider))
        if source is None:
            continue
        for operation in sorted(used):
            contract = contract_registry.get_contract(operation)
            if contract is None or contract.effect != "write" or contract.name in contract_registry.GENERIC_TOOLS:
                continue
            subject = _credential_subject(requirements, provider, operation, owner)
            if subject is None:
                continue
            who, whose = subject
            with workflows_repo().engine.connect() as conn:
                gap = rights.mutating_tool_gap_detail(conn, source["id"], who, contract)
            if gap:
                steps = fixes.steps_calling(definition, operation)
                names = ", ".join(f"'{label}'" for _id, label in steps) or "A step"
                run.red(
                    "mutating_tool_not_granted",
                    f"Step {names} uses {contract.title} ({operation}), which changes things outside: "
                    f"{gap.message} (missing for {whose})",
                    subject=operation,
                    fix=fixes.mutating_fix(gap, source, whose, steps),
                )


def person_name(user_id: str) -> str:
    from src.repositories import users_repo

    row = users_repo().get_by_id(user_id) or {}
    return str(row.get("name") or row.get("email") or user_id)


def _jira_projects(definition: dict[str, Any]) -> dict[str, tuple[str, bool]]:
    found: dict[str, tuple[str, bool]] = {}
    for step, contract, call_input in view.call_steps(definition):
        if contract != "jira.create_issue" or not isinstance(call_input, dict):
            continue
        value = view.resolve_value(definition, call_input.get("project"))
        if not isinstance(value, str):
            continue
        description = call_input.get("description")
        provided = description is not None and not (isinstance(description, str) and description.strip() == "")
        first_step, all_provide = found.get(value, (step, True))
        found[value] = (first_step, all_provide and provided)
    return found


def _jira_subject(definition: dict[str, Any], owner: str) -> str:
    from src.workflows.consents import operation_matches, required_consents

    for req in required_consents(definition):
        if req.connection == "jira" and req.person_user_id and operation_matches(req.operations, "jira.create_issue"):
            return req.person_user_id
    return owner


def _jira_checks(run: _Run, definition: dict[str, Any], owner: str, probe: bool) -> None:
    from src.workflows.actions import jira

    projects = _jira_projects(definition)
    if not projects:
        return
    source = rights.find_connection(view.connection_ref(definition, "jira"))
    subject = _jira_subject(definition, owner)
    for project, (step, provides_description) in sorted(projects.items()):
        try:
            site, key, issue_type = jira.parse_project(project)
        except ValueError as exc:
            run.red("jira_project_invalid", str(exc), subject=step)
            continue
        if not probe or source is None:
            continue
        run.asked += 1
        try:
            fetched = jira.fetch_required_fields(source, subject, site, key, issue_type)
        except Exception as exc:  # noqa: BLE001
            run.unknown(
                "jira_issue_type_unchecked",
                f"could not read the fields of {issue_type} in {key} ({probe_failure_reason(exc)})",
                subject=step,
            )
            continue
        if fetched is None:
            run.unknown(
                "jira_issue_type_unchecked", f"the fields of {issue_type} in {key} were not understood", subject=step
            )
            continue
        extra, needs_description = fetched
        if extra:
            run.red(
                "jira_required_fields",
                f"issue type {issue_type} in {key} also requires {', '.join(extra)}; pick an issue type that needs "
                "only a summary and a description",
                subject=step,
            )
        elif needs_description and not provides_description:
            run.red(
                "jira_description_required",
                f"issue type {issue_type} in {key} requires a description; give the step a non-blank description",
                subject=step,
            )
        else:
            run.ok(
                "jira_issue_type_simple",
                f"{issue_type} in {key} needs only a summary and a description",
                kind="probe",
                subject=step,
            )


def _nested_checks(
    run: _Run,
    report: ReadinessReport,
    definition: dict[str, Any],
    owner: str,
    probe: bool,
    prober: Prober | None,
    depth: int,
    visited: frozenset[str],
) -> None:
    from src.repositories import workflow_activations_repo, workflows_repo

    pins: list[dict[str, Any]] = []
    for step, child_id, digest in view.nested_steps(definition):
        path = f"do.{step}.workflow"
        child = workflows_repo().get(child_id)
        if child is None:
            run.red("nested_missing", f"workflow {child_id} does not exist", path=path)
            continue
        if child["owner_user_id"] != owner:
            run.red("nested_other_owner", f"workflow {child_id} belongs to someone else", path=path)
            continue
        if child_id in visited or depth >= MAX_NESTED_READINESS_DEPTH:
            run.red("nested_cycle", f"workflow {child_id} is nested too deep or in a cycle", path=path)
            continue
        activation = workflow_activations_repo().get_active(child_id)
        if activation is None or activation["definition_digest"] != digest:
            run.red(
                "nested_not_active",
                f"workflow {child_id} is not activated at the pinned digest",
                path=path,
            )
            continue
        child_report = readiness(
            child_id,
            activation["version_number"],
            acknowledged=(),
            probe=False,
            now=run.now,
            prober=prober,
            _depth=depth + 1,
            _visited=visited,
        )
        red = [c for c in child_report.checks if c.status not in PASSING and c.code != "disclosure_unacknowledged"]
        if red:
            for c in red[:5]:
                run.red("nested_not_ready", f"{child_id}: {c.message}", path=path, subject=c.code)
            continue
        run.ok("nested_ready", f"workflow {child_id} is activated and ready", path=path)
        pins.append(
            {
                "workflow": child_id,
                "digest": digest,
                "activation_id": activation["id"],
                "version_number": activation["version_number"],
            }
        )
    report.pins["nested"] = pins


def _disclosure_checks(
    run: _Run,
    report: ReadinessReport,
    disclosure: dict[str, Any],
    acknowledged: set[str],
    definition: dict[str, Any],
) -> None:
    raw = [
        (key, pair, _resolved_pair(definition, pair))
        for key in ("acknowledgements_required", "blocked")
        for pair in disclosure[key]
    ]
    labels = source_labels([resolved["source"] for _key, _pair, resolved in raw])

    def shaped(pair: dict[str, Any], resolved: dict[str, Any]) -> dict[str, Any]:
        source = dict(resolved["source"])
        source["label"] = labels.get((source["kind"], source["value"]), source["value"])
        labelled = {**resolved, "source": source}
        return {**pair, **labelled, "pair_id": pair_id(resolved), "text": _describe_pair(labelled)}

    required = [shaped(pair, resolved) for key, pair, resolved in raw if key == "acknowledgements_required"]
    blocked = [shaped(pair, resolved) for key, pair, resolved in raw if key == "blocked"]
    acknowledgements = _by_destination(required)
    report.disclosure = {
        "acknowledgements_required": required,
        "blocked": blocked,
        "acknowledgements": acknowledgements,
    }
    for pair in blocked:
        run.red("disclosure_blocked", disclosure_message("disclosure_blocked", pair["text"]), subject=pair["pair_id"])
    for item in acknowledgements:
        if item["acknowledgement_id"] in acknowledged or set(item["pair_ids"]) <= acknowledged:
            run.ok(
                "disclosure_acknowledged",
                disclosure_message("disclosure_acknowledged", item["text"]),
                subject=item["acknowledgement_id"],
            )
        else:
            run.red(
                "disclosure_unacknowledged",
                disclosure_message("disclosure_unacknowledged", item["text"]),
                subject=item["acknowledgement_id"],
                fix=fixes.Fix(text="Confirm this in the activation dialog", actor="owner"),
            )
    if not required and not blocked:
        run.ok("disclosure_clear", "no source reaches a wider audience")


def _by_destination(required: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for pair in required:
        key = json.dumps(pair["destination"], sort_keys=True, default=str)
        group = groups.setdefault(key, {"destination": pair["destination"], "sources": [], "pair_ids": []})
        group["sources"].append(pair["source"])
        group["pair_ids"].append(pair["pair_id"])
    out: list[dict[str, Any]] = []
    for group in groups.values():
        ack = acknowledgement_id(group["destination"], group["sources"])
        for pair in required:
            if pair["pair_id"] in group["pair_ids"]:
                pair["acknowledgement_id"] = ack
        out.append(
            {
                "acknowledgement_id": ack,
                "destination": group["destination"],
                "sources": group["sources"],
                "pair_ids": group["pair_ids"],
                "text": describe_acknowledgement(group),
            }
        )
    return out


def _fresh_ok(row: dict[str, Any] | None, now: datetime) -> bool | None:
    if not row or not row.get("last_checked_at"):
        return None
    checked = row["last_checked_at"]
    if checked.tzinfo is None:
        checked = checked.replace(tzinfo=UTC)
    if now - checked > timedelta(seconds=FRESH_SECONDS):
        return None
    return row.get("last_outcome") == "reachable"


def _probe_checks(
    run: _Run,
    report: ReadinessReport,
    sources: dict[tuple[str, str], dict[str, Any]],
    prober: Prober | None,
) -> None:
    from src.mcp_source_health import status_for

    todo = sorted(sources.items(), key=lambda item: (item[0][1].lower(), item[0][0]))
    if len(todo) > PROBE_MAX_CONNECTIONS:
        run.red("probe_limit", f"more than {PROBE_MAX_CONNECTIONS} connections are used; split the workflow")
        todo = todo[:PROBE_MAX_CONNECTIONS]
    status = status_for([source["id"] for _key, source in todo])
    rows = status["rows"] if status["available"] else {}
    live: list[tuple[tuple[str, str], dict[str, Any]]] = []
    for key, source in todo:
        per_user = str(source.get("scope") or "shared") == "per_user"
        if not per_user and _fresh_ok(rows.get(source["id"]), run.now) is True:
            run.ok("connection_reachable", f"{key[1]} answered recently", kind="probe", subject=key[1])
        else:
            live.append((key, source))
    if not live:
        return
    results = _run_async(_run_probes(live, prober or default_prober))
    report.probed_connections = len(live)
    for (_person, connection), result in results:
        if result.status == "ok":
            run.ok("connection_reachable", f"{connection} answered", kind="probe", subject=connection)
        elif result.status == "unknown":
            run.unknown(
                "connection_unknown",
                f"{connection} {result.message}",
                subject=connection,
                fix=fixes.Fix(text="The live check was inconclusive; use Check connections to retry", actor="owner"),
            )
        else:
            run.red("connection_unreachable", f"{connection} {result.message}", kind="probe", subject=connection)


def _run_async(coro: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)  # type: ignore[arg-type]
    box: dict[str, Any] = {}

    def target() -> None:
        box["value"] = asyncio.run(coro)  # type: ignore[arg-type]

    thread = threading.Thread(target=target, name="workflow-readiness-probes")
    thread.start()
    thread.join()
    return box["value"]


async def _run_probes(
    live: list[tuple[tuple[str, str], dict[str, Any]]], prober: Prober
) -> list[tuple[tuple[str, str], ProbeResult]]:
    gate = asyncio.Semaphore(PROBE_CONCURRENCY)

    async def one(key: tuple[str, str], source: dict[str, Any]) -> tuple[tuple[str, str], ProbeResult]:
        async with gate:
            try:
                return key, await asyncio.wait_for(prober(source, key[0]), PROBE_TIMEOUT_S + 2)
            except TimeoutError:
                return key, ProbeResult("unknown", f"did not answer within {int(PROBE_TIMEOUT_S)} seconds")
            except Exception as exc:  # noqa: BLE001
                return key, ProbeResult("red", f"could not be checked ({probe_failure_reason(exc)})")

    tasks = [asyncio.ensure_future(one(key, source)) for key, source in live]
    done, pending = await asyncio.wait(tasks, timeout=PROBE_BUDGET_S)
    for task in pending:
        task.cancel()
    out: list[tuple[tuple[str, str], ProbeResult]] = []
    for (key, _source), task in zip(live, tasks, strict=True):
        if task in done and not task.cancelled():
            out.append(task.result())
        else:
            out.append((key, ProbeResult("unknown", "was not checked in time")))
    return out
