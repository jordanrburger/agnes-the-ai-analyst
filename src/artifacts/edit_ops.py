from __future__ import annotations

import json
from typing import Any

MAX_OPS = 50
EITHER = ("old", "span")
FIELDS: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "replace_text": (frozenset({"new"}), frozenset(EITHER)),
    "set_text": (frozenset({"block_id", "text"}), frozenset()),
    "insert_block": (frozenset({"html"}), frozenset({"after", "before"})),
    "delete_block": (frozenset({"block_id"}), frozenset()),
    "set_block": (frozenset({"block_id", "html"}), frozenset()),
    "set_data": (frozenset({"dataset", "json_pointer", "value"}), frozenset()),
    "put_data": (frozenset({"dataset", "json"}), frozenset()),
    "patch_part": (frozenset({"part", "old", "new"}), frozenset()),
}
SUPPORTED_OPS = tuple(FIELDS)
COMPOSED_ONLY = frozenset(SUPPORTED_OPS) - {"replace_text"}
EXAMPLES: dict[str, dict[str, Any]] = {
    "replace_text": {"op": "replace_text", "old": "EMEA grew 4%", "new": "EMEA grew 6%"},
    "set_text": {"op": "set_text", "block_id": "b3", "text": "Q3 revenue: $4.3M"},
    "insert_block": {"op": "insert_block", "html": "<p>Next steps</p>", "after": "b3"},
    "delete_block": {"op": "delete_block", "block_id": "b5"},
    "set_block": {"op": "set_block", "block_id": "b3", "html": '<p class="lead">New lead</p>'},
    "set_data": {"op": "set_data", "dataset": "phases", "json_pointer": "/1/weeks", "value": 5},
    "put_data": {"op": "put_data", "dataset": "phases", "json": [{"name": "Pilot", "weeks": 6}]},
    "patch_part": {"op": "patch_part", "part": "design", "old": "gap:1rem", "new": "gap:2rem"},
}
SPAN_EXAMPLE = {"op": "replace_text", "span": "s14_3f2a9c0d1b7e", "new": "Q3 revenue: $4.3M"}
_BLOCK_ID = {"type": "string", "description": "A block id from artifact_outline, such as b3"}
_PROPERTIES: dict[str, dict[str, dict[str, Any]]] = {
    "replace_text": {
        "old": {"type": "string", "description": "The text exactly as a reader sees it; it must occur once"},
        "span": {"type": "string", "description": "A span id from artifact_outline of from_version"},
        "new": {"type": "string", "description": "Plain text that replaces it"},
    },
    "set_text": {"block_id": _BLOCK_ID, "text": {"type": "string", "description": "The block's new plain text"}},
    "insert_block": {
        "html": {"type": "string", "description": "The new block or blocks as tagged HTML"},
        "after": _BLOCK_ID,
        "before": _BLOCK_ID,
    },
    "delete_block": {"block_id": _BLOCK_ID},
    "set_block": {"block_id": _BLOCK_ID, "html": {"type": "string", "description": "The replacement block as HTML"}},
    "set_data": {
        "dataset": {"type": "string", "description": "A dataset name from artifact_outline"},
        "json_pointer": {"type": "string", "description": "A JSON pointer such as /1/weeks; /- appends to a list"},
        "value": {"description": "Any JSON value"},
    },
    "put_data": {
        "dataset": {"type": "string", "description": "A dataset name"},
        "json": {"description": "The whole dataset as JSON; null removes it"},
    },
    "patch_part": {
        "part": {"type": "string", "enum": ["design", "behaviour"]},
        "old": {"type": "string", "description": "CSS or script text that occurs once in the part"},
        "new": {"type": "string", "description": "The text that replaces it"},
    },
}
_SUMMARIES = {
    "replace_text": "Replace text a reader sees; give exactly one of old or span",
    "set_text": "Composed versions only: set the text of one block",
    "insert_block": "Composed versions only: add blocks after or before a block, or at the end",
    "delete_block": "Composed versions only: remove one block",
    "set_block": "Composed versions only: replace one block",
    "set_data": "Composed versions only: set one value inside a dataset",
    "put_data": "Composed versions only: replace or remove a whole dataset",
    "patch_part": "Composed versions only: replace CSS or script text that occurs once",
}


def accepted(op: str) -> str:
    required, optional = FIELDS[op]
    if op == "replace_text":
        return "replace_text takes op, new and exactly one of old or span"
    words = ["op", *sorted(required)]
    text = f"{op} takes {', '.join(words)}"
    if optional:
        text += f", and optionally {' or '.join(sorted(optional))}"
    return text


def example(op: str) -> str:
    return json.dumps(EXAMPLES[op], ensure_ascii=False)


def error_extra(index: int, op: str) -> dict[str, Any]:
    required, optional = FIELDS[op]
    return {
        "operation": index,
        "op": op,
        "required_fields": ["op", *sorted(required)],
        "optional_fields": sorted(optional),
        "example": EXAMPLES[op],
    }


def _branch(op: str, required: list[str], example_op: dict[str, Any]) -> dict[str, Any]:
    properties = {"op": {"const": op}}
    if op == "replace_text":
        chosen = "old" if "old" in example_op else "span"
        properties.update({chosen: _PROPERTIES[op][chosen], "new": _PROPERTIES[op]["new"]})
    else:
        properties.update(_PROPERTIES[op])
    return {
        "type": "object",
        "title": op,
        "description": _SUMMARIES[op],
        "properties": properties,
        "required": ["op", *required],
        "additionalProperties": False,
        "examples": [example_op],
    }


def ops_schema() -> dict[str, Any]:
    branches = [
        _branch("replace_text", ["old", "new"], EXAMPLES["replace_text"]),
        _branch("replace_text", ["span", "new"], SPAN_EXAMPLE),
    ]
    branches += [_branch(op, sorted(FIELDS[op][0]), EXAMPLES[op]) for op in SUPPORTED_OPS if op != "replace_text"]
    return {
        "type": "array",
        "maxItems": MAX_OPS,
        "description": "Edit operations, applied in order. Each item is one of the listed operations.",
        "items": {"anyOf": branches},
    }


def take_schema() -> dict[str, Any]:
    number = {"type": "integer", "minimum": 1}
    return {
        "anyOf": [
            {
                "type": "object",
                "properties": {"design": number, "behaviour": number},
                "additionalProperties": False,
                "minProperties": 1,
                "description": 'Composed versions only: copy parts from these versions, such as {"design": 30}',
            },
            {"type": "null"},
        ],
    }
