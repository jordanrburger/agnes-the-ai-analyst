"""Structured JSON output — `response_format: {"type": "json_schema", ...}`
(V1b Task 7, `docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api
-design.md` §3).

**V2 note (not implemented here):** this is prompt-steering +
post-validation, NOT constrained decoding. There is no
`send_user_message(response_format=...)` param on the chat runtime (see
`app/chat/manager.py`) that would push the schema into the model's sampler —
:func:`schema_directive` is appended to the plain-text prompt as an
instruction, and the model is free to ignore it. :func:`validate` is the
only enforcement: it runs AFTER the turn completes, parses the collected
`answer` as JSON (tolerating a fenced ```json block, since agents commonly
wrap structured output that way even when told not to), and checks it
against the JSON Schema. A future version with real constrained decoding
(grammar-based sampling at the provider/runtime level) would let
:func:`validate` degrade to a pure sanity check instead of the sole gate.

Callers (`app/api/agent_runtime.py`'s `/responses`, `app/worker/kinds.py`'s
`_run_agent_response`) are responsible for: appending
:func:`schema_directive`'s output to the prompt before the run, and calling
:func:`validate` on the resulting `answer` afterward.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional, Tuple
from urllib.parse import unquote

import jsonschema

from app.chat.sources import strip_block, strip_next_actions_block

#: Matches a fenced code block anywhere in the text (```json ... ``` or
#: plain ``` ... ```) — greedy-minimal so the FIRST fenced block wins, which
#: is what a single-JSON-value answer wrapped once in a fence looks like.
_FENCE_RE = re.compile(r"```(?:json)?\s*\n?(.*?)```", re.DOTALL | re.IGNORECASE)


def _strip_fence(text: str) -> str:
    """Best-effort extraction of the JSON payload from ``text``: if a fenced
    code block is present anywhere, use its contents; otherwise use the
    whole (stripped) text as-is. Agents commonly wrap JSON answers in a
    ```json fence even when instructed to emit raw JSON only — this keeps
    that common case parseable instead of always failing validation on it.
    """
    match = _FENCE_RE.search(text or "")
    if match:
        return match.group(1).strip()
    return (text or "").strip()


def validate(answer: str, response_format: Optional[dict]) -> Tuple[bool, Any, Optional[str]]:
    """Validate ``answer`` against ``response_format``.

    ``response_format`` other than ``{"type": "json_schema", "schema": {...}}``
    (including ``None``) is a no-op pass-through: ``(True, None, None)`` —
    there is nothing to enforce, so the caller's normal (unvalidated) answer
    handling applies unchanged.

    For ``{"type": "json_schema", ...}``: parses ``answer`` as JSON
    (tolerating a fenced ```json block, see :func:`_strip_fence`) and
    validates the result against ``response_format["schema"]`` via
    ``jsonschema``. Returns ``(True, parsed_object, None)`` on success,
    ``(False, None, error_message)`` on either a JSON parse failure or a
    schema violation.

    The raw (un-stripped) answer is tried first, and ``_strip_fence`` is only
    used as a fallback when that fails. Otherwise a valid, unfenced JSON
    answer whose string content happens to contain an embedded ``` fenced
    snippet (e.g. a schema field holding example code) would have
    ``_strip_fence`` mangle it into the substring between the embedded
    fences instead of parsing the whole answer as-is.

    The two wire-format trailers come off FIRST, before either attempt. The
    sandbox system prompt asks every reply to end with a ``next_actions``
    fence (and the workspace prompt asks for ``sources``); those exist for
    the chat UI, and a caller who asked for JSON did not ask for them. Left
    on, they are worse than noise here: the raw parse fails on the trailing
    fence, and ``_strip_fence`` then returns the TRAILER's body rather than
    the JSON, so a perfectly good structured answer is reported as "not
    valid JSON". The prompt also tells the model to skip the trailer for a
    machine-readable reply — this is the half that does not depend on the
    model having listened.
    """
    if not response_format or response_format.get("type") != "json_schema":
        return True, None, None

    schema = response_format.get("schema") or {}
    answer = strip_next_actions_block(strip_block(answer or ""))

    try:
        parsed = json.loads((answer or "").strip())
    except json.JSONDecodeError:
        candidate = _strip_fence(answer)
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError as exc:
            return False, None, f"answer is not valid JSON: {exc}"

    try:
        jsonschema.validate(parsed, schema)
    except jsonschema.ValidationError as exc:
        return False, None, f"answer does not match schema: {exc.message}"
    except jsonschema.SchemaError as exc:
        return False, None, f"response_format schema is invalid: {exc.message}"
    except Exception as exc:
        # jsonschema could not evaluate the schema at all — in practice an
        # unresolvable `$ref`, which it reports with its own wrapped
        # referencing error. That is the SCHEMA's fault, not the answer's, and
        # it has to come back as a verdict: letting it escape fails the whole
        # job with a bare traceback after the turn was already paid for.
        return False, None, f"response_format schema could not be evaluated: {str(exc)[:300]}"

    return True, parsed, None


#: Keywords whose value is DATA (an instance), not a subschema: a literal
#: ``{"$ref": ...}`` inside one is not a reference.
_DATA_KEYWORDS = frozenset({"enum", "const", "default", "examples"})


def _collect_refs(node: Any, refs: list[str], anchors: set[str]) -> None:
    """Gather every ``$ref`` (and every declared ``$anchor``) under ``node``."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in _DATA_KEYWORDS:
                continue
            if key == "$ref" and isinstance(value, str):
                refs.append(value)
            elif key == "$anchor" and isinstance(value, str):
                anchors.add(value)
            else:
                _collect_refs(value, refs, anchors)
    elif isinstance(node, list):
        for item in node:
            _collect_refs(item, refs, anchors)


def _ref_resolves_locally(root: dict, ref: str, anchors: set[str]) -> bool:
    """Whether ``ref`` points at something INSIDE ``root``: ``#``, a ``#/...``
    JSON Pointer that exists, or ``#name`` for a declared ``$anchor``. Anything
    else — a URL, a relative file — names a document this schema cannot
    supply, and jsonschema will not fetch it."""
    if ref == "#":
        return True
    if not ref.startswith("#/"):
        return ref.startswith("#") and ref[1:] in anchors
    node: Any = root
    for token in ref[2:].split("/"):
        token = unquote(token).replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and token in node:
            node = node[token]
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            node = node[int(token)]
        else:
            return False
    return True


def response_format_error(response_format: Optional[dict]) -> Optional[str]:
    """Why ``response_format`` cannot be honoured, or ``None`` when it can.

    :func:`validate` is deliberately lenient: anything but a ``json_schema``
    request passes straight through, and a broken schema only surfaces AFTER
    the turn has run and been paid for. That is fine for a one-off call, whose
    caller sees the failure at once; it is not for a request stored to fire
    unattended on a cadence (an agent schedule), where the same mistake would
    spend a turn on every tick. Such callers check the format here, when it is
    saved. ``None`` means no structured output was requested, which is fine.

    Beyond the shape and the JSON Schema itself, every ``$ref`` has to resolve
    INSIDE the schema (a local ``#/...`` pointer or a declared ``$anchor``):
    ``check_schema`` verifies syntax only and never looks a reference up, so a
    dangling one would otherwise fail every scheduled run at validation time.
    """
    if response_format is None:
        return None
    if response_format.get("type") != "json_schema":
        return 'response_format.type must be "json_schema"'
    schema = response_format.get("schema")
    if not isinstance(schema, dict):
        return "response_format.schema must be a JSON Schema object"
    try:
        # The same class jsonschema.validate() picks for this schema, so this
        # accepts exactly what validate() can later enforce.
        jsonschema.validators.validator_for(schema).check_schema(schema)
        refs: list[str] = []
        anchors: set[str] = set()
        _collect_refs(schema, refs, anchors)
    except jsonschema.SchemaError as exc:
        return f"response_format.schema is not a valid JSON Schema: {exc.message}"
    except RecursionError:
        return "response_format.schema is nested too deeply"
    for ref in refs:
        if not _ref_resolves_locally(schema, ref, anchors):
            return (
                "response_format.schema has a $ref that does not resolve inside the schema "
                f"(only local '#/...' references are supported): {ref[:200]}"
            )
    return None


def schema_directive(response_format: dict) -> str:
    """Build the prompt-steering directive appended to the caller's input
    when ``response_format`` is a ``json_schema`` request — see the module
    docstring's V2 note for why this is steering, not enforcement."""
    schema = response_format.get("schema") or {}
    return (
        "Respond ONLY with a single JSON value that matches the JSON Schema below. "
        "Do not include any explanation, markdown code fences, or any text before or "
        "after the JSON — the entire response must be valid, schema-conforming JSON "
        "on its own.\n\nJSON Schema:\n" + json.dumps(schema, indent=2)
    )
