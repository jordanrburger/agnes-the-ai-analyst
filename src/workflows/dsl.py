from __future__ import annotations

from typing import Any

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

STEP_KIND_KEYS = ("agent", "call", "action", "human", "workflow", "by")
CONTROL_KEYS = ("switch", "fork", "for", "rework", "do")

_STEP_BODY_KEYS = (
    "title",
    "agent",
    "call",
    "action",
    "human",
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
            "human": _string(200),
            "workflow": _string(200),
            "by": _string(300),
            "task": _string(4000),
            "tools": {"type": "array", "maxItems": 20, "items": _string(100)},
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
                        "propertyNames": {"enum": ["manual", "schedule", "webhook", "event", "form"]},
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
            "do": step_list,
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
