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
:data:`_EVALUATION_TIMEOUT_S` and caps its own memory, and a schema that does not
finish, or outgrows the cap, is a verdict, not a stall. An evaluator that itself
fails (cannot start, crashes, or has no room) is not a verdict about the schema at
all: it raises :class:`EvaluatorUnavailable`, and the callers answer with a retryable
service error that keeps the paid answer. It blocks while the child runs, so an
``async`` caller awaits :func:`validate_async`, which keeps those waits on a pool of
its own.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Optional, Tuple

import jsonschema

from app.chat.sources import strip_block, strip_next_actions_block
from src._subprocess_runner import SubprocessJobError, run_subprocess_job

logger = logging.getLogger(__name__)

#: A code fence, opening or closing (```json ... ``` or plain ``` ... ```).
_FENCE = "```"


def _strip_fence(text: str) -> str:
    """Best-effort extraction of the JSON payload from ``text``: if a fenced
    code block is present anywhere, use its contents (the FIRST one wins, which
    is what a single-JSON-value answer wrapped once in a fence looks like);
    otherwise use the whole (stripped) text as-is. Agents commonly wrap JSON
    answers in a ```json fence even when instructed to emit raw JSON only — this
    keeps that common case parseable instead of always failing validation on it.

    An opening fence that is never closed is not a block. Found with two
    ``str.find`` calls, not a ``(.*?)`` regex: that pattern is quadratic on exactly
    that input (an unclosed fence followed by tens of thousands of spaces took
    seconds), the text is the model's and the caller steers it, and ``re`` holds the
    GIL, so a thread does not save the event loop (security playbook section 5).
    """
    text = text or ""
    opening = text.find(_FENCE)
    if opening != -1:
        body_start = opening + len(_FENCE)
        closing = text.find(_FENCE, body_start)
        if closing != -1:
            if text[body_start : body_start + 4].casefold() == "json":
                body_start += 4
            return text[body_start:closing].strip()
    return text.strip()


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
#: real schema takes milliseconds (the child's own start is ~0.06 s); the rest is
#: headroom for a loaded host and for a big answer under ``uniqueItems``, which is
#: quadratic (3,000 objects took 4 s). A backstop against a schema written to run
#: forever, not a tuning knob.
_EVALUATION_TIMEOUT_S = 5

_EVALUATOR_MODULE = "src._schema_eval_worker"

#: How many schemas the API path evaluates at once, one child each: two, the CPUs
#: the app container is given, and the memory a runaway may take is capped per child
#: (``src/_schema_eval_worker.py``). See :func:`validate_async`.
_EVALUATION_WORKERS = 2
_evaluation_pool = ThreadPoolExecutor(max_workers=_EVALUATION_WORKERS, thread_name_prefix="schema-eval")

#: How many times ONE evaluation is attempted when the evaluator itself fails (cannot start, or
#: exits abnormally): a fork that fails once under memory pressure usually works a moment later.
#: A timeout is not retried (the schema ran too long), and neither is a child killed by a signal
#: (out of memory, out of CPU: that is the evaluation, and a retry would do it again).
_EVALUATION_ATTEMPTS = 3
_EVALUATION_RETRY_PAUSE_S = 0.25

#: How many evaluations the API path holds at once, running plus waiting. A burst beyond it is
#: turned away at once (:class:`EvaluatorUnavailable`) instead of queueing without bound: every
#: waiter holds its answer and schema in memory, and the last would wait n/2 times the bound.
_EVALUATION_ADMISSION_LIMIT = 16
_evaluations_held = 0
_evaluations_lock = threading.Lock()


class EvaluatorUnavailable(RuntimeError):
    """The evaluator itself could not do its job: it could not be started, it crashed or
    answered nonsense, or there is no room for another evaluation right now. A SERVER fault.
    It says nothing about the schema or the answer, so it is never a verdict: the turn is
    already paid for, and telling the caller their schema is wrong about an answer that was
    never checked, in a response that is replayed under an ``Idempotency-Key`` and a job
    that is never retried, would be false and permanent. Callers turn this into a retryable
    service error that keeps the answer and its usage (``503 evaluator_unavailable`` on
    ``/responses``, a job that fails under the same code). ``str(exc)`` is the reason, in
    fixed words (never an OS message, which can carry a server path).
    """


def _evaluation_problem(parsed: Any, schema: Any) -> str | None:
    """Why ``parsed`` fails ``schema`` (phrased for the caller), or ``None`` when it
    satisfies it.

    The schema is evaluated by ``src/_schema_eval_worker.py`` in a child process
    under :data:`_EVALUATION_TIMEOUT_S` (see the module docstring). What the child
    says about the SCHEMA and the answer (it matches, it does not, it is not a valid
    schema, it cannot be evaluated, it ran too long or used too much memory) comes
    back as a verdict. What goes wrong with the child ITSELF (it cannot start, it
    exits abnormally after :data:`_EVALUATION_ATTEMPTS` tries, it is killed, it
    answers something nobody wrote) raises :class:`EvaluatorUnavailable`: the schema
    was never evaluated, so there is no verdict to give. It is never a fallback to
    evaluating in this process either: an unbounded evaluation is exactly what is
    being avoided.
    """
    reply: Any = None
    fault = ""
    for attempt in range(_EVALUATION_ATTEMPTS):
        if attempt:
            time.sleep(_EVALUATION_RETRY_PAUSE_S * attempt)
        try:
            reply = run_subprocess_job(
                _EVALUATOR_MODULE,
                {"instance": parsed, "schema": schema},
                timeout_sec=_EVALUATION_TIMEOUT_S,
            )
            break
        except SubprocessJobError as exc:
            if exc.exit_code is None:  # the runner's only exit_code=None failure is the wall-clock timeout
                logger.warning("response_format schema evaluation exceeded %ss and was killed", _EVALUATION_TIMEOUT_S)
                return (
                    "response_format schema could not be evaluated: "
                    f"it did not finish within {_EVALUATION_TIMEOUT_S} seconds"
                )
            logger.warning(
                "response_format schema evaluator failed (attempt %d of %d): %s (stderr tail: %r)",
                attempt + 1,
                _EVALUATION_ATTEMPTS,
                exc,
                exc.stderr[-300:],
            )
            if exc.exit_code < 0:  # killed by a signal: out of memory or CPU, the evaluation itself
                raise EvaluatorUnavailable("the evaluator was killed") from exc
            fault = "the evaluator failed to answer"
        except OSError as exc:
            # Could not start the child (out of processes or memory, a missing interpreter). The
            # message can carry a server path, so callers get fixed words and the log the rest.
            logger.warning(
                "response_format schema evaluator could not be started (attempt %d of %d): %s",
                attempt + 1,
                _EVALUATION_ATTEMPTS,
                exc,
            )
            fault = "the evaluator could not be started"
        except (TypeError, ValueError, RecursionError) as exc:
            # The pair cannot be sent to the child: json.dumps refuses a non-JSON value, or
            # nesting past the recursion limit. That is the schema's doing, and a retry would fail
            # the same way.
            return f"response_format schema could not be evaluated: {str(exc)[:300]}"
    else:
        logger.error("response_format schema evaluator unavailable after %d attempts: %s", _EVALUATION_ATTEMPTS, fault)
        raise EvaluatorUnavailable(fault)

    verdict = reply.get("verdict") if isinstance(reply, dict) else None
    message = str(reply.get("message", "")) if isinstance(reply, dict) else ""
    if verdict == "ok":
        return None
    if verdict == "mismatch":
        return f"answer does not match schema: {message}"
    if verdict == "schema":
        return f"response_format schema is invalid: {message}"
    if verdict == "unevaluable":  # in practice a `$ref` that resolves to nothing or leaves the schema
        return f"response_format schema could not be evaluated: {message or 'unknown reason'}"
    logger.error("response_format schema evaluator gave an unrecognised reply: %r", str(reply)[:200])
    raise EvaluatorUnavailable("the evaluator gave a reply this server does not understand")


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

    The schema is evaluated out of process, under a wall-clock bound and a memory cap
    (module docstring): a hostile schema costs one child at most
    :data:`_EVALUATION_TIMEOUT_S` seconds (and the runner's kill grace, normally
    nothing). The call blocks that long, which is why an ``async`` caller uses
    :func:`validate_async`.

    Raises :class:`EvaluatorUnavailable` when the evaluator ITSELF failed. That is not
    a verdict, and returning one would tell the caller their schema is wrong about a
    paid answer that was never checked.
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


async def validate_async(answer: str, response_format: dict | None) -> tuple[bool, Any, str | None]:
    """:func:`validate` for a caller on the event loop.

    It runs on a small pool of its own (:data:`_EVALUATION_WORKERS`), never on the loop
    and never on the loop's default executor: that one is shared with ``/api/health`` and
    the LLM broker, and a caller who parks every thread of it behind hostile schemas
    would take those down with it. The pool is also what caps how many children the API
    path runs at once (the worker path calls :func:`validate` directly, under its lane's
    own concurrency). A request that asks for no schema is passed straight through (the
    same condition as :func:`validate`) so it never queues behind one that does; two that
    do queue behind each other once two are running. What is held, running plus waiting,
    is capped at :data:`_EVALUATION_ADMISSION_LIMIT`: a burst beyond it raises
    :class:`EvaluatorUnavailable` at once, so a flood of slow schemas delays structured
    output by a bounded amount, holds a bounded amount of memory, and nothing else.
    The caller's context variables travel with the call, as with ``asyncio.to_thread``.
    """
    if not response_format or response_format.get("type") != "json_schema":
        return True, None, None
    global _evaluations_held
    with _evaluations_lock:
        if _evaluations_held >= _EVALUATION_ADMISSION_LIMIT:
            raise EvaluatorUnavailable("too many evaluations are waiting")
        _evaluations_held += 1
    try:
        future = _evaluation_pool.submit(contextvars.copy_context().run, validate, answer, response_format)
    except RuntimeError as exc:  # the pool refuses work once the interpreter is shutting down
        _release_evaluation_slot(None)
        raise EvaluatorUnavailable("the evaluator is shutting down") from exc
    # The slot is freed when the evaluation ENDS, not when the awaiting request gives up: a
    # cancelled request leaves its child running, and that child still occupies the pool.
    future.add_done_callback(_release_evaluation_slot)
    return await asyncio.wrap_future(future)


def _release_evaluation_slot(_future: Any) -> None:
    global _evaluations_held
    with _evaluations_lock:
        _evaluations_held -= 1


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

#: Refused for a scheduled schema, wherever it appears. Draft 3's ``extends``, ``disallow`` and
#: schema-valued ``type`` hold subschemas that :func:`_schema_problem` does not read, so a regex or
#: a reference could sit in one unseen. jsonschema re-selects the dialect for EVERY subschema from
#: its own ``$schema``, so a draft-3 node can hide under a schema that is not draft 3 itself. Draft 3
#: is long obsolete; refusing it is cheaper than reading it.
_DRAFT3_PROBLEM = (
    "declares JSON Schema draft 3, which a scheduled schema may not "
    "(its extends, disallow and type hold schemas this check does not read)"
)


def _selects_draft3(schema: dict[str, Any]) -> bool:
    """Whether jsonschema will evaluate THIS (sub)schema as draft 3: its own ``$schema`` says
    so. It asks jsonschema which dialect a ``$schema`` names, so the answer cannot drift from
    what evaluation does (an unknown or missing one falls to the default, which is not draft 3)."""
    return (
        isinstance(schema.get("$schema"), str)
        and jsonschema.validators.validator_for(schema, default=jsonschema.Draft202012Validator)
        is jsonschema.Draft3Validator
    )


def _schema_problem(schema: Any) -> Optional[str]:
    """The first thing in the (sub)schema ``schema`` that a scheduled schema may
    not carry — a reference keyword, a regex, or a draft-3 dialect — or ``None``.
    Each only bites when an answer reaches it, after the turn was paid for, on
    every tick. Descends only through the keywords that hold subschemas, so
    property names and annotation or extension data are never mistaken for
    keywords."""
    if not isinstance(schema, dict):
        return None
    if _selects_draft3(schema):
        return _DRAFT3_PROBLEM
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
    repeating it in every prompt is itself the cost. A schema that declares draft 3, at
    any depth, is refused as well: its ``extends``, ``disallow`` and ``type`` hold
    subschemas the walk above does not read, so a regex or a reference could sit in one
    unseen, and jsonschema re-selects the dialect for every subschema from its own
    ``$schema``.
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
