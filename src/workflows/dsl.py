from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal, get_args

if TYPE_CHECKING:
    from src.workflows.contracts import ActionContract

DSL_VERSION = 1
SCHEMA_ID = "urn:agnes:workflow:v1"

MAX_DEFINITION_BYTES = 256 * 1024
MAX_STEPS = 200
MAX_CONTROL_DEPTH = 8
MAX_DOCUMENT_DEPTH = 64
MAX_RETRY_ATTEMPTS = 3
MAX_RETRY_BACKOFF_SECONDS = 300
MAX_FORK_BRANCHES = 8
MAX_SWITCH_CASES = 16
MAX_LOOP_ITERATIONS = 20
MAX_LOOP_NESTING = 2
MAX_REWORK_REPEATS = 5
MAX_BINDINGS = 32
MAX_CHECKS = 10
MAX_NESTING_DEPTH = 3
MAX_EXPRESSION_CHARS = 300
MAX_EXPRESSION_DEPTH = 32
MAX_SHORTHAND_DEPTH = 6
MAX_SHORTHAND_PROPERTIES = 50
MIN_SCHEDULE_MINUTES = 15
MIN_AFTER_MINUTES = 1
MAX_SCHEDULE_MINUTES = 366 * 24 * 60
MAX_TIME_LIMIT_MINUTES = 7 * 24 * 60
STEP_TITLE_MAX = 80
MAX_DATA_TABLES = 20
MAX_DATA_COLLECTIONS = 5
MAX_TABLE_ID_CHARS = 128
DEFAULT_STEP_QUERIES = 20
DEFAULT_STEP_ROWS = 5000
MAX_STEP_QUERIES = 200
MAX_STEP_ROWS = 100_000

INTERPOLATION_NOTE = (
    "References: a string input may mix text and references, such as "
    "'Customer count: $count.output.rows.0.0' (agnes.query rows are lists of cell values, so rows.0.0 is the "
    "first cell of the first row and row_count is the number of rows). Inside text each reference is replaced "
    "by its value when the step runs: text and numbers as they are, a missing value as empty text "
    "('Customer count: ' is still sent), an empty list or object as [] or {}, other lists and objects as JSON. "
    "A reference that is the whole value of a field keeps its type and stays null when missing, and a field "
    "that is not text (a list, a number, an object) takes a reference only that way, such as "
    "'$read.output.rows'. Check every output path against the action's output_schema in the contracts. "
    "Destinations are never taken from a step's output: use a fixed value or $bindings.<name>."
)

NAME_PATTERN = r"^[a-z][a-z0-9_]{0,31}$"
WORKFLOW_NAME_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}$"
JIRA_PROJECT_PATTERN = r"^[A-Za-z0-9-]{1,64}/[A-Z][A-Z0-9_]{1,19}/[A-Za-z0-9][A-Za-z0-9 _.()-]{0,59}$"
JIRA_SITE_PATTERN = r"^[a-z0-9][a-z0-9-]{0,62}\.atlassian\.net$"
JIRA_PROJECT_KEY_PATTERN = r"^[A-Z][A-Z0-9_]{1,19}$"
DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"

BINDING_KINDS = (
    "agent",
    "person",
    "role",
    "slack_channel",
    "linear_project",
    "linear_issue",
    "jira_project",
    "email",
    "phone",
    "artifact",
    "collection",
    "connection",
    "web_domain",
)

RUN_VARIABLES = ("previous_success", "id", "trigger_kind", "started_at", "input")
RUN_STARTER = "$run.starter"
ANSWER_NONE = "none"
ANSWER_MODES = ("required", ANSWER_NONE)
ESCALATE_TO_MANAGER = "manager"
ESCALATE_ADD = "add"
ESCALATE_HAND_OVER = "hand_over"
ESCALATE_MODES = (ESCALATE_ADD, ESCALATE_HAND_OVER)
MIN_ESCALATE_HOURS = 1
MAX_ESCALATE_HOURS = 720

STEP_KIND_KEYS = ("agent", "call", "action", "human", "workflow", "by")
CONTROL_KEYS = ("switch", "fork", "for", "rework", "do")
TRIGGER_KINDS = ("manual", "schedule", "webhook", "event", "form")
MAX_TIMEZONE_LENGTH = 64

_STEP_BODY_KEYS = (
    "title",
    "agent",
    "call",
    "action",
    "human",
    "fallback",
    "answer",
    "escalate",
    "workflow",
    "by",
    "switch",
    "fork",
    "for",
    "rework",
    "do",
    "scope",
    "source",
    "task",
    "tools",
    "data",
    "input",
    "output_schema",
    "approval",
    "checks",
    "dedupe_by",
    "as",
    "sandbox",
    "budget",
    "profile",
    "retry",
    "digest",
)


def _string(max_length: int, min_length: int = 1) -> dict[str, Any]:
    return {"type": "string", "minLength": min_length, "maxLength": max_length}


def workflow_json_schema() -> dict[str, Any]:
    step_item = {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 1,
        "propertyNames": {"pattern": NAME_PATTERN},
        "additionalProperties": {"$ref": "#/$defs/step_body"},
    }
    step_list = {"type": "array", "minItems": 1, "maxItems": MAX_STEPS, "items": step_item}
    step_body_properties: dict[str, Any] = {key: {} for key in _STEP_BODY_KEYS}
    step_body_properties.update(
        {
            "title": {"type": "string"},
            "agent": _string(200),
            "call": _string(100),
            "action": _string(100),
            "human": {
                **_string(200),
                "description": f"who answers: $bindings.<person or role>, or {RUN_STARTER} for whoever started the run",
            },
            "answer": {
                "enum": list(ANSWER_MODES),
                "description": f"only on a human step. {ANSWER_NONE}: the step sends the person the task as a message "
                "in their inbox and the run goes on at once, without waiting; such a step has no output_schema and "
                "later steps cannot read an answer from it. Use it to tell or remind someone. Left out or required: "
                "the run waits for the person's answer",
            },
            "escalate": {
                "type": "object",
                "additionalProperties": False,
                "required": ["after_hours", "to"],
                "description": "only on a human step that waits for an answer. When nobody answered after_hours "
                "after the question was opened, it also goes to a second person, once. The question still expires "
                "when it would have, and a test run never escalates",
                "properties": {
                    "after_hours": {
                        "type": "integer",
                        "minimum": MIN_ESCALATE_HOURS,
                        "maximum": MAX_ESCALATE_HOURS,
                        "description": "whole hours without an answer before the question is escalated",
                    },
                    "to": {
                        **_string(200),
                        "description": f"{ESCALATE_TO_MANAGER}: the manager, in the People directory, of whoever "
                        "the question went to; or $bindings.<person or role>",
                    },
                    "mode": {
                        "enum": list(ESCALATE_MODES),
                        "description": f"{ESCALATE_ADD} (the default): the second person may answer too and the "
                        f"first answer counts. {ESCALATE_HAND_OVER}: only the second person may answer from then on",
                    },
                },
            },
            "output_schema": {
                "description": "the fields a step answers with. An agent step always declares them. A human step "
                'that asks for a yes or no declares {approved: bool, "note?": string} and nothing else: the person '
                "then gets Approve and Reject instead of a text field, and later steps read $<step>.output.approved",
            },
            "fallback": {
                **_string(200),
                "description": f"only with human: {RUN_STARTER}: the $bindings.<person or role> who answers when "
                "nobody started the run (a schedule, a webhook or a Jira event); without it the workflow owner",
            },
            "workflow": _string(200),
            "by": _string(300),
            "task": _string(4000),
            "tools": {"type": "array", "maxItems": 20, "items": _string(100)},
            "data": {
                "type": "object",
                "additionalProperties": False,
                "description": "the Agnes data an agent step reads itself: registered tables by id and collections "
                "by binding; the agent writes its own read-only queries against only these",
                "properties": {
                    "tables": {
                        "type": "array",
                        "maxItems": MAX_DATA_TABLES,
                        "uniqueItems": True,
                        "items": _string(MAX_TABLE_ID_CHARS),
                    },
                    "collections": {
                        "type": "array",
                        "maxItems": MAX_DATA_COLLECTIONS,
                        "uniqueItems": True,
                        "items": _string(120),
                    },
                },
            },
            "input": {"type": "object"},
            "checks": {
                "type": "array",
                "maxItems": MAX_CHECKS,
                "items": {
                    "type": "object",
                    "required": ["validate"],
                    "additionalProperties": False,
                    "properties": {"validate": _string(500)},
                },
            },
            "dedupe_by": _string(300),
            "as": _string(200),
            "sandbox": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"network": {"enum": ["none", "inherit"]}},
            },
            "budget": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "usd": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "maximum": 100000,
                        "description": "the most this step may spend; without it a step is bounded at 5 USD, which must fit the workflow budget.usd",
                    },
                    "tokens": {"type": "integer", "minimum": 1},
                    "minutes": {"type": "integer", "minimum": 1},
                    "queries": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_STEP_QUERIES,
                        "description": f"the most queries and searches the agent of a step with data may run; "
                        f"without it {DEFAULT_STEP_QUERIES}",
                    },
                    "rows": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_STEP_ROWS,
                        "description": f"the most rows and search results the agent of a step with data may read "
                        f"in total; without it {DEFAULT_STEP_ROWS}",
                    },
                },
            },
            "profile": {"type": "object"},
            "retry": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "max_attempts": {"type": "integer", "minimum": 1, "maximum": MAX_RETRY_ATTEMPTS},
                    "backoff_seconds": {"type": "integer", "minimum": 0, "maximum": MAX_RETRY_BACKOFF_SECONDS},
                },
            },
            "do": step_list,
            "switch": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_SWITCH_CASES,
                "items": {
                    "type": "object",
                    "minProperties": 1,
                    "additionalProperties": False,
                    "properties": {
                        "when": {"type": ["string", "boolean"], "maxLength": MAX_EXPRESSION_CHARS},
                        "do": step_list,
                        "default": {"oneOf": [{"const": "end"}, step_list]},
                    },
                },
            },
            "fork": {
                "type": "object",
                "minProperties": 2,
                "maxProperties": MAX_FORK_BRANCHES,
                "propertyNames": {"pattern": NAME_PATTERN},
                "additionalProperties": {"$ref": "#/$defs/step_body"},
            },
            "for": {
                "type": "object",
                "additionalProperties": False,
                "oneOf": [{"required": ["in"]}, {"required": ["while"]}],
                "properties": {
                    "max_iterations": {"type": "integer"},
                    "in": _string(300),
                    "while": {"type": ["string", "boolean"], "maxLength": MAX_EXPRESSION_CHARS},
                    "as": {"type": "string", "pattern": NAME_PATTERN},
                    "do": step_list,
                },
            },
            "rework": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "max_repeats": {"type": "integer"},
                    "do": step_list,
                },
            },
            "approval": {"type": ["string", "array"], "items": {"type": "string"}, "minItems": 1, "maxItems": 3},
            "scope": {"enum": ["workflow"]},
            "source": {**_string(100), "pattern": "^(?!agnes:)"},
            "digest": {"type": "string", "pattern": DIGEST_PATTERN},
        }
    )
    binding = {
        "type": "object",
        "minProperties": 1,
        "maxProperties": 2,
        "propertyNames": {"enum": [*BINDING_KINDS, "owner"]},
        "additionalProperties": _string(200),
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": SCHEMA_ID,
        "title": "Agnes workflow definition, DSL version 1",
        "description": INTERPOLATION_NOTE,
        "type": "object",
        "required": ["workflow", "goal", "do"],
        "additionalProperties": False,
        "properties": {
            "dsl": {"const": DSL_VERSION},
            "workflow": {"type": "string", "pattern": WORKFLOW_NAME_PATTERN},
            "version": {"type": "integer", "minimum": 1},
            "owner": _string(200),
            "goal": _string(500),
            "description": _string(2000),
            "trigger": {
                "oneOf": [
                    {"const": "manual"},
                    {
                        "type": "object",
                        "minProperties": 1,
                        "maxProperties": 1,
                        "propertyNames": {"enum": list(TRIGGER_KINDS)},
                        "properties": {
                            "manual": {"type": ["boolean", "object"]},
                            "schedule": _string(100),
                            "webhook": {"const": True},
                            "event": {
                                "type": "object",
                                "required": ["jira", "site", "project"],
                                "additionalProperties": False,
                                "properties": {
                                    "jira": {"const": "issue_created"},
                                    "site": {"type": "string", "pattern": JIRA_SITE_PATTERN},
                                    "project": {"type": "string", "pattern": JIRA_PROJECT_KEY_PATTERN},
                                },
                            },
                            "form": {
                                "type": "object",
                                "required": ["fields"],
                                "additionalProperties": False,
                                "properties": {
                                    "fields": {"type": "object", "minProperties": 1, "maxProperties": 20},
                                    "by": {"type": "array", "maxItems": 20, "items": _string(100)},
                                },
                            },
                        },
                    },
                    {
                        "type": "object",
                        "required": ["schedule", "timezone"],
                        "additionalProperties": False,
                        "properties": {
                            "schedule": _string(100),
                            "timezone": _string(MAX_TIMEZONE_LENGTH),
                        },
                    },
                ]
            },
            "bindings": {
                "type": "object",
                "maxProperties": MAX_BINDINGS,
                "propertyNames": {"pattern": NAME_PATTERN},
                "additionalProperties": binding,
            },
            "consents": {
                "type": "array",
                "maxItems": 20,
                "items": {
                    "type": "object",
                    "required": ["person", "connection", "operations"],
                    "additionalProperties": False,
                    "properties": {
                        "person": _string(200),
                        "connection": _string(100),
                        "operations": {"type": "array", "minItems": 1, "maxItems": 20, "items": _string(50)},
                        "outputs": {"type": "object"},
                        "expires": {"type": ["string", "null"], "maxLength": 40},
                    },
                },
            },
            "budget": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "usd": {"type": "number", "minimum": 0.000001, "maximum": 99999999.999999},
                    "tokens": {"type": "integer", "minimum": 1},
                    "minutes": {"type": "integer", "minimum": 1},
                },
            },
            "watch": {
                "type": "object",
                "additionalProperties": False,
                "properties": {"max_failures": {"type": "integer", "minimum": 1, "maximum": 20}},
            },
            "do": {**step_list, "minItems": 0},
            "tests": {
                "type": "array",
                "maxItems": 50,
                "items": {
                    "type": "object",
                    "required": ["name"],
                    "additionalProperties": False,
                    "properties": {
                        "name": _string(200),
                        "given": {"type": "object"},
                        "expect": {"type": "object"},
                    },
                },
            },
        },
        "$defs": {
            "step_body": {
                "type": "object",
                "minProperties": 1,
                "additionalProperties": False,
                "properties": step_body_properties,
                "if": {"anyOf": [{"required": ["call"]}, {"required": ["action"]}]},
                "then": {"not": {"required": ["checks"]}},
            }
        },
    }


EditorControl = Literal[
    "text",
    "multiline",
    "number",
    "select",
    "toggle",
    "binding",
    "text_with_refs",
    "condition",
    "output_fields",
    "approval",
    "code",
    "trigger",
    "inputs",
    "service_app",
    "service_job",
    "job_params",
    "data_sources",
]
EDITOR_CONTROLS: tuple[str, ...] = get_args(EditorControl)

EditorIcon = Literal[
    "agent",
    "person",
    "action",
    "decision",
    "fork",
    "repeat",
    "rework",
    "linear",
    "slack",
    "jira",
    "artifact",
    "data",
    "connection",
    "web",
    "email",
    "phone",
    "app",
]
EDITOR_ICONS: tuple[str, ...] = get_args(EditorIcon)

_STEP_LIST_OPERATIONS = ("insert", "move", "delete")
_PICKED_CONTROLS = ("select", "binding", "approval")
_TEXT_LIMITS = ("min_length", "max_length", "pattern")

_LIMIT_KEYWORDS = (
    ("minLength", "min_length"),
    ("maxLength", "max_length"),
    ("minimum", "minimum"),
    ("maximum", "maximum"),
    ("minItems", "min_items"),
    ("maxItems", "max_items"),
    ("minProperties", "min_items"),
    ("maxProperties", "max_items"),
    ("pattern", "pattern"),
)


def _schema_at(node: dict[str, Any], key: str) -> dict[str, Any]:
    for segment in key.split("."):
        if segment == "*":
            child = node.get("items", node.get("additionalProperties", {}))
        else:
            options = (node, *node.get("oneOf", ()))
            child = next(
                (o["properties"][segment] for o in options if segment in o.get("properties", {})),
                None,
            )
        if not isinstance(child, dict):
            return {}
        node = child
    return node


def _limits(node: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    limits = {name: node[keyword] for keyword, name in _LIMIT_KEYWORDS if keyword in node}
    if "exclusiveMinimum" in node:
        limits.update(minimum=node["exclusiveMinimum"], exclusive_minimum=True)
    if node.get("type") == "integer":
        limits["integer"] = True
    return {**limits, **(extra or {})}


def _field(
    root: dict[str, Any],
    key: str,
    label: str,
    help_text: str,
    control: EditorControl,
    *,
    required: bool = False,
    limits: dict[str, Any] | None = None,
    binding_kinds: tuple[str, ...] = (),
    options: list[dict[str, str]] | None = None,
    default: float | None = None,
) -> dict[str, Any]:
    field: dict[str, Any] = {
        "key": key,
        "label": label,
        "help": help_text,
        "control": control,
        "required": required,
    }
    found = _limits(_schema_at(root, key), limits)
    if control in _PICKED_CONTROLS:
        found = {name: value for name, value in found.items() if name not in _TEXT_LIMITS}
    if found:
        field["limits"] = found
    if binding_kinds:
        field["binding_kinds"] = list(binding_kinds)
    if options is not None:
        field["options"] = options
    if default is not None:
        field["default"] = default
    return field


def _structure(root: dict[str, Any], key: str, label: str, operations: tuple[str, ...]) -> dict[str, Any]:
    part: dict[str, Any] = {"key": key, "label": label, "operations": list(operations)}
    found = _limits(_schema_at(root, key))
    if found:
        part["limits"] = found
    return part


def _yaml_only(*entries: tuple[str, str]) -> list[dict[str, str]]:
    return [{"key": key, "label": label} for key, label in entries]


def _workflow_part(schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "fields": [
            _field(
                schema,
                "goal",
                "Goal",
                "The one sentence the workflow always heads for.",
                "text",
                required=True,
            ),
            _field(
                schema,
                "description",
                "Description",
                "What the workflow does, for the people who open it. Markdown is allowed.",
                "multiline",
            ),
            _field(
                schema,
                "trigger",
                "How a run starts",
                "By hand, on a schedule (at set times in a time zone, every N hours, or N minutes after the previous "
                "run) or when another system calls its webhook.",
                "trigger",
                options=[
                    {"value": "manual", "label": "By hand"},
                    {"value": "schedule", "label": "On a schedule"},
                    {"value": "webhook", "label": "When another system calls it"},
                ],
            ),
            _field(
                schema,
                "budget.usd",
                "Budget (USD)",
                "The most one run may spend, nested runs included.",
                "number",
            ),
            _field(
                schema,
                "budget.tokens",
                "Token limit",
                "The most tokens one run may use, nested runs included.",
                "number",
            ),
            _field(
                schema,
                "budget.minutes",
                "Time limit (minutes)",
                "How long one run may take. A workflow that starts after the previous run needs one, at most "
                f"{MAX_TIME_LIMIT_MINUTES} ({MAX_TIME_LIMIT_MINUTES // (24 * 60)} days).",
                "number",
            ),
            _field(
                schema,
                "watch.max_failures",
                "Pause after failed runs",
                "How many live runs may fail in a row before the workflow pauses itself; 3 when left empty.",
                "number",
            ),
        ],
        "structure": [
            _structure(schema, "do", "Steps", _STEP_LIST_OPERATIONS),
            _structure(schema, "bindings", "Bindings", ("set_binding", "remove_binding")),
        ],
        "yaml_only": _yaml_only(
            ("workflow", "Name in the YAML"),
            ("trigger.form", "Start from a form"),
            ("trigger.event", "Start on a Jira event"),
            ("consents", "Consents"),
            ("tests", "Tests"),
            ("dsl", "Language version"),
            ("version", "Version number (set by Agnes)"),
            ("owner", "Owner (set by Agnes)"),
        ),
    }


def _kind(
    step: dict[str, Any],
    label: str,
    fields: list[dict[str, Any]],
    structure: list[dict[str, Any]],
    yaml_only: list[dict[str, str]],
) -> dict[str, Any]:
    title = _field(
        step,
        "title",
        "Title",
        "The name people see on the diagram and in runs. The step's name, which other steps refer to, stays as it is.",
        "text",
        limits={"min_length": 1, "max_length": STEP_TITLE_MAX},
    )
    return {
        "label": label,
        "fields": [title, *fields],
        "structure": structure,
        "yaml_only": yaml_only,
    }


_AGENT_DOES = "An agent does a task"
_PERSON_DOES = "A person answers or approves"
_SYSTEM_DOES = "Do something in a connected system"
_FLOW = "Control the flow"

_INSERTABLE: tuple[tuple[str, str, EditorIcon, str], ...] = (
    (
        "agent",
        _AGENT_DOES,
        "agent",
        "An agent works on a task with what you let it read, and answers in the fields you set.",
    ),
    (
        "human",
        _PERSON_DOES,
        "person",
        "Asks one person a question or for a decision and the run waits for the answer; with answer: none it only "
        "sends them a message and the run goes on.",
    ),
    (
        "call",
        _SYSTEM_DOES,
        "action",
        "Reads or changes something in another system, such as posting to Slack or running a query.",
    ),
    ("switch", _FLOW, "decision", "Runs different steps depending on a condition."),
    ("fork", _FLOW, "fork", "Runs two or more branches at the same time."),
    ("for", _FLOW, "repeat", "Runs steps for each item of a list, or while a condition holds."),
    ("rework", _FLOW, "rework", "Starts its steps again when an approval inside it is rejected."),
)


def _unavailable(contract: ActionContract, reason: str) -> dict[str, Any]:
    shown = contract.public()
    return {
        "name": contract.name,
        "label": contract.title,
        "service": shown["service"],
        "service_icon": shown["service_icon"],
        "description": shown["description"],
        "reason": reason,
    }


def editor_catalogue(
    contracts: Iterable[ActionContract] = (),
    unavailable: Iterable[tuple[ActionContract, str]] = (),
    *,
    step_budget_default_usd: float | None = None,
) -> dict[str, Any]:
    from src.workflows.contracts import action_groups, group_label
    from src.workflows.edits import OPERATION_GUIDE, SLOT_GUIDE

    schema = workflow_json_schema()
    step = schema["$defs"]["step_body"]
    offered = [c for c in contracts if c.via == "call"]
    held = list(unavailable)
    groups = action_groups([c.name for c in offered] + [contract.name for contract, _ in held])
    rank = {name: index for index, name in enumerate(n for group in groups for n in group["actions"])}
    reasons = {contract.name: reason for contract, reason in held}
    actions = [
        {"value": c.name, "label": c.title, "group": group_label(c.name)}
        | ({"unavailable": reasons[c.name]} if c.name in reasons else {})
        for c in sorted(offered, key=lambda c: rank.get(c.name, len(rank)))
    ]
    tools = [
        {"value": c.name, "label": c.title, "group": group_label(c.name)}
        for c in offered
        if c.effect == "read" and c.mcp_tool
    ]
    steps_of = _STEP_LIST_OPERATIONS
    kinds = {
        "agent": _kind(
            step,
            "Agent",
            [
                _field(
                    step,
                    "agent",
                    "Agent",
                    "The agent that does this step.",
                    "binding",
                    required=True,
                    binding_kinds=("agent",),
                ),
                _field(
                    step,
                    "task",
                    "Task",
                    "What the agent does in this step; it may use values from earlier steps.",
                    "text_with_refs",
                ),
                _field(
                    step,
                    "tools",
                    "What the agent may use",
                    "The agent only reads with these. To change something, add an action step after this one.",
                    "select",
                    options=tools,
                ),
                _field(
                    step,
                    "data",
                    "Agnes data",
                    "Tables and collections the agent may query and search itself, as the workflow's owner. It reads "
                    "only these, and every query it runs is kept in the run.",
                    "data_sources",
                ),
                _field(
                    step,
                    "budget.queries",
                    "Queries",
                    "The most queries and searches the agent may run in this step.",
                    "number",
                    default=DEFAULT_STEP_QUERIES,
                ),
                _field(
                    step,
                    "budget.rows",
                    "Rows",
                    "The most rows and search results the agent may read in this step, all queries together.",
                    "number",
                    default=DEFAULT_STEP_ROWS,
                ),
                _field(
                    step,
                    "output_schema",
                    "Output fields",
                    "What the agent answers with: flat fields of text, a number, yes or no, a list of text or one of "
                    "a few words.",
                    "output_fields",
                ),
                _field(
                    step,
                    "budget.usd",
                    "Budget for this step",
                    "The most this step may spend. Each answer of its agent is cut to what is left, and the step "
                    "stops when the next answer would cost more. Without it the step may spend 5 USD, which has to "
                    "fit the workflow's budget.",
                    "number",
                    default=step_budget_default_usd,
                ),
            ],
            [],
            _yaml_only(
                ("input", "Input"),
                ("checks", "Checks"),
                ("sandbox", "Network"),
                ("profile", "Profile"),
                ("retry", "Retry"),
                ("budget.tokens", "Token limit"),
                ("budget.minutes", "Time limit"),
            ),
        ),
        "call": _kind(
            step,
            "Action",
            [
                _field(
                    step,
                    "call",
                    "Action",
                    "What the step does, from the actions this Agnes offers.",
                    "select",
                    required=True,
                    options=actions,
                ),
                _field(
                    step,
                    "input",
                    "Inputs",
                    "What the action works with; each input is edited as the action's contract describes it.",
                    "inputs",
                ),
                _field(
                    step,
                    "approval",
                    "Approval",
                    "Who approves before the action runs: nobody, an agent, a person, or one agent and one person. "
                    "An action that writes always needs one chosen.",
                    "approval",
                    binding_kinds=("agent", "person", "role"),
                ),
            ],
            [],
            _yaml_only(
                ("action", "Action (written as action)"),
                ("output_schema", "Output fields"),
                ("dedupe_by", "Send once per key"),
                ("as", "Run as"),
                ("retry", "Retry"),
            ),
        ),
        "human": _kind(
            step,
            "Person step",
            [
                _field(
                    step,
                    "human",
                    "Person",
                    "Who answers: whoever started the run, a person, or a role that is resolved to a person when "
                    "the step runs.",
                    "binding",
                    required=True,
                    binding_kinds=("person", "role"),
                ),
                _field(
                    step,
                    "fallback",
                    "If nobody started the run",
                    "Who answers a run that a schedule, a webhook or a Jira event started; without it the workflow "
                    "owner.",
                    "binding",
                    binding_kinds=("person", "role"),
                ),
                _field(
                    step,
                    "task",
                    "Task",
                    "What the person is asked; it may use values from earlier steps. A line written "
                    "Label: $step.output.field shows as a labelled row, unless the task holds a code block.",
                    "text_with_refs",
                ),
                _field(
                    step,
                    "answer",
                    "Answer",
                    "Whether the run waits for the person. With no answer the person gets the task as a message in "
                    "their inbox and the run goes on at once; such a step keeps no answer fields, checks or "
                    "escalation.",
                    "select",
                    options=[
                        {"value": "required", "label": "The person answers"},
                        {"value": ANSWER_NONE, "label": "No answer, only a message"},
                    ],
                ),
                _field(
                    step,
                    "escalate.after_hours",
                    "Escalate after (hours)",
                    f"Whole hours without an answer, from {MIN_ESCALATE_HOURS} to {MAX_ESCALATE_HOURS}, after which "
                    "the question also goes to a second person, once. Empty means it is never escalated. Escalating "
                    "gives the question no more time: it still expires when it would have.",
                    "number",
                ),
                _field(
                    step,
                    "escalate.to",
                    "Escalate to",
                    "Who gets the question then: the manager of whoever was asked, from the People directory, or a "
                    "person or role this workflow uses.",
                    "binding",
                    binding_kinds=("person", "role"),
                    options=[{"value": ESCALATE_TO_MANAGER, "label": "The manager of whoever was asked"}],
                ),
                _field(
                    step,
                    "escalate.mode",
                    "Who can answer then",
                    "Whether the person asked first can still answer once the question is escalated.",
                    "select",
                    options=[
                        {"value": ESCALATE_ADD, "label": "Both people; the first answer counts"},
                        {"value": ESCALATE_HAND_OVER, "label": "Only the second person"},
                    ],
                ),
                _field(
                    step,
                    "output_schema",
                    "Answer fields",
                    "What the person answers with, as flat fields; without them the answer is one text field. One "
                    "yes-or-no field, with at most one optional text field for a note, shows the person Approve and "
                    "Reject.",
                    "output_fields",
                ),
            ],
            [],
            _yaml_only(("checks", "Checks")),
        ),
        "workflow": _kind(
            step,
            "Nested workflow",
            [],
            [],
            _yaml_only(
                ("workflow", "Workflow"),
                ("digest", "Pinned version"),
                ("input", "Input"),
                ("output_schema", "Output fields"),
                ("checks", "Checks"),
            ),
        ),
        "by": _kind(
            step,
            "Only once",
            [],
            [],
            _yaml_only(("by", "Key"), ("scope", "Scope"), ("source", "Source")),
        ),
        "switch": _kind(
            step,
            "Decision",
            [
                _field(
                    step,
                    "switch.*.when",
                    "Condition",
                    "When this holds, the case's steps run. Cases are checked in order and the first that holds wins.",
                    "condition",
                    required=True,
                ),
            ],
            [
                _structure(step, "switch", "Cases", ("add_case", "remove_case")),
                _structure(step, "switch.*.do", "Steps of a case", steps_of),
                _structure(step, "switch.*.default", "Otherwise", steps_of),
            ],
            [],
        ),
        "fork": _kind(
            step,
            "At the same time",
            [],
            [
                _structure(
                    step,
                    "fork",
                    "Branches",
                    ("add_branch", "remove_branch"),
                )
            ],
            [],
        ),
        "for": _kind(
            step,
            "Repeat",
            [
                _field(
                    step,
                    "for.in",
                    "For each",
                    "The list to go through, as one value from an earlier step such as $people.output.recipients.",
                    "text_with_refs",
                ),
                _field(
                    step,
                    "for.while",
                    "While",
                    "Or repeat while this holds; it is checked before each round.",
                    "condition",
                ),
                _field(
                    step,
                    "for.max_iterations",
                    "At most",
                    f"The most rounds it runs: 1 to {MAX_LOOP_ITERATIONS}, or as many as a list of people to contact may hold.",
                    "number",
                    required=True,
                    limits={"minimum": 1},
                ),
                _field(
                    step,
                    "for.as",
                    "Name of each item",
                    "How the steps inside refer to the current item; item when left empty.",
                    "text",
                ),
            ],
            [_structure(step, "for.do", "Steps to repeat", steps_of)],
            [],
        ),
        "rework": _kind(
            step,
            "Rework block",
            [
                _field(
                    step,
                    "rework.max_repeats",
                    "Repeats at most",
                    f"How many times the block starts again after its approval is rejected: 1 to {MAX_REWORK_REPEATS}.",
                    "number",
                    required=True,
                    limits={"minimum": 1, "maximum": MAX_REWORK_REPEATS},
                ),
            ],
            [_structure(step, "rework.do", "Steps of the block", steps_of)],
            [],
        ),
        "do": _kind(
            step,
            "Group",
            [],
            [_structure(step, "do", "Steps of the group", steps_of)],
            [],
        ),
    }
    insertable = [
        {"kind": kind, "label": kinds[kind]["label"], "category": category, "icon": icon, "description": text}
        for kind, category, icon, text in _INSERTABLE
    ]
    return {
        "workflow": _workflow_part(schema),
        "kinds": kinds,
        "insertable": insertable,
        "action_groups": groups,
        "unavailable_actions": [_unavailable(contract, reason) for contract, reason in held],
        "operations": [dict(op, fields=list(op["fields"])) for op in OPERATION_GUIDE],
        "slot": SLOT_GUIDE,
    }
