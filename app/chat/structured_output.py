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

**The schema is the caller's, so it is never evaluated in this process.**
jsonschema applies a schema's ``pattern`` regexes with Python's ``re`` — which
holds the GIL for a whole match, so a worker thread does not help — follows its
``$ref`` chains, and fans out over ``anyOf``: a schema of a couple of kilobytes
keeps a core busy for hours, and both callers of :func:`validate` sit on the event loop
or on a job worker. :func:`validate` therefore hands the parsed answer and the
schema to ``src/_schema_eval_worker.py`` in a child process that is killed after
:data:`_EVALUATION_TIMEOUT_S`, and a schema that does not finish is a verdict, not
a stall. It blocks while the child runs, so an ``async`` caller awaits it through
``asyncio.to_thread``.
"""

from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Optional, Tuple

import jsonschema

from app.chat.sources import strip_block, strip_next_actions_block
from src._subprocess_runner import SubprocessJobError, run_subprocess_job

logger = logging.getLogger(__name__)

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


#: An answer nested deeper than this is refused. Real structured answers are a
#: handful of levels deep. A deeper one parses on some interpreters and raises
#: RecursionError on others (3.12 gives up at a few thousand levels, 3.13 goes
#: further), and either way ``json.dumps`` — which the response and the run's
#: outcome both go through — has a recursion limit of its own.
_MAX_ANSWER_DEPTH = 100


def _too_deep(value: Any) -> bool:
    """Whether ``value`` nests containers deeper than :data:`_MAX_ANSWER_DEPTH`.
    Iterative on purpose: the point is to not recurse on hostile input."""
    stack = [(value, 1)]
    while stack:
        node, depth = stack.pop()
        if isinstance(node, dict):
            children = node.values()
        elif isinstance(node, list):
            children = node
        else:
            continue
        if depth > _MAX_ANSWER_DEPTH:
            return True
        stack.extend((child, depth + 1) for child in children)
    return False


def _loads(text: str) -> Any:
    """``json.loads`` that refuses ``NaN`` / ``Infinity`` / ``-Infinity`` and numbers
    that overflow to them (``1e999``). Python
    accepts them, but they are not JSON: a parsed value carrying one cannot be
    stored in a JSON column (Postgres rejects it), so an answer that contains one
    is not valid JSON as far as anything downstream is concerned."""

    def _refuse(constant: str) -> Any:
        raise ValueError(f"the constant {constant} is not valid JSON")

    def _finite(number: str) -> float:
        # `1e999` is spelled like a number but overflows to infinity — the same
        # unstorable value by another route.
        value = float(number)
        if not math.isfinite(value):
            raise ValueError(f"the number {number} does not fit a JSON number")
        return value

    return json.loads(text, parse_constant=_refuse, parse_float=_finite)


#: How long ONE schema may take to be evaluated against ONE answer, in seconds. A
#: real schema takes milliseconds; the rest is the child's own start (~0.1 s) and
#: headroom for a loaded host. A backstop against a schema written to run forever,
#: not a tuning knob.
_EVALUATION_TIMEOUT_S = 10

_EVALUATOR_MODULE = "src._schema_eval_worker"


def _evaluation_problem(parsed: Any, schema: Any) -> str | None:
    """Why ``parsed`` fails ``schema`` (phrased for the caller), or ``None`` when it
    satisfies it.

    The schema is evaluated by ``src/_schema_eval_worker.py`` in a child process
    under :data:`_EVALUATION_TIMEOUT_S` (see the module docstring). Every way the
    child can fail — time out, crash, not start — comes back as a verdict, never as
    an exception and never as a fallback to evaluating in this process: the run is
    already paid for, so the caller keeps its answer and usage alongside the
    failure, and an unbounded evaluation is exactly what is being avoided.
    """
    try:
        result = run_subprocess_job(
            _EVALUATOR_MODULE,
            {"instance": parsed, "schema": schema},
            timeout_sec=_EVALUATION_TIMEOUT_S,
        )
    except SubprocessJobError as exc:
        if exc.exit_code is None:  # the runner's only exit_code=None failure is the wall-clock timeout
            logger.warning("response_format schema evaluation exceeded %ss and was killed", _EVALUATION_TIMEOUT_S)
            return (
                "response_format schema could not be evaluated: "
                f"it did not finish within {_EVALUATION_TIMEOUT_S} seconds"
            )
        logger.warning("response_format schema evaluator failed: %s (stderr tail: %r)", exc, exc.stderr[-300:])
        return "response_format schema could not be evaluated: the evaluator failed"
    except (OSError, TypeError, ValueError, RecursionError) as exc:
        # The child could not be started (OSError), or the pair cannot be sent to it
        # (json.dumps refuses a non-JSON value, or nesting past the recursion limit).
        return f"response_format schema could not be evaluated: {str(exc)[:300]}"

    verdict = result.get("verdict") if isinstance(result, dict) else None
    message = str(result.get("message", "")) if isinstance(result, dict) else ""
    if verdict == "ok":
        return None
    if verdict == "mismatch":
        return f"answer does not match schema: {message}"
    if verdict == "schema":
        return f"response_format schema is invalid: {message}"
    # "unevaluable" — in practice a `$ref` that resolves to nothing or leaves the
    # schema — and any reply this code does not know: fail closed, as a verdict.
    return f"response_format schema could not be evaluated: {message or 'unrecognised evaluator reply'}"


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

    The schema is evaluated out of process and under a wall-clock bound (module
    docstring), so a call returns within :data:`_EVALUATION_TIMEOUT_S` however
    hostile the schema — and blocks for as long as the child runs, which is why an
    ``async`` caller runs it in a thread.
    """
    if not response_format or response_format.get("type") != "json_schema":
        return True, None, None

    schema = response_format.get("schema") or {}
    answer = strip_next_actions_block(strip_block(answer or ""))

    try:
        parsed = _loads((answer or "").strip())
    except (ValueError, RecursionError):
        candidate = _strip_fence(answer)
        try:
            parsed = _loads(candidate)
        except (ValueError, RecursionError) as exc:
            return False, None, f"answer is not valid JSON: {exc}"

    if _too_deep(parsed):
        return False, None, f"answer is not valid JSON: nested deeper than {_MAX_ANSWER_DEPTH} levels"

    # A schema jsonschema cannot evaluate at all (in practice an unresolvable
    # `$ref`) is the SCHEMA's fault, not the answer's, and has to come back as a
    # verdict: letting it escape fails the whole job with a bare traceback after
    # the turn was already paid for.
    problem = _evaluation_problem(parsed, schema)
    if problem is not None:
        return False, None, problem

    return True, parsed, None


#: Keywords that make a schema depend on a lookup which can fail — jsonschema
#: only performs it when an answer reaches the reference, i.e. after the turn.
_REFERENCE_KEYWORDS = ("$ref", "$dynamicRef", "$recursiveRef")

#: Keywords that apply a caller-supplied regex to the model's answer. A regex
#: cannot be proven linear-time, and ``^(a+)+$`` against a near-match only ends
#: when :func:`validate` cuts it off at :data:`_EVALUATION_TIMEOUT_S` — a paid turn
#: spent on a timed-out verdict at every tick (security playbook section 5).
_REGEX_KEYWORDS = ("pattern", "patternProperties")

#: The ONLY keywords whose value holds subschemas. jsonschema ignores every
#: other keyword, so their values — extension keywords, annotations, ``enum`` /
#: ``const`` / ``default`` / ``examples`` data — are opaque: a literal
#: ``{"$ref": ...}`` inside one is neither evaluated nor a reference.
_SUBSCHEMA_KEYWORDS = frozenset(  # ONE subschema (draft-07 ``items`` may be a list of them)
    {
        "items",
        "additionalItems",
        "additionalProperties",
        "unevaluatedItems",
        "unevaluatedProperties",
        "not",
        "if",
        "then",
        "else",
        "contains",
        "propertyNames",
        "contentSchema",
    }
)
_SUBSCHEMA_LIST_KEYWORDS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
#: Map NAMES to subschemas. The names are the caller's own — a property may well
#: be called ``default``, ``pattern`` or ``$ref`` — so they are never keywords.
_SUBSCHEMA_MAP_KEYWORDS = frozenset(
    {"properties", "patternProperties", "$defs", "definitions", "dependentSchemas", "dependencies"}
)

#: A schema is repeated in the prompt of every tick and stored in every job
#: payload, so an oversized one is itself a recurring cost.
_MAX_SCHEDULED_SCHEMA_CHARS = 20_000


def _schema_problem(schema: Any) -> Optional[str]:
    """The first thing in the (sub)schema ``schema`` that a scheduled schema may
    not carry — a reference keyword, or a regex — or ``None``. Each only bites
    when an answer reaches it, after the turn was paid for, on every tick.
    Descends only through the keywords that hold subschemas, so property names
    and annotation or extension data are never mistaken for keywords."""
    if not isinstance(schema, dict):
        return None
    for keyword in _REFERENCE_KEYWORDS:
        if isinstance(schema.get(keyword), str):
            return f"uses {keyword}, which a scheduled schema may not (inline the definition instead)"
    for keyword in _REGEX_KEYWORDS:
        if keyword in schema:
            return (
                f"uses {keyword}, which a scheduled schema may not "
                "(a regex is applied to every answer and cannot be proven linear-time)"
            )
    children: list[Any] = []
    for keyword, value in schema.items():
        if keyword in _SUBSCHEMA_KEYWORDS:
            children.extend(value if isinstance(value, list) else [value])
        elif keyword in _SUBSCHEMA_LIST_KEYWORDS and isinstance(value, list):
            children.extend(value)
        elif keyword in _SUBSCHEMA_MAP_KEYWORDS and isinstance(value, dict):
            children.extend(value.values())
    for child in children:
        problem = _schema_problem(child)
        if problem is not None:
            return problem
    return None


def response_format_error(response_format: Optional[dict]) -> Optional[str]:
    """Why ``response_format`` cannot be honoured, or ``None`` when it can.

    :func:`validate` is deliberately lenient: anything but a ``json_schema``
    request passes straight through, and a broken schema only surfaces AFTER
    the turn has run and been paid for. That is fine for a one-off call, whose
    caller sees the failure at once; it is not for a request stored to fire
    unattended on a cadence (an agent schedule), where the same mistake would
    spend a turn on every tick. Such callers check the format here, when it is
    saved. ``None`` means no structured output was requested, which is fine.

    Beyond the shape and the JSON Schema itself, three more things are refused
    because each only bites when an answer reaches it — after the turn was paid
    for, on every tick: a reference (``$ref`` and its dynamic/recursive kin —
    checking one soundly means re-implementing JSON Schema's own resolution,
    and a scheduled schema is small enough to inline), a regex
    (``pattern``/``patternProperties``: applied to the model's answer on every
    tick it cannot be proven linear-time, and one pathological pattern against
    a near-match ends only when :func:`validate` cuts the evaluation off — a paid
    turn spent on a timed-out verdict at every tick), and a schema so large that
    repeating it in every prompt is itself the cost.
    """
    if response_format is None:
        return None
    if response_format.get("type") != "json_schema":
        return 'response_format.type must be "json_schema"'
    schema = response_format.get("schema")
    if not isinstance(schema, dict):
        return "response_format.schema must be a JSON Schema object"
    try:
        size = len(json.dumps(schema))
        if size > _MAX_SCHEDULED_SCHEMA_CHARS:
            return (
                f"response_format.schema is too large for a scheduled run ({size} characters serialised; "
                f"the limit is {_MAX_SCHEDULED_SCHEMA_CHARS})"
            )
        # The same class jsonschema.validate() picks for this schema, so this
        # accepts exactly what validate() can later enforce.
        jsonschema.validators.validator_for(schema).check_schema(schema)
        problem = _schema_problem(schema)
    except jsonschema.SchemaError as exc:
        return f"response_format.schema is not a valid JSON Schema: {exc.message}"
    except RecursionError:
        return "response_format.schema is nested too deeply"
    if problem is not None:
        return f"response_format.schema {problem}"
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
