from __future__ import annotations

import copy
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

from jsonschema import Draft202012Validator

from app.agent_execution_policy import ExecutionPolicy, ProfileValidationError
from src.agents_managed import MANAGED_SLUG_PREFIX
from src.workflows import contracts as contract_registry
from src.workflows import data_sources, web_sources
from src.workflows import form as form_rules
from src.workflows import rework as rework_rules
from src.workflows.approval_policy import parse_stage
from src.workflows.canonical import canonical_json, definition_digest
from src.workflows.dsl import (
    ANSWER_MODES,
    ANSWER_NONE,
    BINDING_KINDS,
    CONTROL_KEYS,
    DSL_VERSION,
    ESCALATE_ADD,
    ESCALATE_TO_MANAGER,
    MAX_ESCALATE_HOURS,
    MIN_ESCALATE_HOURS,
    JIRA_PROJECT_PATTERN,
    MAX_CONTROL_DEPTH,
    MAX_DEFINITION_BYTES,
    MAX_DOCUMENT_DEPTH,
    MAX_LOOP_ITERATIONS,
    MAX_LOOP_NESTING,
    MAX_NESTING_DEPTH,
    MAX_REWORK_REPEATS,
    MAX_SCHEDULE_MINUTES,
    MAX_TIME_LIMIT_MINUTES,
    MAX_TIMEZONE_LENGTH,
    MIN_AFTER_MINUTES,
    MAX_STEPS,
    MIN_SCHEDULE_MINUTES,
    NAME_PATTERN,
    RUN_STARTER,
    RUN_VARIABLES,
    STEP_KIND_KEYS,
    STEP_TITLE_MAX,
    TRIGGER_KINDS,
    workflow_json_schema,
)
from src.identifier_validation import is_safe_quoted_identifier
from src.workflows.errors import output_fields_message
from src.workflows.expressions import (
    REFERENCE_PATTERN,
    TOO_DEEP,
    ExpressionError,
    Reference,
    nests_too_deeply,
    parse_expression,
    parse_reference,
    references_in,
)
from src.workflows.profiles import check_step_profile, widening
from src.workflows.schedule import After, Cron, Interval
from src.workflows.schedule import parse as parse_schedule
from src.workflows.shorthand import ShorthandError, compile_shorthand

_NAME = re.compile(NAME_PATTERN)
_SLACK_CHANNEL = re.compile(r"^#?[A-Za-z0-9_.\-]{1,80}$")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_AGENT_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,62}$")
_PHONE = re.compile(r"^\+[1-9]\d{7,14}$")
_PERSON_STAGE = re.compile(r"^person\(\$bindings\.[a-z][a-z0-9_]*\)$")
PHONE_CONTRACT = "phone.call"
PHONE_MAX_QUESTIONS = 5
PHONE_MAX_QUESTION_CHARS = 300
PHONE_MAX_BRIEF_CHARS = 2000
_SEND_REF = re.compile(r"^\$([a-z][a-z0-9_]*)\.output$")
_BINDING_REF = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)$")
_TOOL_NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_AGENT_TOOL = re.compile(r"^\$bindings\.([a-z][a-z0-9_]*)\.([A-Za-z0-9_.:-]{1,80})$")
_LOOP_ITEM_REF = re.compile(r"^\$([a-z][a-z0-9_]*)\.(email|phone)$")
_RECIPIENTS_REF = re.compile(r"^\$([a-z][a-z0-9_]*)\.output\.recipients$")
_COLUMN_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
_DATA_RECIPIENT_FIELDS = {
    ("email.send", "to[]"): "email",
    ("email.send", "cc[]"): "email",
    ("phone.call", "to"): "phone",
}
DATA_DESTINATION_PREFIX = "data:"
RECIPIENTS_MAX = 500

_ALLOWED_KEYS: dict[str, frozenset[str]] = {
    "agent": frozenset(
        {"agent", "task", "tools", "data", "input", "output_schema", "checks", "sandbox", "budget", "profile", "retry"}
    ),
    "call": frozenset({"call", "action", "input", "output_schema", "approval", "dedupe_by", "as", "retry"}),
    "human": frozenset({"human", "fallback", "task", "answer", "escalate", "output_schema", "checks"}),
    "workflow": frozenset({"workflow", "digest", "input", "output_schema", "checks"}),
    "by": frozenset({"by", "scope", "source"}),
    "switch": frozenset({"switch"}),
    "fork": frozenset({"fork"}),
    "for": frozenset({"for"}),
    "rework": frozenset({"rework"}),
    "do": frozenset({"do"}),
}

SUPPORTED_DISCLOSURE_PAIRS = frozenset(
    {
        ("linear_project", "slack_channel"),
        ("linear_project", "email"),
        ("linear_project", "artifact"),
        ("email_reply", "email"),
    }
)
MAX_TO = 5
MAX_CC = 5
JIRA_DISCLOSURE_PAIRS = frozenset({("linear_project", "jira_project")})
PHONE_DISCLOSURE_PAIRS = frozenset({("linear_project", "phone")})


REPLY_DISCLOSURE_PAIRS = frozenset({("email_reply", "slack_channel"), ("email_reply", "artifact")})


def role_binding_problem(value: Any) -> str | None:
    from src.people import roles
    from src.people import switch as people_switch

    if not people_switch.people_enabled():
        return "role bindings need the People section, which is switched off on this instance"
    return roles.syntax_problem(value)


def phone_calls_enabled() -> bool:
    from app.switches import switch_value
    from src.workflows import contracts as contract_registry

    return bool(switch_value(contract_registry.PHONE_SWITCH))


def supported_disclosure_pairs() -> frozenset[tuple[str, str]]:
    pairs = SUPPORTED_DISCLOSURE_PAIRS | JIRA_DISCLOSURE_PAIRS | REPLY_DISCLOSURE_PAIRS
    pairs = pairs | {("email_reply", "jira_project")}
    if phone_calls_enabled():
        pairs = pairs | PHONE_DISCLOSURE_PAIRS | {("email_reply", "phone")}
    pairs = pairs | data_sources.data_disclosure_pairs() | web_sources.web_disclosure_pairs()
    pairs = pairs | preset_disclosure_pairs()
    return pairs | tool_disclosure_pairs(pairs)


def preset_disclosure_pairs() -> frozenset[tuple[str, str]]:
    phone = phone_calls_enabled()
    return frozenset(
        (preset.source, destination)
        for preset in contract_registry.PRESETS.values()
        if preset.source is not None
        for destination in preset.flows_to
        if phone or destination != "phone"
    )


def tool_disclosure_pairs(pairs: frozenset[tuple[str, str]]) -> frozenset[tuple[str, str]]:
    sources = {source for source, _ in pairs} | {"connection"}
    destinations = {destination for _, destination in pairs} | {"connection"}
    return frozenset({(source, "connection") for source in sources} | {("connection", d) for d in destinations})


@dataclass(frozen=True)
class Issue:
    code: str
    path: str
    message: str

    def public(self) -> dict[str, str]:
        return {"code": self.code, "path": self.path, "message": self.message}


@dataclass(frozen=True)
class ResolvedWorkflow:
    artifact_id: str
    owner_user_id: str | None
    definition: dict[str, Any]
    digest: str


@dataclass
class ValidationContext:
    policy: ExecutionPolicy | None = None
    resolve_workflow: Callable[[str, str], ResolvedWorkflow | None] | None = None
    resolve_agent_profile: Callable[..., dict[str, Any] | None] | None = None
    resolve_job_params: Callable[[str, str], tuple[bool, dict[str, Any] | None]] | None = None
    owner_user_id: str | None = None
    artifact_id: str | None = None
    instance_only: bool = False


@dataclass
class ValidationResult:
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    normalized: dict[str, Any] | None = None
    digest: str | None = None
    contracts: dict[str, str] = field(default_factory=dict)
    nested: list[dict[str, Any]] = field(default_factory=list)
    disclosure: dict[str, Any] = field(default_factory=lambda: {"acknowledgements_required": [], "blocked": []})

    @property
    def valid(self) -> bool:
        return not self.errors

    def public(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": [i.public() for i in self.errors],
            "warnings": [i.public() for i in self.warnings],
            "digest": self.digest if self.valid else None,
            "contracts": self.contracts if self.valid else {},
            "nested": self.nested if self.valid else [],
            "disclosure": self.disclosure if self.valid else {"acknowledgements_required": [], "blocked": []},
            "normalized": self.normalized if self.valid else None,
        }


def iter_steps(steps: list[dict[str, Any]]):
    for item in steps:
        for name, body in item.items():
            yield name, body
            yield from _children(body)


def _children(body: dict[str, Any]):
    if isinstance(body.get("do"), list):
        yield from iter_steps(body["do"])
    for case in body.get("switch") or []:
        if isinstance(case.get("do"), list):
            yield from iter_steps(case["do"])
        if isinstance(case.get("default"), list):
            yield from iter_steps(case["default"])
    for branch_name, branch in (body.get("fork") or {}).items():
        yield branch_name, branch
        yield from _children(branch)
    loop = body.get("for")
    if isinstance(loop, dict) and isinstance(loop.get("do"), list):
        yield from iter_steps(loop["do"])
    block = body.get("rework")
    if isinstance(block, dict) and isinstance(block.get("do"), list):
        yield from iter_steps(block["do"])


CONNECTION_SOURCE = "connection"
PHONE_SOURCE = "phone_call"
TRIGGER_SOURCES = {"webhook": "webhook", "event": "jira_event"}
OUTSIDE_AGNES_READS = frozenset({web_sources.FETCH, "email.find_replies"})
OUTSIDE_SOURCES = {
    web_sources.SOURCE_KIND: "web pages",
    CONNECTION_SOURCE: "answers of a connection's tools",
    "linear_project": "Linear issues and comments",
    "slack_channel": "Slack messages",
    "email_reply": "email replies",
    PHONE_SOURCE: "what people said on a phone call",
    "webhook": "the webhook payload that started the run",
    "jira_event": "the Jira event that started the run",
}


def outside_source(name: str) -> str | None:
    contract = contract_registry.get_contract(name)
    if contract is None:
        return None
    if contract.name == PHONE_CONTRACT:
        return PHONE_SOURCE
    if contract.effect != "read" or (contract.provider == "agnes" and contract.name not in OUTSIDE_AGNES_READS):
        return None
    return contract.source_label


def outside_kinds() -> frozenset[str]:
    found = {kind for name in contract_registry.REGISTRY if (kind := outside_source(name)) is not None}
    return frozenset({*found, web_sources.SOURCE_KIND, CONNECTION_SOURCE, *TRIGGER_SOURCES.values()})


def calls_phone(definition: dict[str, Any]) -> bool:
    return any(
        isinstance(body, dict) and (body.get("call") or body.get("action")) == PHONE_CONTRACT
        for _name, body in iter_steps(list(definition.get("do") or []))
    )


def has_person_stage(approval: Any) -> bool:
    items = approval if isinstance(approval, list) else [approval]
    for item in items:
        stage = parse_stage(item)
        if stage is not None and stage.mode == "person":
            return True
    return False


def unguarded_writes(definition: dict[str, Any]) -> list[str]:
    found: list[str] = []
    for name, body in iter_steps(list(definition.get("do") or [])):
        if not isinstance(body, dict):
            continue
        tool = body.get("call") or body.get("action")
        contract = contract_registry.get_contract(tool) if isinstance(tool, str) else None
        if contract is not None and contract.effect == "write" and not has_person_stage(body.get("approval")):
            found.append(f"{name} ({tool})")
    return found


def nested_references(definition: dict[str, Any]) -> list[tuple[str, str]]:
    found = []
    for _name, body in iter_steps(definition.get("do") or []):
        if isinstance(body, dict) and "workflow" in body:
            found.append((body["workflow"], body.get("digest", "")))
    return found


class _Walk:
    def __init__(self, definition: dict[str, Any], ctx: ValidationContext):
        self.definition = definition
        self.ctx = ctx
        self.errors: list[Issue] = []
        self.warnings: list[Issue] = []
        self.bindings: dict[str, str] = {}
        self.binding_values: dict[str, str] = {}
        self.binding_owners: dict[str, str] = {}
        self.names: set[str] = set()
        self.step_count = 0
        self.used_bindings: set[str] = set()
        self.used_contracts: set[str] = set()
        self.read_contracts: set[str] = set()
        self.web_steps: list[tuple[str, list[str]]] = []
        self.data_steps: list[tuple[str, list[str], list[str]]] = []
        self.write_calls: list[tuple[str, dict[str, Any]]] = []
        self.nested: list[dict[str, Any]] = []
        self.untyped_agents: set[str] = set()
        self.loop_vars: set[str] = set()
        self.read_sources: list[tuple[str, dict[str, Any]]] = []
        self.step_calls: dict[str, tuple[str, dict[str, Any]]] = {}
        self.step_schemas: dict[str, dict[str, Any]] = {}
        self.loop_schemas: dict[str, dict[str, Any]] = {}
        self.loop_ins: dict[str, Any] = {}
        self.recipient_steps: dict[str, Any] = {}
        self.recipient_limits: dict[str, int] = {}
        self.data_refs: dict[str, str] = {}
        self.conditional_count = 0
        self.conditional_stack: list[int] = []
        self.maybe_absent: dict[str, int] = {}
        self.run_input_schema: dict[str, Any] | None = None
        self.nested_sources: list[dict[str, Any]] = []
        self.rework_stack: list[dict[str, bool]] = []
        self.form_by: list[str] = []
        self.person_approvers: set[str] = set()
        self.write_approvals: list[tuple[str, str, Any]] = []
        self.nested_unguarded: list[str] = []
        self.nested_outside: set[str] = set()
        self.trigger_source: str | None = None
        self.reads_run_input = False

    def error(self, code: str, path: str, message: str) -> None:
        self.errors.append(Issue(code, path, message))

    def warn(self, code: str, path: str, message: str) -> None:
        self.warnings.append(Issue(code, path, message))

    def reference_ok(self, ref: Reference, scope: set[str], path: str, fields: bool = True) -> bool:
        if ref.root == "bindings":
            if not ref.path or ref.path[0] not in self.bindings:
                name = ref.path[0] if ref.path else ""
                self.error("unknown_binding", path, f"{ref.text} names a binding that is not declared ({name!r})")
                return False
            self.used_bindings.add(ref.path[0])
            return True
        if ref.root == "run":
            if not ref.path or ref.path[0] not in RUN_VARIABLES:
                self.error(
                    "unknown_reference",
                    path,
                    f"{ref.text}: $run has only {', '.join(RUN_VARIABLES)}",
                )
                return False
            if ref.path[0] == "input":
                self.reads_run_input = True
            return True
        if ref.root in scope:
            return self.output_field_ok(ref, path) if fields else True
        self.error(
            "unknown_reference",
            path,
            f"{ref.text} refers to {ref.root!r}, which is not a binding, a run variable or a step that runs before this one",
        )
        return False

    def output_field_ok(self, ref: Reference, path: str) -> bool:
        if ref.root in self.loop_schemas:
            node, segments = self.loop_schemas[ref.root], ref.path
        else:
            node = self.step_schemas.get(ref.root)
            if node is None or not ref.path or ref.path[0] != "output":
                return True
            segments = ref.path[1:]
        for segment in segments:
            if not isinstance(node, dict):
                return True
            properties = node.get("properties")
            if node.get("type") == "object" and isinstance(properties, dict):
                if segment in properties:
                    node = properties[segment]
                    continue
                if node.get("additionalProperties") is False:
                    fields = ", ".join(sorted(properties))
                    self.error(
                        "unknown_output_field",
                        path,
                        f"{ref.text}: there is no field {segment!r} here; the fields are {fields}",
                    )
                    return False
                return True
            if node.get("type") == "array" and segment.isdigit() and isinstance(node.get("items"), dict):
                node = node["items"]
                continue
            return True
        return True

    def check_references(self, value: Any, scope: set[str], path: str, fields: bool = True) -> None:
        for ref in references_in(value):
            self.reference_ok(ref, scope, path, fields)

    def check_expression(self, value: Any, scope: set[str], path: str) -> None:
        try:
            refs = parse_expression(value)
        except ExpressionError as exc:
            self.error("invalid_expression", path, str(exc))
            return
        for ref in refs:
            self.reference_ok(ref, scope, path)

    def top_level(self) -> dict[str, Any]:
        d = self.definition
        out: dict[str, Any] = {"dsl": DSL_VERSION, "workflow": d["workflow"], "goal": d["goal"]}
        if "description" in d:
            out["description"] = d["description"]
        for key in ("version", "owner"):
            if key in d:
                self.warn(
                    "ignored_key",
                    key,
                    f"{key!r} is not part of the stored definition: the version number and the owner are set by Agnes",
                )
        out["bindings"] = self.declare_bindings(d.get("bindings") or {})
        out["trigger"] = self.trigger(d.get("trigger"))
        if "consents" in d:
            out["consents"] = self.consents(d["consents"])
        if "budget" in d:
            out["budget"] = copy.deepcopy(d["budget"])
        if "watch" in d:
            out["watch"] = copy.deepcopy(d["watch"])
        return out

    def require_time_limit(self, what: str, why: str) -> None:
        minutes = (self.definition.get("budget") or {}).get("minutes")
        if any(issue.code == "time_limit_required" for issue in self.errors):
            return
        if not minutes:
            self.error("time_limit_required", "budget.minutes", f"{what} needs a time limit in budget.minutes, {why}")
        elif minutes > MAX_TIME_LIMIT_MINUTES:
            self.error(
                "time_limit_required",
                "budget.minutes",
                f"{what} has a time limit of at most {MAX_TIME_LIMIT_MINUTES} minutes "
                f"({MAX_TIME_LIMIT_MINUTES // (24 * 60)} days) in budget.minutes, {why}",
            )

    def trigger(self, raw: Any) -> dict[str, Any]:
        if raw is None:
            return {"manual": True}
        if "schedule" in raw:
            text = raw["schedule"].strip()
            parsed = parse_schedule(text)
            if isinstance(parsed, After):
                if parsed.minutes < MIN_AFTER_MINUTES:
                    self.error(
                        "invalid_schedule",
                        "trigger.schedule",
                        f"a delay after the previous run is at least {MIN_AFTER_MINUTES} minute",
                    )
                elif parsed.minutes < MIN_SCHEDULE_MINUTES and not self.ctx.instance_only:
                    self.error(
                        "invalid_schedule",
                        "trigger.schedule",
                        f"a person's workflow waits at least {MIN_SCHEDULE_MINUTES} minutes after the previous run; "
                        "only a service workflow may start sooner",
                    )
                elif parsed.minutes > MAX_SCHEDULE_MINUTES:
                    self.error(
                        "invalid_schedule",
                        "trigger.schedule",
                        f"a delay after the previous run is at most {MAX_SCHEDULE_MINUTES // (24 * 60)} days",
                    )
                self.require_time_limit(
                    "a workflow that runs after the previous run",
                    "so a run that hangs cannot hold back every later run",
                )
            elif isinstance(parsed, Interval):
                if parsed.minutes < MIN_SCHEDULE_MINUTES:
                    self.error(
                        "invalid_schedule",
                        "trigger.schedule",
                        f"a schedule runs at most every {MIN_SCHEDULE_MINUTES} minutes",
                    )
                elif parsed.minutes > MAX_SCHEDULE_MINUTES:
                    self.error(
                        "invalid_schedule",
                        "trigger.schedule",
                        f"a schedule runs at least every {MAX_SCHEDULE_MINUTES // (24 * 60)} days",
                    )
            elif isinstance(parsed, Cron):
                from src.scheduler import _parse_cron_fields

                fields = _parse_cron_fields(parsed.expression)
                if fields is None:
                    self.error("invalid_schedule", "trigger.schedule", f"{text!r} is not a valid cron expression")
                elif _min_cron_gap(fields) < MIN_SCHEDULE_MINUTES:
                    self.error(
                        "invalid_schedule",
                        "trigger.schedule",
                        f"a schedule runs at most every {MIN_SCHEDULE_MINUTES} minutes",
                    )
            else:
                self.error(
                    "invalid_schedule",
                    "trigger.schedule",
                    "a schedule is 'every <N>m', 'every <N>h', 'after <N>m', 'after <N>h' "
                    "or 'cron <minute hour day month weekday>'",
                )
            if "timezone" not in raw:
                return {"schedule": text}
            zone = raw["timezone"].strip()
            if parsed is not None and not isinstance(parsed, Cron):
                self.error(
                    "invalid_schedule",
                    "trigger.timezone",
                    "a time zone goes only with a cron schedule; every and after count from when the workflow "
                    "was activated or the previous run finished",
                )
            else:
                from src.scheduler import is_valid_timezone

                if not is_valid_timezone(zone):
                    self.error(
                        "invalid_schedule",
                        "trigger.timezone",
                        f"{zone!r} is not a time zone; name one as the tz database does, for example Europe/Prague",
                    )
            return {"schedule": text, "timezone": zone}
        if "webhook" in raw:
            self.trigger_source = TRIGGER_SOURCES["webhook"]
            return {"webhook": True}
        if "event" in raw:
            self.trigger_source = TRIGGER_SOURCES["event"]
            event = raw["event"]
            from src.workflows import jira_events

            if not jira_events.site_valid(event["site"]):
                self.error("invalid_trigger", "trigger.event.site", "the site is a literal <name>.atlassian.net host")
            if not jira_events.project_valid(event["project"]):
                self.error("invalid_trigger", "trigger.event.project", "the project is a literal Jira project key")
            return {"event": {"jira": event["jira"], "site": event["site"], "project": event["project"]}}
        if "form" in raw:
            return self.form_trigger(raw["form"])
        manual = raw["manual"]
        if isinstance(manual, dict):
            unknown = sorted(set(manual) - {"by"})
            if unknown:
                self.error("invalid_trigger", "trigger.manual", f"unknown key {unknown[0]!r}; only 'by' is allowed")
            self.check_references(manual, set(), "trigger.manual")
        return {"manual": manual if manual is not False else True}

    def form_trigger(self, raw: dict[str, Any]) -> dict[str, Any]:
        _schema, problems = form_rules.compile_fields(raw["fields"])
        self.run_input_schema = _schema if not problems else None
        for path, message in problems:
            self.error("invalid_trigger", path, message)
        out: dict[str, Any] = {"form": {"fields": copy.deepcopy(raw["fields"])}}
        if "by" in raw:
            names: list[str] = []
            for index, ref in enumerate(raw["by"]):
                path = f"trigger.form.by[{index}]"
                match = _BINDING_REF.match(ref)
                if match is None or self.bindings.get(match.group(1)) != "person":
                    self.error(
                        "invalid_trigger", path, "who may submit is a list of $bindings.<name> of person bindings"
                    )
                elif match.group(1) in names:
                    self.error("invalid_trigger", path, f"{ref} is listed twice")
                else:
                    names.append(match.group(1))
                    self.used_bindings.add(match.group(1))
            self.form_by = names
            out["form"]["by"] = [f"$bindings.{n}" for n in names]
        return out

    def declare_bindings(self, raw: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, binding in raw.items():
            path = f"bindings.{name}"
            kinds = [k for k in binding if k != "owner"]
            if len(kinds) != 1:
                self.error("invalid_binding", path, f"a binding has exactly one kind: {', '.join(BINDING_KINDS)}")
                continue
            kind = kinds[0]
            value = binding[kind]
            if "owner" in binding and kind != "agent":
                self.error("invalid_binding", path, "only an agent binding has an owner")
            if kind == "slack_channel" and not _SLACK_CHANNEL.match(value):
                self.error("invalid_binding", path, f"{value!r} is not a Slack channel name or id")
            if kind == "jira_project" and not re.match(JIRA_PROJECT_PATTERN, value):
                self.error(
                    "invalid_binding", path, "a jira_project binding is '<site id>/<PROJECT KEY>/<issue type name>'"
                )
            if kind == "email" and not _EMAIL.match(value):
                self.error("invalid_binding", path, f"{value!r} is not an email address")
            if kind == "phone" and not (isinstance(value, str) and _PHONE.match(value)):
                self.error("invalid_binding", path, f"{value!r} is not an E.164 phone number such as +420000000000")
            if kind == "agent" and not _AGENT_SLUG.match(value):
                self.error("invalid_binding", path, f"{value!r} is not an agent slug")
            if kind == "agent" and value.startswith(MANAGED_SLUG_PREFIX):
                self.error("managed_agent", path, f"{value!r} is a copy made for a workflow and cannot be named")
            if kind == "person" and value.startswith("$"):
                self.error("invalid_binding", path, "a person binding names a person, not a reference")
            if kind == "role":
                problem = role_binding_problem(value)
                if problem is not None:
                    self.error("invalid_binding", path, problem)
            if kind == web_sources.BINDING_KIND:
                problem = web_sources.binding_problem(value)
                if problem is not None:
                    self.error("invalid_binding", path, problem)
            self.bindings[name] = kind
            self.binding_values[name] = value
            out[name] = dict(binding)
        for name, binding in out.items():
            owner = binding.get("owner")
            if owner is not None:
                match = _BINDING_REF.match(owner)
                if match is None or self.bindings.get(match.group(1)) != "person":
                    self.error("invalid_binding", f"bindings.{name}.owner", "an agent's owner is a $bindings.<person>")
                else:
                    self.used_bindings.add(match.group(1))
                    self.binding_owners[name] = self.binding_values[match.group(1)]
        return out

    def consents(self, raw: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for index, consent in enumerate(raw):
            path = f"consents[{index}]"
            person = consent["person"]
            if person.startswith("$"):
                match = _BINDING_REF.match(person)
                if match is None or self.bindings.get(match.group(1)) != "person":
                    self.error("invalid_consent", f"{path}.person", "a consent names a $bindings.<person> or an email")
                else:
                    self.used_bindings.add(match.group(1))
            elif not _EMAIL.match(person):
                self.error("invalid_consent", f"{path}.person", "a consent names a $bindings.<person> or an email")
            for ref in references_in(consent.get("outputs") or {}):
                self.reference_ok(ref, set(), f"{path}.outputs")
            out.append(copy.deepcopy(consent))
        return out

    def steps(
        self,
        items: list[dict[str, Any]],
        path: str,
        scope: set[str],
        control_depth: int,
        loop_depth: int,
    ) -> list[dict[str, Any]]:
        out = []
        for index, item in enumerate(items):
            ((name, body),) = item.items()
            out.append({name: self.body(name, body, f"{path}[{index}].{name}", scope, control_depth, loop_depth)})
            scope.add(name)
        return out

    def body(
        self,
        name: str,
        body: dict[str, Any],
        path: str,
        scope: set[str],
        control_depth: int,
        loop_depth: int,
    ) -> dict[str, Any]:
        self.step_count += 1
        if self.step_count > MAX_STEPS:
            if self.step_count == MAX_STEPS + 1:
                self.error("too_many_steps", path, f"a workflow has at most {MAX_STEPS} steps")
            return {}
        if name in self.names:
            self.error("duplicate_step_name", path, f"the step name {name!r} is used twice; names are unique")
        if name in self.loop_vars:
            self.error("loop_variable_shadows", path, f"{name!r} is already a loop variable")
        if name in self.bindings or name in ("bindings", "run", "rework"):
            self.error("reserved_step_name", path, f"{name!r} is a binding or a reserved word, not a step name")
        self.names.add(name)
        if control_depth > MAX_CONTROL_DEPTH:
            self.error("nesting_too_deep", path, f"steps nest at most {MAX_CONTROL_DEPTH} levels")
            return {}
        kinds = [k for k in (*STEP_KIND_KEYS, *CONTROL_KEYS) if k in body]
        distinct = {"call" if k in ("call", "action") else k for k in kinds}
        if "call" in body and "action" in body:
            self.error("ambiguous_step", path, "use 'call' or 'action', not both")
        if not distinct:
            self.error(
                "step_kind_missing",
                path,
                f"a step is one of: {', '.join(('agent', 'call', 'human', 'workflow', 'by', *CONTROL_KEYS))}",
            )
            return {}
        if len(distinct) > 1:
            self.error(
                "ambiguous_step", path, f"a step is exactly one kind, this one has {', '.join(sorted(distinct))}"
            )
            return {}
        kind = next(iter(distinct))
        allowed = _ALLOWED_KEYS[kind] | {"title"}
        for key in body:
            if key not in allowed:
                self.error("key_not_allowed", f"{path}.{key}", f"{key!r} is not allowed on a {kind} step")
        handler = getattr(self, f"kind_{kind}")
        conditional = kind in ("switch", "for")
        if conditional:
            self.conditional_count += 1
            self.conditional_stack.append(self.conditional_count)
        try:
            out = handler(name, body, path, scope, control_depth, loop_depth)
        finally:
            if conditional:
                self.conditional_stack.pop()
        out = self.title(body, out, path)
        self.remember_output_schema(name, kind, out)
        return out

    def title(self, body: dict[str, Any], out: dict[str, Any], path: str) -> dict[str, Any]:
        if "title" not in body:
            return out
        value = body["title"]
        text = value.strip() if isinstance(value, str) else ""
        if not text or len(text) > STEP_TITLE_MAX:
            self.error(
                "step_title_invalid",
                f"{path}.title",
                f"a step title is 1 to {STEP_TITLE_MAX} characters of text",
            )
            return out
        return {"title": text, **out}

    def remember_output_schema(self, name: str, kind: str, out: dict[str, Any]) -> None:
        schema: dict[str, Any] | None = None
        if kind == "human" and out.get("answer") == ANSWER_NONE:
            schema = {"type": "object", "properties": {}, "additionalProperties": False}
        elif isinstance(out.get("output_schema"), dict):
            try:
                schema = compile_shorthand(out["output_schema"])
            except ShorthandError:
                schema = None
        elif kind == "call":
            contract = contract_registry.available_contract(out.get("call"))
            if contract is not None:
                schema = contract.output_schema
        elif kind == "workflow" or kind == "fork":
            schema = {"type": "object"}
        elif kind == "for":
            schema = {
                "type": "object",
                "properties": {"iterations": {"type": "integer"}},
                "required": ["iterations"],
            }
        if schema:
            self.step_schemas[name] = schema
            if self.conditional_stack:
                self.maybe_absent[name] = self.conditional_stack[-1]

    def referenced_type(self, value: Any) -> tuple[str, set[str], bool] | None:
        if not isinstance(value, str):
            return None
        try:
            ref = parse_reference(value)
        except ExpressionError:
            return None
        resolved = self.reference_schema(ref)
        if resolved is None:
            return None
        node, missing = resolved
        kind = node.get("type")
        if isinstance(kind, str):
            types = {kind}
        elif isinstance(kind, list) and kind and all(isinstance(k, str) for k in kind):
            types = set(kind)
        else:
            return None
        return ref.text, types, missing or "null" in types

    def reference_schema(self, ref: Reference) -> tuple[dict[str, Any], bool] | None:
        if ref.root in self.loop_schemas:
            node, path = self.loop_schemas[ref.root], ref.path
        elif ref.root == "run":
            if self.run_input_schema is None or not ref.path or ref.path[0] != "input":
                return None
            node, path = self.run_input_schema, ref.path[1:]
        else:
            node = self.step_schemas.get(ref.root)
            if node is None or not ref.path or ref.path[0] != "output":
                return None
            path = ref.path[1:]
        missing = ref.root in self.maybe_absent and self.maybe_absent[ref.root] not in self.conditional_stack
        for segment in path:
            kind = node.get("type")
            if kind == "object" and isinstance(node.get("properties"), dict) and segment in node["properties"]:
                if segment not in (node.get("required") or []):
                    missing = True
                node = node["properties"][segment]
            elif kind == "array" and segment.isdigit() and isinstance(node.get("items"), dict):
                missing = True
                node = node["items"]
            else:
                return None
            if not isinstance(node, dict):
                return None
        return node, missing

    def common(self, name: str, body: dict[str, Any], out: dict[str, Any], path: str, scope: set[str]) -> None:
        if "output_schema" in body:
            try:
                compile_shorthand(body["output_schema"])
                out["output_schema"] = copy.deepcopy(body["output_schema"])
            except ShorthandError as exc:
                self.error("invalid_output_schema", f"{path}.output_schema", str(exc))
        if "checks" in body:
            own = out.get("output_schema")
            if own is not None:
                self.step_schemas[name] = compile_shorthand(own)
            for index, check in enumerate(body["checks"]):
                where = f"{path}.checks[{index}]"
                try:
                    refs = parse_expression(check["validate"], max_chars=None)
                except ExpressionError:
                    self.check_references(check["validate"], scope | {name}, where, fields=False)
                else:
                    for ref in refs:
                        self.reference_ok(ref, scope | {name}, where)
                if nests_too_deeply(check["validate"]):
                    self.error("invalid_expression", where, TOO_DEEP)
            if own is not None:
                self.step_schemas.pop(name, None)
            out["checks"] = copy.deepcopy(body["checks"])

    def agent_ref(self, value: str, path: str) -> str | None:
        if value.startswith("$"):
            match = _BINDING_REF.match(value)
            if match is None or self.bindings.get(match.group(1)) != "agent":
                self.error("invalid_agent", path, f"{value!r} must be a $bindings.<agent> or an agent slug")
                return None
            self.used_bindings.add(match.group(1))
            return self.binding_values[match.group(1)]
        if not _AGENT_SLUG.match(value):
            self.error("invalid_agent", path, f"{value!r} is not an agent slug")
            return None
        if value.startswith(MANAGED_SLUG_PREFIX):
            self.error("managed_agent", path, f"{value!r} is a copy made for a workflow and cannot be named")
            return None
        return value

    def agent_owner_email(self, value: str) -> str | None:
        match = _BINDING_REF.match(value) if isinstance(value, str) else None
        return self.binding_owners.get(match.group(1)) if match else None

    def kind_agent(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        out: dict[str, Any] = {"agent": body["agent"]}
        slug = self.agent_ref(body["agent"], f"{path}.agent")
        owner_email = self.agent_owner_email(body["agent"])
        self.used_contracts.add("agent.start")
        if "output_schema" not in body:
            self.untyped_agents.add(name)
            self.error("agent_output_missing", path, output_fields_message(name))
        for key in ("task", "input"):
            if key in body:
                self.check_references(body[key], scope, f"{path}.{key}")
                out[key] = copy.deepcopy(body[key])
        tools = []
        for tool in body.get("tools") or []:
            connected = _AGENT_TOOL.match(tool) if isinstance(tool, str) else None
            contract = contract_registry.available_contract(tool)
            if connected is not None:
                binding = connected.group(1)
                if self.bindings.get(binding) != "connection":
                    self.error(
                        "tool_connection",
                        f"{path}.tools",
                        f"{tool!r} names a tool of a connection: {binding!r} must be a connection binding",
                    )
                else:
                    self.used_bindings.add(binding)
                    self.read_sources.append((contract_registry.TOOL_READ, {"connection": f"$bindings.{binding}"}))
            elif contract is None:
                self.error(
                    "unknown_tool",
                    f"{path}.tools",
                    f"{tool!r} has no action contract; a tool of a connection is written $bindings.<connection>.<tool>",
                )
            elif contract.effect != "read":
                self.error(
                    "tool_not_read_only",
                    f"{path}.tools",
                    f"{tool!r} writes outside; an agent step may only read, writes go through a call step",
                )
            elif not contract.mcp_tool:
                self.error(
                    "tool_not_agent_readable",
                    f"{path}.tools",
                    f"{tool!r} is not a tool an agent can call; run it in a call step and pass the result as input",
                )
            else:
                self.used_contracts.add(tool)
                self.read_contracts.add(tool)
                self.read_sources.append((tool, body.get("input") or {}))
            tools.append(tool)
        if tools:
            out["tools"] = tools
        if "data" in body:
            data = self.agent_data(body["data"], path)
            if data:
                out["data"] = data
        for key in ("sandbox", "budget"):
            if key in body:
                out[key] = copy.deepcopy(body[key])
        if "retry" in body:
            out["retry"] = {"max_attempts": 1, "backoff_seconds": 0, **body["retry"]}
        if "profile" in body:
            self.profile(body["profile"], slug, path, out, owner_email)
        self.common(name, body, out, path, scope)
        return out

    def agent_data(self, raw: Any, path: str) -> dict[str, Any]:
        where = f"{path}.data"
        if not isinstance(raw, dict):
            self.error("invalid_agent_data", where, "data lists the tables and collections the agent may read")
            return {}
        if self.ctx.instance_only:
            self.error(
                "agent_data_service",
                where,
                "a service workflow runs as Agnes, so its agent steps cannot read Agnes data yet; "
                "read it in a call step with agnes.query and pass the result as input",
            )
        tables: list[str] = []
        for value in raw.get("tables") or []:
            if not isinstance(value, str) or not is_safe_quoted_identifier(value):
                self.error("invalid_data_table", f"{where}.tables", f"{value!r} is not the id of a registered table")
            elif value not in tables:
                tables.append(value)
        collections: list[str] = []
        names: list[str] = []
        for value in raw.get("collections") or []:
            match = _BINDING_REF.match(value) if isinstance(value, str) else None
            if match is None or self.bindings.get(match.group(1)) != "collection":
                self.error(
                    "data_collection_binding",
                    f"{where}.collections",
                    f"{value!r} must be a $bindings.<collection> of kind collection",
                )
                continue
            self.used_bindings.add(match.group(1))
            if value not in collections:
                collections.append(value)
                names.append(match.group(1))
        if not tables and not collections:
            self.error("agent_data_empty", where, "name at least one table or collection the agent may read")
            return {}
        self.data_steps.append((path, tables, names))
        out: dict[str, Any] = {}
        if tables:
            out["tables"] = tables
        if collections:
            out["collections"] = collections
        return out

    def profile(
        self, raw: Any, slug: str | None, path: str, out: dict[str, Any], owner_email: str | None = None
    ) -> None:
        policy = self.ctx.policy or ExecutionPolicy()
        try:
            checked = check_step_profile(raw, policy)
        except ProfileValidationError as exc:
            self.error(exc.code, f"{path}.profile", exc.message)
            return
        kept = {k: v for k, v in checked.items() if v is not None and k != "egress_allow"}
        if "egress_allow" in raw:
            kept["egress_allow"] = checked["egress_allow"]
            if checked["egress_allow"]:
                self.web_steps.append((path, list(checked["egress_allow"])))
        out["profile"] = kept
        if slug is not None and self.ctx.resolve_agent_profile is not None:
            resolve = self.ctx.resolve_agent_profile
            held = resolve(slug, owner_email) if owner_email else resolve(slug)
            for problem in widening(held, checked):
                self.error("profile_widens_agent", f"{path}.profile", f"a step profile only narrows: {problem}")

    def kind_call(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        tool = body.get("call") or body.get("action")
        out: dict[str, Any] = {"call": tool}
        contract = contract_registry.available_contract(tool)
        if contract is None:
            self.error(
                "unknown_action",
                f"{path}.call",
                f"{tool!r} has no action contract; the available ones are listed by 'agnes workflow dsl' (MCP workflow_dsl)",
            )
            self.common(name, body, out, path, scope)
            return out
        if contract.via == "agent_step":
            self.error("use_agent_step", f"{path}.call", f"{tool!r} is an agent step: write an 'agent' step instead")
            return out
        self.used_contracts.add(tool)
        self.data_refs = {}
        input_value = body.get("input") or {}
        out["input"] = copy.deepcopy(input_value)
        self.check_references(input_value, scope, f"{path}.input")
        self.check_input_shape(contract, input_value, path)
        if contract.derived_sources:
            self.check_send_reference(input_value, path)
        else:
            self.check_destinations(contract, input_value, path)
        self.step_calls[name] = (tool, out["input"])
        if contract.name in contract_registry.GENERIC_TOOLS:
            self.check_generic_tool(input_value, path)
        self.check_data_read(contract, input_value, path)
        self.check_web_read(contract, input_value, path)
        if contract.effect == "write":
            for ref in references_in(input_value):
                if ref.root in self.untyped_agents:
                    self.error(
                        "agent_output_untyped",
                        f"{path}.input",
                        f"{ref.text} sends an agent's answer outside; give step {ref.root!r} an output_schema",
                    )
        if "as" in body:
            self.error(
                "as_not_supported",
                f"{path}.as",
                f"{tool!r} runs with the owner's connection; 'as' is not supported for it",
            )
        if "dedupe_by" in body:
            self.check_expression(body["dedupe_by"], scope, f"{path}.dedupe_by")
            out["dedupe_by"] = body["dedupe_by"]
        out["approval"] = self.approval(contract, body.get("approval"), path)
        if contract.effect == "write":
            self.write_approvals.append((f"{path}.approval", tool, out["approval"]))
        if self.rework_stack and contract.effect == "write":
            if out["approval"] != "none":
                self.rework_stack[-1]["approval"] = True
            elif not rework_rules.is_repeatable(tool):
                self.error(
                    "rework_write_needs_approval",
                    f"{path}.approval",
                    f"{tool!r} writes outside and cannot be repeated: inside a rework block it needs an approval",
                )
        if (
            contract.name == contract_registry.TOOL_WRITE
            and body.get("approval") is not None
            and out["approval"] == "none"
        ):
            self.error(
                "approval_required",
                f"{path}.approval",
                "tool.write changes something with a tool the workflow cannot check: approve each call with "
                "approval: agent(...) or person(...)",
            )
        if contract.name == data_sources.RECIPIENTS:
            self.recipient_steps[name] = out["approval"]
            limit = input_value.get("max")
            if isinstance(limit, int) and not isinstance(limit, bool):
                self.recipient_limits[name] = limit
        self.check_sender_contract(contract, input_value, out["approval"], path)
        self.check_person_approval(contract, out["approval"], path)
        if contract.name == contract_registry.APP_JOB_CONTRACT:
            if not self.ctx.instance_only:
                self.error(
                    "app_job_instance_only",
                    f"{path}.call",
                    "only a service workflow starts a service app job; create it as a service workflow and "
                    "grant it the job",
                )
            self.require_time_limit(
                "a workflow that runs app.run_job", "so the job is stopped when the run is out of time"
            )
            self.check_job_params(input_value, path)
        if contract.name == PHONE_CONTRACT:
            self.check_phone_inputs(input_value, path)
            if self.rework_stack:
                self.error(
                    "phone_in_rework",
                    f"{path}.call",
                    "phone.call cannot run inside a rework block: a round that is retired cannot take back a call",
                )
        if "retry" in body:
            if contract.effect == "write":
                self.error(
                    "retry_not_allowed",
                    f"{path}.retry",
                    f"{tool!r} writes outside; a write is never retried by the workflow, only by its contract's own rules",
                )
            else:
                out["retry"] = {"max_attempts": 1, "backoff_seconds": 0, **body["retry"]}
        if contract.effect == "write":
            self.write_calls.append((tool, _with_data_destinations(out["input"], self.data_refs)))
        else:
            self.read_contracts.add(tool)
            self.read_sources.append((tool, self.source_input(contract, out["input"])))
        self.common(name, body, out, path, scope)
        return out

    def check_input_shape(self, contract, input_value: dict[str, Any], path: str) -> None:
        declared = {f.name: f for f in contract.inputs}
        for key in input_value:
            if key not in declared:
                self.error(
                    "input_field_unknown",
                    f"{path}.input.{key}",
                    f"{contract.name} takes {', '.join(declared)}, not {key!r}",
                )
        for field_ in contract.inputs:
            if field_.required and field_.name not in input_value:
                self.error("input_field_missing", f"{path}.input", f"{contract.name} needs {field_.name!r}")
            elif field_.name in input_value and not _literal_matches(field_.schema, input_value[field_.name]):
                self.error(
                    "input_field_type",
                    f"{path}.input.{field_.name}",
                    f"{contract.name} takes {field_.name!r} as {field_.schema}",
                )
            elif field_.name in input_value:
                self.check_reference_type(contract, field_, input_value[field_.name], path)

    def check_reference_type(self, contract, field_, value: Any, path: str) -> None:
        known = self.referenced_type(value)
        if known is None or REFERENCE_PATTERN.fullmatch(value) is None:
            return
        text, types, may_be_absent = known
        refused = {
            "string": {"object", "array", "number", "integer", "boolean"},
            "integer": {"object", "array", "boolean", "string", "number"},
        }.get(field_.schema, set())
        present = types - {"null"}
        if not refused or not present <= refused:
            return
        if not field_.required and may_be_absent:
            return
        kind = "/".join(sorted(present)) or "null"
        message = f"{contract.name} takes {field_.name!r} as {field_.schema}, but {text} is {kind}"
        if field_.schema == "string":
            message += '; put it inside text, e.g. "Count: $count.output.rows.0.0", or reference a text field'
        self.error("input_reference_type", f"{path}.input.{field_.name}", message)

    def send_step_name(self, input_value: dict[str, Any]) -> str | None:
        ref = input_value.get("send")
        match = _SEND_REF.match(ref) if isinstance(ref, str) else None
        if match is None:
            return None
        called = self.step_calls.get(match.group(1))
        return match.group(1) if called is not None and called[0] == "email.send" else None

    def check_send_reference(self, input_value: dict[str, Any], path: str) -> None:
        if self.send_step_name(input_value) is None:
            self.error(
                "send_reference_invalid",
                f"{path}.input.send",
                "email.find_replies takes send: $<step>.output of an earlier email.send step, nothing else",
            )

    def source_input(self, contract, input_value: dict[str, Any]) -> dict[str, Any]:
        if not contract.derived_sources:
            return input_value
        name = self.send_step_name(input_value)
        if name is None:
            return {"from": []}
        sent = self.step_calls[name][1]
        return {"from": [*(sent.get("to") or []), *(sent.get("cc") or [])]}

    def check_data_read(self, contract, input_value: dict[str, Any], path: str) -> None:
        if contract.name not in data_sources.SQL_CONTRACTS:
            return
        if contract.name == data_sources.RECIPIENTS:
            self.check_recipients_input(input_value, path)
        sql = input_value.get("sql")
        where = f"{path}.input.sql"
        if not isinstance(sql, str):
            return
        if references_in(sql):
            self.error(
                "sql_not_literal", where, "the query is written in the definition and takes no values from steps"
            )
            return
        problem = data_sources.static_sql_problem(sql)
        if problem is not None:
            self.error("sql_not_select", where, problem)

    def check_generic_tool(self, input_value: dict[str, Any], path: str) -> None:
        tool = input_value.get("tool")
        if not isinstance(tool, str) or not _TOOL_NAME.match(tool):
            self.error(
                "tool_name",
                f"{path}.input.tool",
                "tool is the name of one tool of the connection, written in the definition "
                "(letters, digits, '_', '-', '.', ':')",
            )
        arguments = input_value.get("arguments")
        if arguments is not None and not isinstance(arguments, dict):
            self.error("tool_arguments", f"{path}.input.arguments", "arguments is an object of the tool's inputs")

    def check_recipients_input(self, input_value: dict[str, Any], path: str) -> None:
        for column in ("key", "email", "phone", "name"):
            value = input_value.get(column)
            if value is not None and (not isinstance(value, str) or not _COLUMN_NAME.match(value)):
                self.error(
                    "recipients_column",
                    f"{path}.input.{column}",
                    f"{column!r} names a column of the query: letters, digits and underscores",
                )
        if input_value.get("email") is None and input_value.get("phone") is None:
            self.error(
                "recipients_column",
                f"{path}.input",
                "name the column with the email address (email), the phone number (phone), or both",
            )
        limit = input_value.get("max")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= RECIPIENTS_MAX:
            self.error(
                "recipients_max",
                f"{path}.input.max",
                f"max is the most people one run may contact, a whole number from 1 to {RECIPIENTS_MAX}",
            )

    def check_web_read(self, contract, input_value: dict[str, Any], path: str) -> None:
        if contract.name != web_sources.FETCH:
            return
        urls = input_value.get("urls")
        where = f"{path}.input.urls"
        if not isinstance(urls, list):
            return
        if not 1 <= len(urls) <= web_sources.MAX_URLS:
            self.error("url_count", where, f"a web read takes 1 to {web_sources.MAX_URLS} urls, not {len(urls)}")
        named = _values_at(input_value, "domains[]") or []
        if len(named) > web_sources.MAX_DOMAINS:
            self.error(
                "domain_count", f"{path}.input.domains", f"a web read names at most {web_sources.MAX_DOMAINS} domains"
            )
        scope: list[str] = []
        for item in named:
            match = _BINDING_REF.match(item) if isinstance(item, str) else None
            if match is not None and self.bindings.get(match.group(1)) == web_sources.BINDING_KIND:
                scope.append(self.binding_values[match.group(1)])
        for index, item in enumerate(urls):
            spot = f"{where}[{index}]"
            if not isinstance(item, str):
                continue
            if item.startswith("$"):
                step = web_sources.link_reference_step(item)
                called = self.step_calls.get(step) if step else None
                if called is None or called[0] != web_sources.FETCH:
                    self.error(
                        "url_not_fixed",
                        spot,
                        "a url is written in the workflow or is $<step>.output.results[N].links[M].url "
                        "of an earlier web.fetch step, nothing else",
                    )
                continue
            if "$" in item:
                self.error("url_not_fixed", spot, "a url does not embed references")
                continue
            try:
                _url, host = web_sources.check_url(item)
            except web_sources.UrlRefused as exc:
                self.error(exc.code, spot, exc.message)
                continue
            if scope and not web_sources.host_in_scope(host, scope):
                self.error("url_domain_not_bound", spot, f"{host} is not one of the domains bound for this step")

    def check_web_writes(self) -> None:
        kinds = {outside_source(tool) for tool, _input in (*self.read_sources, *self.write_calls)}
        if self.web_steps:
            kinds.add(web_sources.SOURCE_KIND)
        if self.trigger_source is not None and self.reads_run_input:
            kinds.add(self.trigger_source)
        kinds |= {source.get("kind") or CONNECTION_SOURCE for source in self.nested_sources}
        kinds |= self.nested_outside
        read = ", ".join(sorted(OUTSIDE_SOURCES.get(kind, kind) for kind in kinds & outside_kinds() if kind))
        if not read:
            return
        code = "web_write_needs_person" if web_sources.SOURCE_KIND in kinds else "outside_write_needs_person"
        why = (
            f"this workflow reads content from outside ({read}). Someone outside your organization can write that "
            "content, and it could tell an agent what to do, so a person must approve each write: use approval: "
            "person (an agent's approval, or 'agent or person', is not enough)"
        )
        for where, tool, approval in self.write_approvals:
            if not has_person_stage(approval):
                self.error(code, where, f"{tool} writes outside, and {why}")
        if self.nested_unguarded:
            self.error(
                code,
                "do",
                f"a nested workflow writes outside without a person's approval, and {why}: "
                f"{', '.join(sorted(set(self.nested_unguarded)))}",
            )

    def check_destinations(self, contract, input_value: dict[str, Any], path: str) -> None:
        for destination in contract.destinations:
            values = _values_at(input_value, destination.path)
            if values is None and not destination.required:
                continue
            if values is None:
                self.error(
                    "destination_missing",
                    f"{path}.input.{destination.path}",
                    f"{contract.name} needs its destination {destination.path!r}",
                )
                continue
            for value in values:
                where = f"{path}.input.{destination.path}"
                if not isinstance(value, str) or not value:
                    self.error("destination_not_bound", where, "a destination is a fixed value or a $bindings.<name>")
                    continue
                if value.startswith("$"):
                    match = _BINDING_REF.match(value)
                    data_step = self.data_recipient_step(contract, destination.path, value) if match is None else None
                    if data_step is not None:
                        self.data_refs[value] = data_step
                    elif match is None:
                        self.error(
                            "destination_from_data",
                            where,
                            "a destination is never taken from a step's output or the run; bind it with $bindings.<name>",
                        )
                    elif (
                        match.group(1) in self.bindings
                        and self.bindings[match.group(1)] not in destination.binding_kinds
                    ):
                        self.error(
                            "destination_not_bound",
                            where,
                            f"{destination.path!r} needs a {' or '.join(destination.binding_kinds)} binding, "
                            f"{match.group(1)!r} is a {self.bindings[match.group(1)]}",
                        )
                elif "$" in value:
                    self.error("destination_from_data", where, "a destination does not embed references")
                elif not destination.allow_literal:
                    self.error("destination_not_bound", where, "this destination must be a binding")

    def data_recipient_step(self, contract, field_path: str, value: str) -> str | None:
        field = _DATA_RECIPIENT_FIELDS.get((contract.name, field_path))
        match = _LOOP_ITEM_REF.match(value)
        if field is None or match is None or match.group(2) != field or match.group(1) not in self.loop_vars:
            return None
        source = self.loop_ins.get(match.group(1))
        found = _RECIPIENTS_REF.match(source) if isinstance(source, str) else None
        if found is None or found.group(1) not in self.recipient_steps:
            return None
        return found.group(1)

    def list_approved_by(self, binding: str | None) -> bool:
        for step in set(self.data_refs.values()):
            approval = self.recipient_steps.get(step)
            stages = approval if isinstance(approval, list) else [approval]
            if binding is None:
                if not any(isinstance(stage, str) and _PERSON_STAGE.match(stage) for stage in stages):
                    return False
            elif f"person($bindings.{binding})" not in stages:
                return False
        return bool(self.data_refs)

    def require_message_approval(self, contract, approval: Any, path: str, who: str) -> None:
        if approval == "none":
            self.error(
                "approval_required",
                f"{path}.approval",
                f"{contract.name} contacts people taken from data: {who} approves the list once per run, and each "
                "message still needs at least approval: agent($bindings.<an agent>)",
            )

    def recipient_values(self, input_value: dict[str, Any], key: str) -> list[str]:
        found: list[str] = []
        raw = input_value.get(key)
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, str):
                continue
            match = _BINDING_REF.match(item)
            if match is not None:
                bound = self.binding_values.get(match.group(1))
                if bound is not None and self.bindings.get(match.group(1)) == "email":
                    found.append(bound.strip().lower())
            elif not item.startswith("$"):
                found.append(item.strip().lower())
        return found

    def check_sender_contract(self, contract, input_value: dict[str, Any], approval: Any, path: str) -> None:
        if contract.sender_binding is None:
            return
        name = contract.sender_binding
        if self.bindings.get(name) != "person":
            self.error(
                "sender_missing",
                f"{path}.call",
                f"{contract.name} acts in a person's name: declare a person binding named {name!r}",
            )
        else:
            self.used_bindings.add(name)
        limits = {"to": (1, MAX_TO), "cc": (0, MAX_CC), "from": (1, MAX_TO)}
        seen: dict[str, str] = {}
        for key, (low, high) in limits.items():
            if key not in {f.name for f in contract.inputs}:
                continue
            raw = input_value.get(key)
            items = raw if isinstance(raw, list) else []
            if not (low <= len(items) <= high):
                self.error(
                    "recipient_count",
                    f"{path}.input.{key}",
                    f"{contract.name} takes {low} to {high} addresses in {key!r}, not {len(items)}",
                )
            for address in self.recipient_values(input_value, key):
                if not _EMAIL.match(address) or not address.isascii():
                    self.error("recipient_invalid", f"{path}.input.{key}", f"{address!r} is not an email address")
                elif address in seen and seen[address] != key:
                    self.error(
                        "recipient_duplicate",
                        f"{path}.input.{key}",
                        f"{address} is in both {seen[address]!r} and {key!r}",
                    )
                seen.setdefault(address, key)
        if contract.requires_person_approval and self.list_approved_by(name):
            self.require_message_approval(contract, approval, path, f"person($bindings.{name})")
        elif contract.requires_person_approval:
            stages = approval if isinstance(approval, list) else [approval]
            if f"person($bindings.{name})" not in stages:
                person = name.replace("_", " ").capitalize()
                noun = "email" if contract.audience_kind == "email" else "message"
                self.error(
                    "approval_person_required",
                    f"{path}.approval",
                    f"This {noun} goes out in {person}'s name, so {person} must approve it before it is sent",
                )

    def check_person_approval(self, contract, approval: Any, path: str) -> None:
        if not contract.requires_person_approval or contract.sender_binding is not None:
            return
        if self.list_approved_by(None):
            self.require_message_approval(contract, approval, path, "a person")
            return
        stages = approval if isinstance(approval, list) else [approval]
        if not any(isinstance(stage, str) and _PERSON_STAGE.match(stage) for stage in stages):
            self.error(
                "approval_person_required",
                f"{path}.approval",
                "A person must approve this step before it runs: choose one of the workflow's people to approve it",
            )

    def check_job_params(self, input_value: dict[str, Any], path: str) -> None:
        from src.workflows import param_schema
        from src.workflows.definition_view import resolve_value

        resolve = self.ctx.resolve_job_params
        if resolve is None or not self.ctx.instance_only:
            return
        app = resolve_value(self.definition, input_value.get("app"))
        job = resolve_value(self.definition, input_value.get("job"))
        if not isinstance(app, str) or not isinstance(job, str) or references_in(app) or references_in(job):
            return
        found, schema = resolve(app, job)
        if not found:
            self.warn(
                "job_not_found",
                f"{path}.input.job",
                f"no deployed app {app!r} declares a job {job!r}; readiness refuses to activate until one does",
            )
            return
        for name, message, kind in param_schema.literal_problems(schema, input_value.get("params")):
            where = f"{path}.input.params" + (f".{name}" if name else "")
            text = f"job {job!r} of app {app!r}: {message}"
            if kind == param_schema.MISSING:
                self.warn("job_param_missing", where, f"{text}; readiness refuses to activate until it is set")
            else:
                self.error("job_params_invalid", where, text)

    def check_phone_inputs(self, input_value: dict[str, Any], path: str) -> None:
        agent = input_value.get("agent")
        match = _BINDING_REF.match(agent) if isinstance(agent, str) else None
        if match is None or (match.group(1) in self.bindings and self.bindings[match.group(1)] != "agent"):
            self.error("phone_agent_binding", f"{path}.input.agent", "agent is a $bindings.<name> of kind agent")
        questions = input_value.get("questions")
        if isinstance(questions, list):
            if not 1 <= len(questions) <= PHONE_MAX_QUESTIONS:
                self.error(
                    "phone_questions",
                    f"{path}.input.questions",
                    f"phone.call asks 1 to {PHONE_MAX_QUESTIONS} questions, not {len(questions)}",
                )
            for question in questions:
                if isinstance(question, str) and (not question.strip() or len(question) > PHONE_MAX_QUESTION_CHARS):
                    self.error(
                        "phone_questions",
                        f"{path}.input.questions",
                        f"every question is text of at most {PHONE_MAX_QUESTION_CHARS} characters",
                    )
        language = input_value.get("language")
        if isinstance(language, str) and not language.startswith("$") and language not in ("cs", "en"):
            self.error("phone_language", f"{path}.input.language", "language is cs or en")
        brief = input_value.get("brief")
        if isinstance(brief, str) and len(brief) > PHONE_MAX_BRIEF_CHARS:
            self.error("phone_brief", f"{path}.input.brief", f"brief is at most {PHONE_MAX_BRIEF_CHARS} characters")

    def approval(self, contract, raw: Any, path: str) -> str | list[str]:
        where = f"{path}.approval"
        if raw is None:
            if contract.effect == "write":
                self.error(
                    "approval_required",
                    where,
                    "Choose who approves this step before it changes anything outside Agnes",
                )
            return "none"
        if isinstance(raw, list) and not raw:
            self.error(
                "invalid_approval", where, "approval is 'none' or at least one approver; an empty list is refused"
            )
            return "none"
        items = raw if isinstance(raw, list) else [raw]
        parsed: list[dict[str, Any]] = []
        texts: list[str] = []
        for item in items:
            stage = parse_stage(item)
            if stage is None and isinstance(item, str) and RUN_STARTER in item:
                self.error(
                    "invalid_approval",
                    where,
                    "the person who started a run cannot approve its actions: approve with person (the owner) "
                    "or person($bindings.<name>)",
                )
                continue
            if stage is None:
                self.error(
                    "invalid_approval",
                    where,
                    f"{item!r} is not none, person, agent($bindings.x), person($bindings.x) "
                    "or agent($bindings.x) or person($bindings.y)",
                )
                continue
            mode = stage.mode
            entry: dict[str, Any] = {"mode": mode}
            if mode == "person" and stage.binding is not None:
                self.person_approvers.add(stage.binding)
            if stage.or_binding is not None:
                self.person_approvers.add(stage.or_binding)
            if stage.binding is not None:
                if mode == "none":
                    self.error("invalid_approval", where, "approval: none takes no approver")
                    continue
                expected = "agent" if mode == "agent" else "person"
                if not self.binding_is(stage.binding, expected):
                    self.error(
                        "invalid_approval",
                        where,
                        f"{mode}(...) needs a {expected} binding, {stage.binding!r} is not one",
                    )
                    continue
                self.used_bindings.add(stage.binding)
                entry["approver"] = stage.binding
            elif mode == "agent":
                self.error(
                    "invalid_approval",
                    where,
                    "an agent approval names the agent that decides: agent($bindings.<name>)",
                )
                continue
            if stage.or_person and not self.escalation_ok(contract, stage, where):
                continue
            parsed.append(entry)
            texts.append(item)
        modes = [p["mode"] for p in parsed]
        if "none" in modes and len(parsed) > 1:
            self.error("invalid_approval", where, "approval: none cannot be combined with another approval")
        if len(set(modes)) != len(modes):
            self.error("invalid_approval", where, "each approval mode appears once")
        if contract.effect == "read" and not contract.requires_person_approval and any(m != "none" for m in modes):
            self.error("invalid_approval", where, f"{contract.name} only reads; it needs no approval")
        if not texts:
            return "none"
        return texts if len(texts) > 1 else texts[0]

    def binding_is(self, name: str, expected: str) -> bool:
        kind = self.bindings.get(name)
        return kind == expected or (expected == "person" and kind == "role")

    def escalation_ok(self, contract, stage, where: str) -> bool:
        if contract.name in rework_rules.NO_ESCALATION_CONTRACTS:
            self.error(
                "invalid_approval", where, f"{contract.name} always needs a person: 'agent or person' is not allowed"
            )
            return False
        if stage.or_binding is not None:
            if not self.binding_is(stage.or_binding, "person"):
                self.error(
                    "invalid_approval", where, f"person(...) needs a person binding, {stage.or_binding!r} is not one"
                )
                return False
            self.used_bindings.add(stage.or_binding)
        return True

    def kind_human(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        out: dict[str, Any] = {"human": body["human"]}
        if body["human"] == RUN_STARTER:
            self.starter_fallback(body, out, path)
        else:
            match = _BINDING_REF.match(body["human"])
            if match is None or not self.binding_is(match.group(1), "person"):
                self.error(
                    "invalid_human", f"{path}.human", f"a human step names a $bindings.<person> or {RUN_STARTER}"
                )
            else:
                self.used_bindings.add(match.group(1))
            if "fallback" in body:
                self.error(
                    "invalid_fallback",
                    f"{path}.fallback",
                    f"a fallback is only for a step that asks whoever started the run (human: {RUN_STARTER})",
                )
        if "task" in body:
            self.check_references(body["task"], scope, f"{path}.task")
            out["task"] = body["task"]
        if "output_schema" in body and not isinstance(body["output_schema"], dict):
            self.error(
                "invalid_output_schema", f"{path}.output_schema", "a human step answers with an object of named fields"
            )
        if "answer" in body:
            self.no_answer(body, out, path)
        if "escalate" in body:
            self.escalation(body, out, path)
        self.common(name, body, out, path, scope)
        return out

    def escalation(self, body: dict[str, Any], out: dict[str, Any], path: str) -> None:
        raw = body["escalate"]
        if body.get("answer") == ANSWER_NONE:
            self.error(
                "invalid_escalate",
                f"{path}.escalate",
                f"a step with answer: {ANSWER_NONE} waits for no answer, so there is nothing to escalate",
            )
            return
        to = raw["to"]
        if to != ESCALATE_TO_MANAGER:
            match = _BINDING_REF.match(to)
            if match is None or not self.binding_is(match.group(1), "person"):
                self.error(
                    "invalid_escalate",
                    f"{path}.escalate.to",
                    f"an escalation goes to {ESCALATE_TO_MANAGER} or to a $bindings.<person or role>",
                )
                return
            self.used_bindings.add(match.group(1))
        out["escalate"] = {"after_hours": int(raw["after_hours"]), "to": to, "mode": raw.get("mode", ESCALATE_ADD)}

    def no_answer(self, body: dict[str, Any], out: dict[str, Any], path: str) -> None:
        if body["answer"] not in ANSWER_MODES:
            self.error("invalid_answer", f"{path}.answer", f"answer is one of: {', '.join(ANSWER_MODES)}")
            return
        out["answer"] = body["answer"]
        if body["answer"] != ANSWER_NONE:
            return
        for key in ("output_schema", "checks"):
            if key in body:
                self.error(
                    "invalid_answer",
                    f"{path}.{key}",
                    f"a step with answer: {ANSWER_NONE} waits for no answer, so it takes no {key}",
                )

    def starter_fallback(self, body: dict[str, Any], out: dict[str, Any], path: str) -> None:
        if "fallback" not in body:
            return
        raw = body["fallback"]
        match = _BINDING_REF.match(raw) if isinstance(raw, str) else None
        if match is None or not self.binding_is(match.group(1), "person"):
            self.error(
                "invalid_fallback",
                f"{path}.fallback",
                "the fallback names the $bindings.<person or role> who answers when nobody started the run",
            )
            return
        self.used_bindings.add(match.group(1))
        out["fallback"] = raw

    def kind_workflow(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        out: dict[str, Any] = {"workflow": body["workflow"]}
        if loop_depth > 0:
            self.error("nested_in_loop", f"{path}.workflow", "a nested workflow cannot run inside a loop")
        if self.rework_stack:
            self.error("nested_in_rework", f"{path}.workflow", "a nested workflow cannot run inside a rework block")
        if "digest" not in body:
            self.error("nested_digest_missing", f"{path}.digest", "a nested workflow is pinned by its digest")
        else:
            out["digest"] = body["digest"]
            self.nest(body["workflow"], body["digest"], path)
        if "input" in body:
            self.check_references(body["input"], scope, f"{path}.input")
            out["input"] = copy.deepcopy(body["input"])
        self.common(name, body, out, path, scope)
        return out

    def nest(self, ref: str, digest: str, path: str) -> None:
        if self.ctx.artifact_id is not None and ref == self.ctx.artifact_id:
            self.error("nested_cycle", f"{path}.workflow", "a workflow cannot run itself")
            return
        resolver = self.ctx.resolve_workflow
        if resolver is None:
            self.warn("nesting_unchecked", f"{path}.workflow", "nesting depth and cycles were not checked here")
            return
        budget = [50]

        def expand(child_ref: str, child_digest: str, chain: tuple[str, ...], depth: int) -> None:
            budget[0] -= 1
            if budget[0] < 0:
                self.error("nested_too_large", f"{path}.workflow", "the nested workflows expand too far")
                return
            if depth > MAX_NESTING_DEPTH:
                self.error("nested_too_deep", f"{path}.workflow", f"workflows nest at most {MAX_NESTING_DEPTH} levels")
                return
            if child_ref in chain or child_ref == self.ctx.artifact_id:
                self.error(
                    "nested_cycle",
                    f"{path}.workflow",
                    f"{child_ref} is already part of this chain: nesting must not loop",
                )
                return
            resolved = resolver(child_ref, child_digest)
            if resolved is None:
                self.error(
                    "nested_not_found",
                    f"{path}.workflow",
                    f"no workflow {child_ref} with digest {child_digest} that you may use",
                )
                return
            if self.ctx.owner_user_id is not None and resolved.owner_user_id != self.ctx.owner_user_id:
                self.error(
                    "nested_other_owner",
                    f"{path}.workflow",
                    f"{child_ref} belongs to someone else; a nested workflow has the same owner",
                )
                return
            self.nested.append({"ref": child_ref, "digest": child_digest, "depth": depth})
            from src.workflows.actions.disclosure import read_sources_of

            self.nested_sources.extend(read_sources_of(resolved.definition))
            if calls_phone(resolved.definition):
                self.nested_outside.add(PHONE_SOURCE)
            self.nested_unguarded.extend(unguarded_writes(resolved.definition))
            for grand_ref, grand_digest in nested_references(resolved.definition):
                expand(grand_ref, grand_digest, (*chain, child_ref), depth + 1)

        expand(ref, digest, (), 1)

    def kind_by(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        if self.rework_stack:
            self.error("dedupe_in_rework", f"{path}.by", "a dedupe step cannot run inside a rework block")
        out: dict[str, Any] = {"by": body["by"], "scope": body.get("scope", "workflow")}
        refs = []
        try:
            refs = [parse_reference(body["by"])]
        except ExpressionError:
            self.error(
                "invalid_dedupe", f"{path}.by", "dedupe 'by' is one reference such as $assess.output.comment_ids"
            )
        for ref in refs:
            self.reference_ok(ref, scope, f"{path}.by")
        if "source" in body:
            out["source"] = body["source"]
        return out

    def kind_do(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        return {"do": self.steps(body["do"], f"{path}.do", scope, control_depth + 1, loop_depth)}

    def kind_switch(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        cases: list[dict[str, Any]] = []
        produced = set(scope)
        default_seen = False
        for index, case in enumerate(body["switch"]):
            where = f"{path}.switch[{index}]"
            if default_seen:
                self.error("switch_default_not_last", where, "the default case is the last one")
            if "default" in case:
                default_seen = True
                if set(case) != {"default"}:
                    self.error("invalid_switch_case", where, "a default case has only 'default'")
                    continue
                default = case["default"]
                if default == "end":
                    cases.append({"default": "end"})
                elif isinstance(default, list) and default:
                    branch_scope = set(scope)
                    cases.append(
                        {
                            "default": self.steps(
                                default, f"{where}.default", branch_scope, control_depth + 1, loop_depth
                            )
                        }
                    )
                    produced |= branch_scope
                else:
                    self.error("invalid_switch_case", where, "default is 'end' or a list of steps")
                continue
            if set(case) != {"when", "do"}:
                self.error("invalid_switch_case", where, "a case has 'when' and 'do', or 'default'")
                continue
            self.check_expression(case["when"], scope, f"{where}.when")
            if not isinstance(case["do"], list) or not case["do"]:
                self.error("invalid_switch_case", f"{where}.do", "'do' is a list of steps")
                continue
            if not all(
                isinstance(s, dict) and len(s) == 1 and isinstance(next(iter(s.values())), dict) for s in case["do"]
            ):
                self.error("invalid_switch_case", f"{where}.do", "each step is a single {name: body} entry")
                continue
            branch_scope = set(scope)
            cases.append(
                {
                    "when": case["when"],
                    "do": self.steps(case["do"], f"{where}.do", branch_scope, control_depth + 1, loop_depth),
                }
            )
            produced |= branch_scope
        if not default_seen:
            self.warn(
                "switch_without_default", path, "a switch without a default ends the workflow when no case matches"
            )
        scope |= produced
        return {"switch": cases}

    def kind_fork(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        branches: dict[str, Any] = {}
        produced = set(scope)
        for branch_name, branch in body["fork"].items():
            where = f"{path}.fork.{branch_name}"
            if not _NAME.match(branch_name):
                self.error("invalid_branch_name", where, "a branch name is lower-case letters, digits and underscores")
                continue
            if not isinstance(branch, dict):
                self.error("invalid_branch", where, "a branch is a step body")
                continue
            branch_scope = set(scope)
            branches[branch_name] = self.body(branch_name, branch, where, branch_scope, control_depth + 1, loop_depth)
            produced |= branch_scope
            produced.add(branch_name)
        scope |= produced
        return {"fork": branches}

    def kind_for(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        loop = body["for"]
        where = f"{path}.for"
        if self.rework_stack:
            self.error("loop_in_rework", where, "a for loop cannot run inside a rework block")
        if not isinstance(loop, dict):
            self.error("invalid_loop", where, "'for' is an object with max_iterations and do")
            return {}
        unknown = sorted(set(loop) - {"max_iterations", "in", "while", "as", "do"})
        for key in unknown:
            self.error("key_not_allowed", f"{where}.{key}", f"{key!r} is not allowed in a for loop")
        iterations = loop.get("max_iterations")
        over_recipients = _RECIPIENTS_REF.match(loop.get("in")) if isinstance(loop.get("in"), str) else None
        recipients_step = over_recipients.group(1) if over_recipients else None
        ceiling = RECIPIENTS_MAX if recipients_step in self.recipient_steps else MAX_LOOP_ITERATIONS
        if not isinstance(iterations, int) or isinstance(iterations, bool) or not 1 <= iterations <= ceiling:
            self.error(
                "loop_unbounded",
                f"{where}.max_iterations",
                f"a loop needs max_iterations from 1 to {ceiling}",
            )
        elif recipients_step in self.recipient_limits and iterations < self.recipient_limits[recipients_step]:
            self.error(
                "loop_shorter_than_list",
                f"{where}.max_iterations",
                f"step {recipients_step} may return up to {self.recipient_limits[recipients_step]} people; "
                "max_iterations must be at least that, or the run fails on a longer list",
            )
        if ("in" in loop) == ("while" in loop):
            self.error("invalid_loop", where, "a loop has exactly one of 'in' (a list) or 'while' (an expression)")
        if loop_depth + 1 > MAX_LOOP_NESTING:
            self.error("loop_nesting", where, f"loops nest at most {MAX_LOOP_NESTING} levels")
        steps = loop.get("do")
        if (
            not isinstance(steps, list)
            or not steps
            or not all(isinstance(s, dict) and len(s) == 1 and isinstance(next(iter(s.values())), dict) for s in steps)
        ):
            self.error("invalid_loop", f"{where}.do", "'do' is a list of steps")
            return {}
        out_loop: dict[str, Any] = {"max_iterations": iterations}
        inner = set(scope)
        if "in" in loop:
            try:
                parse_reference(loop["in"])
            except (ExpressionError, TypeError):
                self.error("invalid_loop", f"{where}.in", "'in' is one reference to a list")
            else:
                self.check_references(loop["in"], scope, f"{where}.in")
            out_loop["in"] = loop["in"]
        if "while" in loop:
            self.check_expression(loop["while"], inner, f"{where}.while")
            out_loop["while"] = loop["while"]
        variable = loop.get("as", "item")
        if not isinstance(variable, str) or not _NAME.match(variable):
            self.error("invalid_loop", f"{where}.as", "'as' is a lower-case name")
            variable = "item"
        if variable in self.names or variable in self.bindings or variable in ("bindings", "run"):
            self.error(
                "loop_variable_shadows", f"{where}.as", f"{variable!r} is already a step, binding or reserved name"
            )
        entered = variable not in self.loop_vars
        self.loop_vars.add(variable)
        item_schema = self.loop_item_schema(loop.get("in"))
        previous_in = self.loop_ins.get(variable)
        self.loop_ins[variable] = loop.get("in")
        previous_schema = self.loop_schemas.pop(variable, None)
        if item_schema is not None:
            self.loop_schemas[variable] = item_schema
        out_loop["as"] = variable
        inner.add(variable)
        out_loop["do"] = self.steps(steps, f"{where}.do", inner, control_depth + 1, loop_depth + 1)
        if entered:
            self.loop_vars.discard(variable)
        self.loop_ins.pop(variable, None)
        if previous_in is not None:
            self.loop_ins[variable] = previous_in
        self.loop_schemas.pop(variable, None)
        if previous_schema is not None:
            self.loop_schemas[variable] = previous_schema
        scope |= inner - {variable}
        return {"for": out_loop}

    def loop_item_schema(self, source: Any) -> dict[str, Any] | None:
        if not isinstance(source, str):
            return None
        try:
            resolved = self.reference_schema(parse_reference(source))
        except ExpressionError:
            return None
        if resolved is None or resolved[0].get("type") != "array":
            return None
        items = resolved[0].get("items")
        return items if isinstance(items, dict) else None

    def kind_rework(self, name, body, path, scope, control_depth, loop_depth) -> dict[str, Any]:
        block = body["rework"]
        where = f"{path}.rework"
        if not isinstance(block, dict):
            self.error("invalid_rework", where, "'rework' is an object with max_repeats and do")
            return {}
        if self.rework_stack:
            self.error("rework_nested", where, "a rework block cannot run inside another rework block")
        if loop_depth > 0:
            self.error("rework_in_loop", where, "a rework block cannot run inside a for loop")
        for key in sorted(set(block) - {"max_repeats", "do"}):
            self.error("key_not_allowed", f"{where}.{key}", f"{key!r} is not allowed in a rework block")
        repeats = block.get("max_repeats")
        if not isinstance(repeats, int) or isinstance(repeats, bool) or not 1 <= repeats <= MAX_REWORK_REPEATS:
            self.error(
                "rework_unbounded",
                f"{where}.max_repeats",
                f"a rework block needs max_repeats from 1 to {MAX_REWORK_REPEATS}",
            )
        steps = block.get("do")
        if (
            not isinstance(steps, list)
            or not steps
            or not all(isinstance(s, dict) and len(s) == 1 and isinstance(next(iter(s.values())), dict) for s in steps)
        ):
            self.error("invalid_rework", f"{where}.do", "'do' is a list of steps")
            return {}
        inner = set(scope)
        inner.add("rework")
        self.rework_stack.append({"approval": False})
        out_steps = self.steps(steps, f"{where}.do", inner, control_depth + 1, loop_depth)
        frame = self.rework_stack.pop()
        if not frame["approval"]:
            self.error(
                "rework_without_approval",
                where,
                "a rework block repeats when an approval inside it is rejected, so it needs a write with an approval",
            )
        scope |= inner - {"rework"}
        return {"rework": {"max_repeats": repeats, "do": out_steps}}


def _values_at(value: Any, path: str) -> list[Any] | None:
    current: list[Any] = [value]
    for segment in path.split("."):
        many = segment.endswith("[]")
        key = segment[:-2] if many else segment
        nxt: list[Any] = []
        for item in current:
            if not isinstance(item, dict) or key not in item:
                return None
            found = item[key]
            if many:
                if not isinstance(found, list) or not found:
                    return None
                nxt.extend(found)
            else:
                nxt.append(found)
        current = nxt
    return current


def _schema_issues(definition: Any) -> list[Issue]:
    validator = Draft202012Validator(workflow_json_schema())
    issues = []
    for error in sorted(validator.iter_errors(definition), key=lambda e: [str(p) for p in e.absolute_path])[:25]:
        parts: list[str] = []
        for part in error.absolute_path:
            parts.append(f"[{part}]" if isinstance(part, int) else (f".{part}" if parts else str(part)))
        message = error.message[:300]
        if (
            error.validator == "additionalProperties"
            and isinstance(error.instance, dict)
            and "switch" in error.instance
            and "default" in error.instance
        ):
            message = (
                "'default' is not a sibling of 'switch'; put it inside the switch list as its last item: "
                "- default: <step list or end>"
            )
        elif error.validator == "minLength" and error.instance == "":
            key = error.absolute_path[-1] if error.absolute_path else None
            message = _EMPTY_FIELD.get(key, "Fill this in") if isinstance(key, str) else "Fill this in"
        elif list(error.absolute_path)[-2:] == ["escalate", "after_hours"]:
            message = f"Set whole hours from {MIN_ESCALATE_HOURS} to {MAX_ESCALATE_HOURS}"
        elif error.validator in ("oneOf", "anyOf") and list(error.absolute_path) == ["trigger"]:
            where, message = _trigger_issue(error.instance)
            parts = [where]
        issues.append(Issue("schema", "".join(parts) or "(root)", message))
    return issues


_TRIGGER_WAYS = "by hand, on a schedule, from a webhook, on a Jira event or from a start form"

_TRIGGER_SHAPE = {
    "manual": "A manual start is written as manual: true",
    "webhook": "A webhook start is written as webhook: true",
    "event": "A Jira event names jira: issue_created, the site (name.atlassian.net) and the project key",
    "form": "A start form lists 1 to 20 fields, and who may submit it as $bindings.<name> of people",
}


def _trigger_issue(trigger: Any) -> tuple[str, str]:
    if isinstance(trigger, dict) and "timezone" in trigger:
        if "schedule" not in trigger:
            return "trigger.timezone", "A time zone goes with a schedule: add schedule, or remove timezone"
        zone = trigger["timezone"]
        if set(trigger) == {"schedule", "timezone"} and not (isinstance(zone, str) and zone.strip()):
            return "trigger.timezone", "Name the time zone as the tz database does, for example Europe/Prague"
        if set(trigger) == {"schedule", "timezone"} and isinstance(zone, str) and len(zone) > MAX_TIMEZONE_LENGTH:
            return "trigger.timezone", f"A time zone name is at most {MAX_TIMEZONE_LENGTH} characters"
        trigger = {key: value for key, value in trigger.items() if key != "timezone"}
    if not isinstance(trigger, dict) or not trigger or any(key not in TRIGGER_KINDS for key in trigger):
        return "trigger", f"Choose how a run starts: {_TRIGGER_WAYS}"
    if len(trigger) > 1:
        names = [str(key) for key in trigger]
        return "trigger", f"A run starts one way: keep one of {', '.join(names[:-1])} and {names[-1]}"
    ((kind, value),) = trigger.items()
    if kind == "schedule":
        if isinstance(value, str) and value.strip():
            return "trigger.schedule", "Write when it runs in at most 100 characters, for example every 3h"
        return "trigger.schedule", "Write when it runs, for example every 3h or cron 0 8 * * 1-5"
    return f"trigger.{kind}", _TRIGGER_SHAPE[kind]


_EMPTY_FIELD = {
    "agent": "Pick the agent that does this step",
    "human": "Pick the person who answers this step",
    "task": "Say what this step does",
    "call": "Pick the action this step takes",
    "action": "Pick the action this step takes",
    "when": "Write the condition for this case",
    "in": "Say what the steps repeat over",
    "while": "Write the condition the steps repeat while",
    "goal": "Say what the workflow is for",
}


def _disclosure(walk: _Walk) -> dict[str, Any]:
    sources: list[dict[str, Any]] = []
    for tool, read_input in walk.read_sources:
        contract = contract_registry.get_contract(tool)
        if contract is None or contract.source_label is None:
            continue
        if contract.name in data_sources.SQL_CONTRACTS:
            for entry in data_sources.query_sources(read_input.get("sql")):
                if entry not in sources:
                    sources.append(entry)
            continue
        found = False
        for field_ in contract.destinations:
            for value in _values_at(read_input, field_.path) or []:
                match = _BINDING_REF.match(value) if isinstance(value, str) else None
                entry: dict[str, Any] = {"kind": contract.source_label, "binding": match.group(1) if match else None}
                if match is None:
                    entry["value"] = value if isinstance(value, str) else None
                found = True
                if entry not in sources:
                    sources.append(entry)
        if not found:
            entry = {"kind": contract.source_label, "binding": None, "value": None}
            if entry not in sources:
                sources.append(entry)
    for _path, hosts in walk.web_steps:
        for host in hosts:
            entry = {"kind": web_sources.SOURCE_KIND, "binding": None, "value": host}
            if entry not in sources:
                sources.append(entry)
    for _path, tables, collection_bindings in walk.data_steps:
        for table in tables:
            entry = {"kind": "agnes_table", "binding": None, "value": table}
            if entry not in sources:
                sources.append(entry)
        for binding in collection_bindings:
            entry = {"kind": "collection", "binding": binding}
            if entry not in sources:
                sources.append(entry)
    for nested_source in walk.nested_sources:
        entry = {"kind": nested_source["kind"], "binding": None, "value": nested_source["value"]}
        if entry not in sources:
            sources.append(entry)
    destinations: list[dict[str, Any]] = []
    for tool, call_input in walk.write_calls:
        contract = contract_registry.get_contract(tool)
        if contract is None or contract.audience_kind is None:
            continue
        for field_ in contract.destinations:
            for value in _values_at(call_input, field_.path) or []:
                match = _BINDING_REF.match(value) if isinstance(value, str) else None
                target: dict[str, Any] = {"kind": contract.audience_kind, "binding": match.group(1) if match else None}
                if match is None:
                    target["value"] = value if isinstance(value, str) else None
                if target not in destinations:
                    destinations.append(target)
    required: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    for source in sources:
        unknown = source["binding"] is None and source.get("value") is None
        for target in destinations:
            pair = {"source": source, "destination": target}
            if not unknown and (source["kind"], target["kind"]) in supported_disclosure_pairs():
                required.append(pair)
            else:
                blocked.append(pair)
    return {"acknowledgements_required": required, "blocked": blocked}


def _with_data_destinations(value: Any, refs: dict[str, str]) -> Any:
    if not refs:
        return value
    if isinstance(value, dict):
        return {k: _with_data_destinations(v, refs) for k, v in value.items()}
    if isinstance(value, list):
        return [_with_data_destinations(v, refs) for v in value]
    if isinstance(value, str) and value in refs:
        return f"{DATA_DESTINATION_PREFIX}{refs[value]}"
    return value


def _min_cron_gap(fields: list[set[int]]) -> int:
    from datetime import date, timedelta

    from src.scheduler import _cron_date_matches

    times = sorted(h * 60 + m for h in fields[1] for m in fields[0])
    best = min((b - a for a, b in pairwise(times)), default=1 << 30)
    if best < MIN_SCHEDULE_MINUTES:
        return best
    previous: date | None = None
    day = date(2024, 1, 1)
    for _ in range(1461):
        if _cron_date_matches(day, fields):
            if previous is not None:
                best = min(best, (day - previous).days * 1440 + times[0] - times[-1])
            previous = day
        day += timedelta(days=1)
    return best


def _literal_matches(schema: str, value: Any) -> bool:
    if schema == "string_list":
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    if isinstance(value, str):
        return schema == "string" or REFERENCE_PATTERN.fullmatch(value) is not None
    if schema == "string":
        return False
    if schema == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if schema == "object":
        return isinstance(value, dict)
    return True


def _first_non_json(raw: Any) -> str | None:
    stack: list[tuple[Any, str]] = [(raw, "(root)")]
    while stack:
        value, where = stack.pop()
        if isinstance(value, dict):
            for key, item in value.items():
                if not isinstance(key, str):
                    return where
                stack.append((item, f"{where}.{key}" if where != "(root)" else key))
        elif isinstance(value, list):
            stack.extend((item, f"{where}[{i}]") for i, item in enumerate(value))
        elif isinstance(value, float):
            if not math.isfinite(value):
                return where
        elif value is not None and not isinstance(value, str | int | bool):
            return where
    return None


def _too_deep(raw: Any) -> bool:
    stack: list[tuple[Any, int]] = [(raw, 1)]
    while stack:
        value, depth = stack.pop()
        if depth > MAX_DOCUMENT_DEPTH:
            return True
        if isinstance(value, dict):
            stack.extend((item, depth + 1) for item in value.values())
        elif isinstance(value, list):
            stack.extend((item, depth + 1) for item in value)
    return False


def validate_definition(raw: Any, ctx: ValidationContext | None = None) -> ValidationResult:
    try:
        return _validate(raw, ctx or ValidationContext())
    except RecursionError:
        refused = ValidationResult()
        refused.errors.append(Issue("too_deep", "(root)", f"a definition nests at most {MAX_DOCUMENT_DEPTH} levels"))
        return refused


def _validate(raw: Any, ctx: ValidationContext) -> ValidationResult:
    result = ValidationResult()
    if not isinstance(raw, dict):
        result.errors.append(Issue("schema", "(root)", "a workflow definition is an object"))
        return result
    if _too_deep(raw):
        result.errors.append(Issue("too_deep", "(root)", f"a definition nests at most {MAX_DOCUMENT_DEPTH} levels"))
        return result
    if raw.get("trigger") == "manual":
        raw = {**raw, "trigger": {"manual": True}}
    bad = _first_non_json(raw)
    if bad is not None:
        result.errors.append(
            Issue("not_json", bad, "a definition holds only text, numbers, booleans, lists and objects")
        )
        return result
    if len(canonical_json(raw)) > MAX_DEFINITION_BYTES:
        result.errors.append(Issue("too_large", "(root)", f"a definition is at most {MAX_DEFINITION_BYTES // 1024} KB"))
        return result
    schema_issues = _schema_issues(raw)
    if schema_issues:
        result.errors.extend(schema_issues)
        return result
    walk = _Walk(raw, ctx)
    normalized = walk.top_level()
    scope: set[str] = set()
    normalized["do"] = walk.steps(raw["do"], "do", scope, 0, 0)
    for name in walk.form_by:
        if name in walk.person_approvers:
            walk.error(
                "form_submitter_approves",
                "trigger.form.by",
                f"{name!r} may submit the form and is also a person approver: a submitter does not approve their own submission",
            )
    walk.check_web_writes()
    if ctx.instance_only:
        from src.workflows import instance_definition

        for path, message in instance_definition.issues(raw):
            walk.error(instance_definition.CODE, path, message)
        from src.workflows.definition_view import spending_steps

        budget = raw.get("budget")
        spenders = spending_steps(raw)
        if spenders and (not isinstance(budget, dict) or budget.get("usd") is None):
            walk.warn(
                "budget_cap_missing",
                "budget.usd",
                f"readiness refuses to activate a workflow whose steps can spend money ({', '.join(spenders[:3])}) "
                "without a dollar cap: add budget.usd",
            )
    if "tests" in raw:
        normalized["tests"] = copy.deepcopy(raw["tests"])
    for tool in walk.used_contracts:
        contract = contract_registry.get_contract(tool)
        if (
            contract is not None
            and contract.credential_source == "owner_connection"
            and walk.bindings.get(contract.provider) == "connection"
        ):
            walk.used_bindings.add(contract.provider)
    for name in sorted(set(walk.bindings) - walk.used_bindings):
        walk.warn("binding_unused", f"bindings.{name}", f"the binding {name!r} is never used")
    result.errors = walk.errors
    result.warnings = walk.warnings
    if walk.errors:
        return result
    result.normalized = normalized
    result.digest = definition_digest(normalized)
    result.contracts = contract_registry.fingerprints_for(walk.used_contracts)
    result.nested = walk.nested
    result.disclosure = _disclosure(walk)
    return result
