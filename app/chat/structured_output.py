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
`answer` as JSON, and checks it against the JSON Schema. It tolerates a fenced
```json block (agents commonly wrap structured output that way even when told
not to) and prose before the JSON: the answer of a tool-using turn is ALL the
text the turn produced, so the sentence a model writes before its first tool
call arrives glued to the JSON it ends with. A future version with real
constrained decoding (grammar-based sampling at the provider/runtime level)
would let :func:`validate` degrade to a pure sanity check instead of the sole
gate.

Callers (`app/api/agent_runtime.py`'s `/responses`, `app/worker/kinds.py`'s
`_run_agent_response`) are responsible for: appending
:func:`schema_directive`'s output to the prompt before the run, and calling
:func:`validate` on the resulting `answer` afterward.
"""

from __future__ import annotations

import bisect
import itertools
import json
import math
import re
from typing import Any, NamedTuple, Optional, Tuple

import jsonschema

from app.chat.sources import strip_block, strip_next_actions_block

#: The marker that opens and closes a fenced code block.
_FENCE = "```"

#: A fence opens a line (indentation allowed) — CommonMark's rule, and the reason a
#: ``` inside a string of a JSON value is never one: a JSON string cannot hold a raw
#: newline, so nothing inside it starts a line. Group 1 is the info string's first
#: word (``json`` for ```json), possibly empty; group 2 matches only when nothing but
#: whitespace follows it on the line, which is all a CLOSING fence may carry.
_FENCE_LINE_RE = re.compile(r"^[ \t]*```([A-Za-z0-9_+-]*)([ \t\r]*$)?", re.MULTILINE)

#: The info strings a block may carry and still be a candidate outcome: ``json``, or
#: none. A block in another language — a shell snippet the prose quoted — is not, and
#: nor is any JSON inside it.
_OUTCOME_TAGS = ("", "json")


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


def _refuse(constant: str) -> Any:
    raise ValueError(f"the constant {constant} is not valid JSON")


def _finite(number: str) -> float:
    # `1e999` is spelled like a number but overflows to infinity — the same
    # unstorable value by another route.
    value = float(number)
    if not math.isfinite(value):
        raise ValueError(f"the number {number} does not fit a JSON number")
    return value


def _loads(text: str) -> Any:
    """``json.loads`` that refuses ``NaN`` / ``Infinity`` / ``-Infinity`` and numbers
    that overflow to them (``1e999``). Python
    accepts them, but they are not JSON: a parsed value carrying one cannot be
    stored in a JSON column (Postgres rejects it), so an answer that contains one
    is not valid JSON as far as anything downstream is concerned."""
    return json.loads(text, parse_constant=_refuse, parse_float=_finite)


#: A line that opens a JSON object or array (indented or not): where
#: :func:`_trailing_json` starts looking for a value that runs to the answer's end.
_JSON_LINE_START_RE = re.compile(r"^[ \t]*[\[{]", re.MULTILINE)

#: How many such lines :func:`_trailing_json` tries. This bounds the NUMBER of parses,
#: not their size: each reads at most the answer itself (the scanner is linear in the
#: text it reads), so the worst case is this many parses of the answer — a constant
#: factor over the one parse a well-formed answer costs, and the answer is bounded by
#: what the model was allowed to write. The JSON a turn was asked for opens near the
#: end of its prose, not after dozens of decoys.
_MAX_TRAILING_JSON_STARTS = 64

_WHITESPACE_RE = re.compile(r"\s*")

#: How far back :func:`_continues_structure` looks for the last character before a value.
#: A paragraph break longer than this is a break.
_CONTINUATION_WINDOW = 4096

#: A closing fence at the end of its line — what may follow a value that was written
#: on the fence's own line (```json {...} ```), and nothing else may.
_CLOSING_FENCE_RE = re.compile(r"```[ \t]*(?:\r?\n|$)")


class _NoFencedJson(ValueError):
    """The answer has no fenced block to take a value from."""


class _Block(NamedTuple):
    """One fenced code block."""

    tag: str  # the info string's first word, lowercased; "" when there is none
    body_start: int  # just after the opening fence's info word
    body_end: int  # where the closing fence's line starts; the end of the text if it never closes


def _fence_blocks(text: str) -> list[_Block]:
    """The fenced blocks of ``text``, in order, read the way markdown reads them: a fence
    opens a line, only a BARE fence (nothing else on its line) closes a block, and
    anything else that looks like a fence inside a block is content. A block that is
    never closed runs to the end of the text."""
    blocks: list[_Block] = []
    opener = None
    for fence in _FENCE_LINE_RE.finditer(text):
        if opener is None:
            opener = fence
        elif not fence.group(1) and fence.group(2) is not None:
            blocks.append(_Block(opener.group(1).lower(), opener.end(), fence.start()))
            opener = None
    if opener is not None:
        blocks.append(_Block(opener.group(1).lower(), opener.end(), len(text)))
    return blocks


def _decode_at(text: str, position: int) -> Tuple[Any, int]:
    """The JSON value that starts at ``position`` (whitespace skipped) and the index
    it ends at. Refuses what :func:`_loads` refuses."""
    decoder = json.JSONDecoder(parse_constant=_refuse, parse_float=_finite)
    return decoder.raw_decode(text, _WHITESPACE_RE.match(text, position).end())


def _extent(text: str, position: int) -> int:
    """How far the value that starts at ``position`` reaches, for one :func:`_decode_at`
    refused: a constant or number that is not JSON is still a value as far as the syntax
    goes, so it ends where the syntax says. Fails closed — the end of the text — when even
    that cannot be read (nesting too deep, a number past the interpreter's limits)."""
    try:
        return json.JSONDecoder().raw_decode(text, _WHITESPACE_RE.match(text, position).end())[1]
    except json.JSONDecodeError as exc:
        return exc.pos
    except (ValueError, RecursionError):
        return len(text)


def _continues_structure(text: str, position: int) -> bool:
    """Whether the value at ``position`` continues the line before it. A line that ends in
    a comma or an opening bracket is inside a structure, and so is what follows it: an
    outcome opens a paragraph, it does not continue an enclosing value — one that was cut
    off after a complete child, and opened somewhere this scan does not look (mid-line:
    ``Result: {``)."""
    return text[max(0, position - _CONTINUATION_WINDOW) : position].rstrip().endswith((",", "[", "{"))


def _in_other_language(blocks: list[_Block], body_starts: list[int], position: int) -> bool:
    """Whether ``position`` lies inside a fenced block that is not a candidate outcome."""
    index = bisect.bisect_right(body_starts, position) - 1
    return index >= 0 and position < blocks[index].body_end and blocks[index].tag not in _OUTCOME_TAGS


def _trailing_json(text: str, blocks: list[_Block]) -> Any:
    """The JSON value that ends ``text``, however much prose comes before it.

    The answer of a tool-using turn is ALL the text the turn produced, not only its
    last message: the sentence a model writes before its first tool call ("I'll start
    by checking...") is part of it, glued to the JSON the turn ends with. The whole
    then is not JSON and a strict parse rejects a correct, paid-for answer for it.

    So look where a person would put the value: opening a line, and running to the end
    of the answer — or to the fence it sat in. The leftmost such value wins, which is the
    outermost, so a nested object that happens to open its own line is never mistaken
    for the answer. A scalar (a number, ``true``, a string) cannot open a line the scan
    would find in prose, but it can BE the last line, so that one line is tried too.
    Prose AFTER the value is not tolerated here (a fenced value is, see
    :func:`_fenced_json`); nor is a value that starts mid-line ("The result is {...}").

    Three things a candidate must not be. It must not be inside a fenced block in another
    language: JSON in a shell snippet the prose quoted is not the outcome. It must not be
    inside a value that an earlier line began and could not finish: when the answer was cut
    off inside an outer value, its last COMPLETE child is not the outcome. So once a
    candidate's parse fails at some position, every candidate before that position is inside
    what it was reading and is skipped (for a value refused only for its content, such as
    ``NaN``, up to where its syntax ends, so an example the prose quoted does not hide the
    outcome after it). And it must not continue the line before it (:func:`_continues_structure`),
    which is how a cut-off value that opened MID-LINE, where this scan does not look for openers,
    is told from an outcome.

    Raises ``ValueError`` when there is none.
    """
    starts = [m.end() - 1 for m in itertools.islice(_JSON_LINE_START_RE.finditer(text), _MAX_TRAILING_JSON_STARTS)]
    starts.append(text.rstrip().rfind("\n") + 1)
    body_starts = [block.body_start for block in blocks]
    unfinished_until = 0
    for start in starts:
        if start < unfinished_until or _in_other_language(blocks, body_starts, start):
            continue
        if _continues_structure(text, start):
            continue
        try:
            value, end = _decode_at(text, start)
        except json.JSONDecodeError as exc:
            unfinished_until = max(unfinished_until, exc.pos)
            continue
        except (ValueError, RecursionError):
            unfinished_until = max(unfinished_until, _extent(text, start))
            continue
        if text[end:].strip() in ("", _FENCE):
            return value
    raise ValueError("no JSON value ends the answer")


def _block_value(text: str, body_start: int, body_end: int) -> Any:
    """The one JSON value a fenced block holds. Its body starts at ``body_start``; what
    follows the value has to be the end of the block — or, for a fence written on one
    line, its closing marker at the end of the line."""
    value, end = _decode_at(text, body_start)
    rest = text[end:body_end].lstrip()
    if rest and not _CLOSING_FENCE_RE.match(rest):
        raise ValueError("the fenced block holds more than one JSON value")
    return value


def _fenced_json(text: str, blocks: list[_Block]) -> Any:
    """The JSON value in a fenced block — for the answers :func:`_trailing_json` cannot
    take, chiefly a fenced value with prose after it.

    The LAST block whose info string is ``json`` or empty is the outcome — other
    languages, a shell snippet the prose quoted, are skipped — and if its body is not
    exactly one JSON value the answer is invalid: an earlier block is a quoted example,
    and falling back to it would record the example as the run's outcome. Whatever
    follows the closing fence is ignored. For how fences are read, and why a ``` inside
    a string of the value cannot end it, see :func:`_fence_blocks`.

    Raises :class:`_NoFencedJson` when there is no such block, ``ValueError`` (or
    ``RecursionError``) when there is one and it does not hold a JSON value.
    """
    outcomes = [block for block in blocks if block.tag in _OUTCOME_TAGS]
    if not outcomes:
        raise _NoFencedJson("no fenced block")
    return _block_value(text, outcomes[-1].body_start, outcomes[-1].body_end)


def _parse_answer(answer: str) -> Any:
    """The JSON value ``answer`` carries. Raises ``ValueError`` (or ``RecursionError``)
    when it carries none. The first of these that parses wins:

    1. The whole answer. A valid, unfenced JSON answer whose own string content holds
       an embedded ``` snippet (a schema field holding example code, say) must parse
       as-is, not be mangled into the text between the embedded fences.
    2. The JSON value that ends the answer (:func:`_trailing_json`) — the normal shape
       of a tool-using turn, prose then JSON, fenced or not.
    3. The value in the last fenced block (:func:`_fenced_json`): a fenced value with
       prose after it. That block is authoritative — no fallback to an earlier one.

    The error raised is the whole-answer parse's, or that of the fenced block the answer
    was judged by, so a caller sees what was wrong with the JSON it most plausibly meant.
    """
    text = answer.strip()
    try:
        return _loads(text)
    except (ValueError, RecursionError) as exc:
        error: Exception = exc
    blocks = _fence_blocks(text)
    try:
        return _trailing_json(text, blocks)
    except ValueError:
        pass
    try:
        return _fenced_json(text, blocks)
    except _NoFencedJson:
        raise error from None


def validate(answer: str, response_format: Optional[dict]) -> Tuple[bool, Any, Optional[str]]:
    """Validate ``answer`` against ``response_format``.

    ``response_format`` other than ``{"type": "json_schema", "schema": {...}}``
    (including ``None``) is a no-op pass-through: ``(True, None, None)`` —
    there is nothing to enforce, so the caller's normal (unvalidated) answer
    handling applies unchanged.

    For ``{"type": "json_schema", ...}``: finds the JSON ``answer`` carries — the
    whole answer, or the value that ends it after any prose, or the value in a fenced
    block; see :func:`_parse_answer` — and validates the result against
    ``response_format["schema"]`` via ``jsonschema``. Returns
    ``(True, parsed_object, None)`` on success, ``(False, None, error_message)`` on
    either a JSON parse failure or a schema violation.

    The two wire-format trailers come off FIRST, before any attempt. The
    sandbox system prompt asks every reply to end with a ``next_actions``
    fence (and the workspace prompt asks for ``sources``); those exist for
    the chat UI, and a caller who asked for JSON did not ask for them. Left
    on, they are worse than noise here: the raw parse fails on the trailing
    fence, and the fence fallback then returns the TRAILER's body rather than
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
        parsed = _parse_answer(answer)
    except (ValueError, RecursionError) as exc:
        return False, None, f"answer is not valid JSON: {exc}"

    if _too_deep(parsed):
        return False, None, f"answer is not valid JSON: nested deeper than {_MAX_ANSWER_DEPTH} levels"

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


#: Keywords that make a schema depend on a lookup which can fail — jsonschema
#: only performs it when an answer reaches the reference, i.e. after the turn.
_REFERENCE_KEYWORDS = ("$ref", "$dynamicRef", "$recursiveRef")

#: Keywords that apply a caller-supplied regex to the model's answer. A regex
#: cannot be proven linear-time, and ``^(a+)+$`` against a near-match pins the
#: worker on every tick (security playbook section 5).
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
    a near-match pins the worker — the security playbook's rule on regexes
    over untrusted text), and a schema so large that repeating it in every
    prompt is itself the cost.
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


def schema_directive(response_format: dict, *, keep_prose: bool = False) -> str:
    """Build the prompt-steering directive appended to the caller's input
    when ``response_format`` is a ``json_schema`` request — see the module
    docstring's V2 note for why this is steering, not enforcement.

    By default the JSON is the whole response: a caller that asked for structured
    output is a program. ``keep_prose`` is for a run whose conversation a person reads
    afterwards (an unattended, scheduled one): the answer stays what the agent would
    have written anyway, and the JSON — the machine-readable outcome — closes it in a
    fenced block. :func:`validate` accepts either shape."""
    schema = json.dumps(response_format.get("schema") or {}, indent=2)
    if keep_prose:
        return (
            "Write your answer as you normally would; a person reads it. Then end it with "
            "ONE JSON value that matches the JSON Schema below, in a ```json fenced block, "
            "as the very last thing you write — no other code fence and no text after it. "
            "That block alone is recorded as this run's machine-readable outcome, so it must "
            "be valid, schema-conforming JSON on its own and must not depend on the text "
            "above it. The block is required, whatever the instructions above say about "
            "formatting.\n\nJSON Schema:\n" + schema
        )
    return (
        "Respond ONLY with a single JSON value that matches the JSON Schema below. "
        "Do not include any explanation, markdown code fences, or any text before or "
        "after the JSON — the entire response must be valid, schema-conforming JSON "
        "on its own.\n\nJSON Schema:\n" + schema
    )
