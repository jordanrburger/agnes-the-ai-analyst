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
call arrives glued to the JSON it ends with — see :func:`_parse_answer` for
where that value is found. A future version with real constrained decoding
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
schema to ``src/schema_evaluation.py`` (the one door every schema someone else wrote
goes through: a child process killed after a few seconds, with a memory cap), and a
schema that does not finish, or outgrows the cap, is a verdict, not a stall. An
evaluator that itself fails (cannot start, crashes, or has no room) is not a verdict
about the schema at all: it raises :class:`EvaluatorUnavailable`, and the callers answer
with a retryable service error that keeps the paid answer. It blocks while the child
runs, so an ``async`` caller awaits :func:`validate_async`, which keeps those waits on
the pool of its own that ``src/schema_evaluation.py`` owns.
"""

from __future__ import annotations

import asyncio
import bisect
import json
import logging
import math
import re
from collections.abc import Iterator
from typing import Any, NamedTuple

import jsonschema

from app.chat.sources import strip_block, strip_next_actions_block, strip_run_report_block
from src.schema_evaluation import EvaluatorUnavailable, evaluate, submit  # noqa: F401 — re-exported, see below

logger = logging.getLogger(__name__)


#: The marker that opens and closes a fenced code block.
_FENCE = "```"

#: A fence opens a line (indentation allowed), and what follows its three backticks on
#: that line — the info string — holds no backtick: CommonMark's rule. That is why a ```
#: inside a string of a JSON value is never a fence (a JSON string cannot hold a raw
#: newline, so nothing inside it starts a line), and why ```json {...} ``` written on one
#: line is not one either: it is a paragraph with inline code. Only three backticks are
#: read as a fence: ``~~~`` and longer fences are not recognised. A CLOSING fence carries
#: no info string.
_FENCE_LINE_RE = re.compile(r"^[ \t]*```([^`\n]*)$", re.MULTILINE)


def _fence_tag(fence: re.Match[str]) -> str:
    """The first word of a fence's info string, lowercased; empty when there is none."""
    words = fence.group(1).split()
    return words[0].lower() if words else ""


def _is_outcome_tag(tag: str) -> bool:
    """Whether a fenced block with this info string may hold the outcome: ``json`` or a
    variant of it (``jsonc``, ``json5``), or none. A block in another language — a shell
    snippet the prose quoted — may not, and nor may any JSON inside it. A json variant
    that is not strict JSON makes the answer invalid rather than being skipped in favour
    of an earlier block."""
    return not tag or tag.startswith("json")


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
    is not valid JSON as far as anything downstream is concerned. Module-level, not a
    closure inside this function: :func:`_decode_at` builds its OWN decoder with the
    same two callbacks, to parse a value that does not start at the beginning of a
    larger text — the reason for that decoder is this file's, not this function's."""
    return json.loads(text, parse_constant=_refuse, parse_float=_finite)


#: A line that opens a JSON object or array (indented or not): where
#: :func:`_trailing_json` starts looking for a value that runs to the answer's end.
_JSON_LINE_START_RE = re.compile(r"^[ \t]*[\[{]", re.MULTILINE)

#: How many candidates :func:`_trailing_json` will try. Every attempt parses a region of
#: the answer that no earlier attempt parsed (a candidate inside a region an earlier one
#: already covered is skipped without a parse), so the parsing work is linear in the
#: answer however many candidates there are. What this bounds is the overhead per
#: candidate on hostile text: each failed parse makes the interpreter count lines from
#: the start of the answer to build its error, which adds up over thousands of them.
_MAX_TRAILING_JSON_ATTEMPTS = 2_000

_WHITESPACE_RE = re.compile(r"\s*")

#: What can be left of a JSON token when the text stops in the middle of it: a literal
#: (``nul``), the sign of a number, the ``.`` or ``e`` after its digits. The scanner reports
#: the failure where the token starts, not at the end of the text, so a value cut off inside
#: one is recognised by what follows the failure being only this.
_CUT_OFF_TOKEN_RE = re.compile(r"n(?:ul?)?|t(?:r(?:ue?)?)?|f(?:a(?:l(?:se?)?)?)?|-|\.|[eE][+-]?")

#: The same for a ``\u`` escape, which the scanner reports at the ``u`` with a message of its own.
_CUT_OFF_ESCAPE_RE = re.compile(r"u[0-9a-fA-F]{0,3}")

#: ``json``'s own message prefixes for a string that WAS being read (a ``"`` opened it, the
#: scanner was inside it) and hit something that does not belong there -- a raw control character
#: (an unescaped literal newline, tab, ...), a backslash before a character that is not a
#: recognised escape, or a ``\u`` whose four characters are not all hex. Distinct from
#: :func:`_runs_out`'s "Unterminated string" (reached the END of the text -- a truncated write)
#: and from a truncated ``\u`` (also :func:`_runs_out`, via :data:`_CUT_OFF_ESCAPE_RE`): both of
#: those already read as cut off. This is the third, remaining shape -- content that is simply
#: invalid, with plenty of text still after it -- and unlike a structural mismatch a comma or a
#: closing bracket would explain ("Progress [1 of 3"), it can only happen while a real string is
#: being scanned, so nothing after it can be an independent, unrelated value.
_BROKEN_STRING_CONTENT_MSGS = ("Invalid control character", "Invalid \\escape", "Invalid \\uXXXX escape")

#: What can dangle after a NUMBER's own match when the answer stops mid-token. Unlike every other
#: JSON token, a number is regex-matched with optional trailing groups (the fraction, the
#: exponent), so ``raw_decode`` does not fail on ``1e`` or ``1.`` -- it returns the valid prefix
#: (``1``) and stops, leaving the dangling ``.``/``e``/``e+`` unconsumed and no
#: ``JSONDecodeError`` for :func:`_runs_out` to ever see. A match against the WHOLE remainder
#: (``fullmatch``, not ``match``) is what tells "cut off right here" from "a number followed by
#: unrelated text later" (``1e5x``), which stays the ordinary scalar-with-trailing-junk case.
_DANGLING_NUMBER_SUFFIX_RE = re.compile(r"[.eE][+-]?\Z")


def _bracket_or_string_tokens(text: str) -> Iterator[tuple[int, str]]:
    """The brackets of ``text``, and where a whole JSON string closes, front to back: what
    :class:`_OpenStructures` counts, so a bracket inside a string is not a bracket. A JSON
    string is on one line (a raw ``\\n`` cannot be inside one, only an escaped ``\\n``), so a
    stray quote in prose cannot swallow the rest of the text -- yielded as ``(position, '"')``,
    the same as a bracket is ``(position, "[")`` etc.; the caller does not need the string's
    own text, only that one sits there.

    Used to be ``"(?:[^"\\\\\\\\n]|\\\\\\\\.)*"|[\\\\[\\\\]{}]`` matched with ``finditer`` --
    correct, but quadratic: an answer with many escaped quotes and no genuine closer (Devin
    Review) makes every one of them its OWN failed match attempt, each rescanning the same
    remaining text. This scans once. The key fact that makes one pass enough: if a quote
    fails to find a bare closer before a raw newline or the end of the text, EVERY quote
    between it and that wall fails for the identical reason (that is exactly why the first one
    failed) -- so once a wall is found, a quote already behind it is skipped without a new
    scan, while the walk still visits each character once, in order, so a bracket sitting
    inside that doomed span is still found, exactly as the regex found it too.
    """
    n = len(text)
    i = 0
    wall = -1  # up to here (exclusive), already proven: no bare closing quote exists
    while i < n:
        ch = text[i]
        if ch in "[]{}":
            yield i, ch
            i += 1
            continue
        if ch != '"':
            i += 1
            continue
        if i < wall:
            i += 1
            continue
        j = i + 1
        while j < n:
            c = text[j]
            if c == '"' or c == "\n":
                break
            if c == "\\":
                if j + 1 < n and text[j + 1] != "\n":
                    j += 2
                    continue
                break
            j += 1
        if j < n and text[j] == '"':
            yield i, '"'
            i = j + 1
        else:
            wall = j
            i += 1


#: How many unclosed brackets :class:`_OpenStructures` remembers (the innermost), and how many
#: of those it judges per candidate. Both bound the work per candidate.
_OPEN_STRUCTURES_KEPT = 64
_STRUCTURE_OPENERS = 8


#: What is wrong with a fenced outcome block that holds anything besides its one value.
_NOT_ONE_VALUE = "the fenced block does not hold exactly one JSON value"


class _NoFencedJson(ValueError):
    """The answer has no fenced block to take a value from."""


class _EndsUnfinished(ValueError):
    """The answer ends inside a JSON value that was never finished, or with one that is
    not JSON, or its last JSON-looking value is malformed. Whatever precedes it — a
    quoted example, a fenced block — is not the outcome, and nothing is tried in its
    place."""


class _Block(NamedTuple):
    """One fenced code block."""

    tag: str  # the info string's first word, lowercased; "" when there is none
    body_start: int  # the end of the opening fence's line
    body_end: int  # where the closing fence's line starts; the end of the text if it never closes
    # Where the LAST fence line tagged json inside the body ends, -1 when there is none: such a
    # line means a stray, never-closed fence swallowed a real block, whose body starts there.
    inner_json_end: int = -1
    closed: bool = True  # False for a block that never closes

    @property
    def nested_json(self) -> bool:
        """Whether a stray, never-closed fence swallowed a json block."""
        return self.inner_json_end >= 0

    @property
    def outcome_start(self) -> int:
        """Where the body of the block that holds the outcome starts: after the block's own
        opening fence, or, when it swallowed a json block, after that block's."""
        return self.body_start if self.inner_json_end < 0 else self.inner_json_end


def _fence_blocks(text: str) -> list[_Block]:
    """The fenced blocks of ``text``, in order, read the way markdown reads them: a fence
    opens a line, only a BARE fence (no info string) closes a block, and anything else
    that looks like a fence inside a block is content. A block that is never closed runs
    to the end of the text."""
    blocks: list[_Block] = []
    opener = None
    inner_json_end = -1
    for fence in _FENCE_LINE_RE.finditer(text):
        if opener is None:
            opener = fence
            inner_json_end = -1
        elif not fence.group(1).strip():
            blocks.append(_Block(_fence_tag(opener), opener.end(), fence.start(), inner_json_end))
            opener = None
        elif _fence_tag(fence).startswith("json"):
            inner_json_end = fence.end()
    if opener is not None:
        blocks.append(_Block(_fence_tag(opener), opener.end(), len(text), inner_json_end, closed=False))
    return blocks


def _decode_at(text: str, position: int) -> tuple[Any, int]:
    """The JSON value that starts at ``position`` (whitespace skipped) and the index
    it ends at. Refuses what :func:`_loads` refuses."""
    decoder = json.JSONDecoder(parse_constant=_refuse, parse_float=_finite)
    return decoder.raw_decode(text, _WHITESPACE_RE.match(text, position).end())


def _runs_out(text: str, exc: json.JSONDecodeError) -> bool:
    """Whether the parse failed because ``text`` ended, not because of what it says: at the
    end of the text, inside a string, or inside a token or escape that is a prefix of a valid
    one."""
    rest = text[exc.pos :]
    return (
        exc.pos >= len(text)
        or exc.msg.startswith("Unterminated string")
        or _CUT_OFF_TOKEN_RE.fullmatch(rest) is not None
        or (exc.msg.startswith("Invalid \\uXXXX escape") and _CUT_OFF_ESCAPE_RE.fullmatch(rest) is not None)
    )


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


def _expects_value(text: str, position: int) -> bool:
    """Whether a structure could be waiting for a value at ``position``: the last thing before
    it is the bracket that opened it, or the comma or colon before a member (or an object's
    brace, before a key). ``Progress [1`` then a value is not: the array is waiting for a comma."""
    index = position - 1
    while index >= 0 and text[index].isspace():
        index -= 1
    return index >= 0 and text[index] in "[{,:"


def _opener_ends_its_line(text: str, opener: int) -> bool:
    """Whether ``opener`` (a ``{`` or ``[``) is the last thing on its own line: the shape a
    model writing real, one-key-per-line JSON uses. A decorative prose bracket never does --
    ``Progress [1 of 3`` and the deliberately tolerated ``Result: {"items": [ x,`` both keep
    content on the SAME line as the bracket, however far their own text gets before it breaks."""
    index = opener + 1
    while index < len(text) and text[index] in " \t":
        index += 1
    return index >= len(text) or text[index] == "\n"


class _OpenStructures:
    """The brackets still open at each position of a text, read once, front to back — so a
    question about a candidate does not look back a fixed distance and miss an opener far
    behind it (a long value opened mid-line and cut off after a lot of filler).

    :meth:`holds` says whether the value at a position sits inside a structure that has not
    ended: a structure that EXPECTS a value there (:func:`_expects_value`), and whose one
    cached forward parse, from its opening bracket, read up to and past the position — it
    completes past it, or fails after it, or runs out of text, which means the answer was cut
    off there (:class:`_EndsUnfinished`). A parse that fails AT the position says the value is
    not a legal continuation, and one that failed BEFORE it says the structure was already
    malformed, which prose brackets ("Progress [1 of 3") are as well: neither is inside. An
    outcome is not inside anything: this is how a cut-off value that opened MID-LINE
    (``Result: {``), where the scan looks for no openers, is told from an outcome. A bracket
    inside a string does not count, and a closer with nothing to close is ignored.
    """

    def __init__(self, text: str) -> None:
        self._text = text
        self._tokens = _bracket_or_string_tokens(text)
        self._next = next(self._tokens, None)
        self._open: list[int] = []
        self._verdicts: dict[int, tuple[str, int]] = {}
        self._budget = 6 * len(text) + 65536  # characters the forward parses may read in all

    def holds(self, position: int) -> bool:
        while self._next is not None and self._next[0] < position:
            start, token = self._next
            if token in ("[", "{"):
                self._open.append(start)
                del self._open[:-_OPEN_STRUCTURES_KEPT]
            elif token in ("]", "}") and self._open:
                self._open.pop()
            self._next = next(self._tokens, None)
        if not self._open or not _expects_value(self._text, position):
            return False
        for opener in reversed(self._open[-_STRUCTURE_OPENERS:]):
            kind, where = self._verdict(opener)
            if kind == "cut_off":
                raise _EndsUnfinished("the answer ends inside a JSON value that was never finished")
            if kind == "broken_string":
                # A string genuinely being read hit invalid content: everything from the
                # opener onward belongs to that broken attempt, not to some later, unrelated
                # value -- unlike an "error" from a structural mismatch (a prose bracket is
                # one too), there is no well-formed candidate to find past this.
                raise _EndsUnfinished("the answer holds a string with invalid content in it")
            if kind == "error" and _opener_ends_its_line(self._text, opener):
                # The opener ends its own line: not a coincidental prose bracket (those keep
                # content on the same line), but a structure that looks like a deliberate,
                # one-key-per-line JSON attempt. Breaking that far in is not released just
                # because the forward parse happened to fail before reaching this candidate.
                raise _EndsUnfinished("the answer holds a value that opened its own line and broke")
            if kind == "refused" or (kind in ("complete", "error") and where > position):
                return True
        return False

    def _verdict(self, opener: int) -> tuple[str, int]:
        if opener in self._verdicts:
            return self._verdicts[opener]
        if self._budget <= 0:
            raise _EndsUnfinished("the answer holds more unfinished structures than can be read")
        try:
            _, end = _decode_at(self._text, opener)
            verdict = ("complete", end)
            self._budget -= end - opener
        except json.JSONDecodeError as exc:
            if _runs_out(self._text, exc):
                kind = "cut_off"
            elif exc.msg.startswith(_BROKEN_STRING_CONTENT_MSGS):
                kind = "broken_string"
            else:
                kind = "error"
            verdict = (kind, exc.pos)
            self._budget -= max(exc.pos - opener, 1)
        except (ValueError, RecursionError):
            verdict = ("refused", opener)
            self._budget -= 1
        self._verdicts[opener] = verdict
        return verdict


def _enclosing_block(blocks: list[_Block], body_starts: list[int], position: int) -> _Block | None:
    """The fenced block whose body holds ``position``, if any."""
    index = bisect.bisect_right(body_starts, position) - 1
    return blocks[index] if index >= 0 and position < blocks[index].body_end else None


def _in_other_language(block: _Block | None) -> bool:
    """Whether ``block`` may not hold the outcome: it is in another language (a quoted shell
    snippet) and has not swallowed a json fence — one that has is a stray, never-closed fence
    that turned real blocks into its content, and what is inside it is judged like anything else."""
    return block is not None and not _is_outcome_tag(block.tag) and not block.nested_json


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
    Prose AFTER the value is not tolerated here — for an OBJECT it makes the whole answer
    invalid, not merely unmatched, UNLESS the value is a fenced block's entire content and the
    prose sits OUTSIDE that fence (a fenced value with prose after it IS tolerated, see
    :func:`_fenced_json`); a trailing array or scalar is left alone instead (a footnote,
    "[1] see the linked review", or a numbered list item, "1. **ok**", can make one match a
    PREFIX of the line without the model having attempted JSON at all — a coincidence an
    OBJECT's ``{"key": ...}`` shape does not share). Nor is a value that starts mid-line
    ("The result is {...}") tolerated.
    A value that ends the answer wins over a fenced block before it. Inside a fenced block
    the value has to be the block's ONLY content, as it is for :func:`_fenced_json`: anything
    before it (a first value, a comment, half a draft) makes the answer invalid. (For a block
    that swallowed a json block, "before it" starts where the swallowed block does.)

    A candidate must not be:

    * inside a fenced block that may not hold the outcome — a shell snippet the prose
      quoted is not read at all, so JSON in it is not the outcome and an unfinished JSON-looking
      line at its end says nothing about the outcome either. (A block that a stray, never-closed
      fence turned into the swallower of a real json block is not such a snippet: what is inside
      it is judged like anything else.)
    * inside a value an earlier candidate read: once one has been parsed (and did not end
      the answer), or has failed at some position, every candidate before where it stopped
      is inside what it read and is skipped (for a value refused only for its content, such
      as ``NaN``, where its syntax ends). That keeps the parsing work linear, and it keeps
      a quoted example from hiding the outcome after it;
    * inside a structure that has not ended (:class:`_OpenStructures`), which is how a
      cut-off value that opened MID-LINE, where this scan does not look for openers, is told
      from an outcome.

    An answer is invalid, and nothing else is tried, when it ENDS inside a value that was
    never finished or with a value that is not JSON (wherever that value opened), when
    the LAST JSON-looking value in it is malformed (it got past its opening character, or
    hit a quote, and no complete value follows it), or when the last OBJECT that DID decode
    cleanly (:func:`dict`; an array or scalar is not, for the reason above) is followed by
    real text that is not just its own block's closing fence — a bare one with prose after
    it, or a fenced one with more than its fence inside the block: it was cut off, broken, or
    trailing where the outcome was, and an earlier block — a quoted example — is not the
    outcome. That is :class:`_EndsUnfinished`. A fenced value followed by text OUTSIDE its own
    fence is the one exception (:func:`_fenced_json`'s question, not this function's).
    Otherwise ``ValueError`` when there is no value.
    """
    starts = [m.end() - 1 for m in _JSON_LINE_START_RE.finditer(text)]
    starts.append(text.rstrip().rfind("\n") + 1)
    body_starts = [block.body_start for block in blocks]
    structures = _OpenStructures(text)
    covered_until = 0
    last_success_end = 0
    last_broken: tuple[int, Exception | None] | None = None
    # The end of the last value that decoded cleanly but was not accepted because real text —
    # not just its own block's closing fence — follows it. Reset whenever a LATER candidate is a
    # fenced value that instead fills the rest of its block (`_fenced_json`'s question, not this
    # function's): only the state as of the last candidate the scan reaches governs, same as
    # `last_broken` above.
    trailing_prose_after: int | None = None
    attempts = 0
    for start in starts:
        if start < covered_until:
            continue
        block = _enclosing_block(blocks, body_starts, start)
        if _in_other_language(block):
            continue
        attempts += 1
        if attempts > _MAX_TRAILING_JSON_ATTEMPTS:
            # The scan stopped WITHOUT reaching the rest of the text -- possibly the real
            # outcome -- so this is unresolved, not "nothing found": falling through to
            # `_fenced_json` from here would let an earlier quoted example stand in for
            # whatever was never even looked at.
            raise _EndsUnfinished(
                f"the answer holds more candidate JSON values than can be read ({_MAX_TRAILING_JSON_ATTEMPTS})"
            )
        if structures.holds(start):
            last_broken = (start, None)
            continue
        try:
            value, end = _decode_at(text, start)
        except json.JSONDecodeError as exc:
            if _runs_out(text, exc):
                raise _EndsUnfinished(f"the answer ends inside a JSON value that was never finished ({exc})") from None
            if exc.msg.startswith(_BROKEN_STRING_CONTENT_MSGS):
                # A string genuinely being read hit invalid content, with plenty of text left --
                # unlike a structural mismatch (a prose bracket is one too), nothing later can be
                # an independent, unrelated value: it is all inside the same broken attempt.
                raise _EndsUnfinished("the answer holds a string with invalid content in it") from None
            covered_until = max(covered_until, exc.pos)
            # A failure right after the opener ("{bad", "{TODO}") is not told apart from prose
            # that merely starts with a bracket — both fail on the very next character, and no
            # syntax marks one an abandoned value and the other a coincidence. Only a failure
            # that got further in, or hit a quote, counts as broken.
            if exc.pos > start + 1 or text[exc.pos : exc.pos + 1] in ("'", '"'):
                last_broken = (start, exc)
                if text[start] in "{[" and _opener_ends_its_line(text, start):
                    # This candidate both opened a line with a bracket (the scan's own
                    # strongest signal for "a person put a value here") AND put nothing
                    # else on that line -- the shape a real, one-key-per-line JSON attempt
                    # uses, not `{"a": 1,}` or `[1\n{...}`, which stay tolerated (last wins)
                    # because everything meaningful is packed on the opener's own line.
                    # Nothing after it is tried as an independent value: it is all inside the
                    # same broken attempt, however well-formed a later candidate looks alone.
                    covered_until = len(text)
            continue
        except (ValueError, RecursionError) as exc:
            extent = _extent(text, start)
            if extent >= len(text):
                raise _EndsUnfinished(f"the answer ends with a value that is not valid JSON ({exc})") from None
            covered_until = max(covered_until, extent)
            last_broken = (start, exc)
            continue
        covered_until = max(covered_until, end)
        if type(value) in (int, float) and _DANGLING_NUMBER_SUFFIX_RE.fullmatch(text, end):
            raise _EndsUnfinished(f"the answer ends inside a number that was never finished ({text[start:]!r})")
        tail = text[end:].strip()
        # A trailing fence marker only closes something when the candidate actually sits inside
        # a block `_fence_blocks` found -- a fence has to open its OWN line, so three backticks
        # that never did (mid-line, or with no opener anywhere) are just more text, not a close.
        if tail == "" or (block is not None and tail == _FENCE):
            if block is not None and text[block.outcome_start : start].strip():
                raise _EndsUnfinished(_NOT_ONE_VALUE)
            return value
        last_success_end = end
        if block is not None and not text[end : block.body_end].strip():
            # The value fills the rest of its block; what follows is OUTSIDE the fence, a
            # `_fenced_json` question — a quoted example ahead of it does not make this invalid.
            trailing_prose_after = None
        elif isinstance(value, dict):
            # A complete OBJECT is not ambiguous the way a scalar, or even an array, is:
            # `{"key": ...}` — a quoted key and a colon — is not a shape ordinary prose produces
            # by accident. A list is left alone here on purpose: "[1] see the linked review" and
            # "[2738](url) - merge" are footnotes and markdown links, not attempts at JSON, and
            # `[1]` / `[2738]` parse as complete one-element arrays. A bare scalar is left alone
            # for the same reason `{bad` is left alone above — a numbered list item ("1. **ok**")
            # or a decimal in a sentence can make a JSON number match a PREFIX of the line
            # without the model having attempted JSON at all; only the last line is even looked
            # at as a scalar (see the docstring), and it is exactly there that this shows up.
            trailing_prose_after = end
        # else: a list or scalar with trailing junk — leave any earlier verdict as it was.
    if last_broken is not None and last_broken[0] >= last_success_end:
        why = (
            f"malformed ({last_broken[1]})"
            if last_broken[1] is not None
            else "inside a structure that is not well formed"
        )
        raise _EndsUnfinished(f"the last JSON value in the answer is {why}")
    if trailing_prose_after is not None:
        raise _EndsUnfinished("the answer's last complete JSON value is followed by more than its own fence")
    raise ValueError("no JSON value ends the answer")


def _block_value(text: str, body_start: int, body_end: int) -> Any:
    """The one JSON value a fenced block holds: its body is that value and nothing else."""
    value, end = _decode_at(text, body_start)
    if text[end:body_end].strip():
        raise ValueError(_NOT_ONE_VALUE)
    return value


def _fenced_json(text: str, blocks: list[_Block]) -> Any:
    """The JSON value in a fenced block — for the answers :func:`_trailing_json` cannot
    take, chiefly a fenced value with prose after it.

    The LAST block that may hold the outcome — :func:`_is_outcome_tag`, or one that swallowed
    a json fence (:attr:`_Block.nested_json`; its value is read from
    :attr:`_Block.outcome_start`, past the fence the outer block quoted, never from the outer
    block's own start) — is the outcome. A shell snippet the prose quoted, that did not
    swallow one, is skipped, and so is a stray fence line (a bare fence that opens a block
    that never closes and holds nothing); if the eligible block's body is not exactly one
    JSON value, an empty one included, the answer is invalid: no earlier block is used in its
    place. (An answer whose only JSON is a quoted block, with nothing after it, does have
    that block taken; nothing can tell it from an outcome.) Whatever follows the closing
    fence is ignored. For how fences are read, and why a ``` inside a string of the value
    cannot end it, see :func:`_fence_blocks`.

    Raises :class:`_NoFencedJson` when there is no such block, ``ValueError`` (or
    ``RecursionError``) when there is one and it does not hold a JSON value.
    """
    outcomes = [
        block
        for block in blocks
        if (_is_outcome_tag(block.tag) or block.nested_json)
        and not (not block.tag and not block.closed and not text[block.body_start : block.body_end].strip())
    ]
    if not outcomes:
        raise _NoFencedJson("no fenced block")
    return _block_value(text, outcomes[-1].outcome_start, outcomes[-1].body_end)


def _parse_answer(answer: str) -> Any:
    """The JSON value ``answer`` carries. Raises ``ValueError`` (or ``RecursionError``)
    when it carries none. The first of these that parses wins:

    1. The whole answer. A valid, unfenced JSON answer whose own string content holds
       an embedded ``` snippet (a schema field holding example code, say) must parse
       as-is, not be mangled into the text between the embedded fences.
    2. The JSON value that ends the answer (:func:`_trailing_json`) — the normal shape
       of a tool-using turn, prose then JSON, fenced or not. If the answer ends inside a
       value that was never finished, or with one that is not JSON, or its last JSON-looking
       value is malformed, it is invalid here: no fenced block before it is tried.
    3. The value in the last fenced block (:func:`_fenced_json`): a fenced value with
       prose after it. That block is authoritative — no fallback to an earlier one.

    The error raised is the one of the value the answer was judged by; when there was no
    candidate at all it is the whole-answer parse's (which names the answer's first
    character, the prose).
    """
    text = answer.strip()
    try:
        return _loads(text)
    except (ValueError, RecursionError) as exc:
        error: Exception = exc
    blocks = _fence_blocks(text)
    try:
        return _trailing_json(text, blocks)
    except _EndsUnfinished:
        raise
    except ValueError:
        pass
    try:
        return _fenced_json(text, blocks)
    except _NoFencedJson:
        raise error from None


def _evaluation_problem(parsed: Any, schema: Any) -> str | None:
    """Why ``parsed`` fails ``schema`` (phrased for the caller), or ``None`` when it
    satisfies it.

    The schema is evaluated by ``src/schema_evaluation.py`` in a child process under a
    bound on its CPU time (see the module docstring). What the child says about the SCHEMA and
    the answer (it matches, it does not, it is not a valid schema, it cannot be evaluated,
    it ran too long or used too much memory) comes back as a verdict, phrased here. What
    goes wrong with the child ITSELF (it cannot start, it exits abnormally after its tries,
    it is killed, it answers something nobody wrote) raises :class:`EvaluatorUnavailable`
    out of ``evaluate``: the schema was never evaluated, so there is no verdict to give. It
    is never a fallback to evaluating in this process either: an unbounded evaluation is
    exactly what is being avoided.
    """
    verdict = evaluate(parsed, schema)
    if verdict.kind == "ok":
        return None
    if verdict.kind == "mismatch":
        return f"answer does not match schema: {verdict.message}"
    if verdict.kind == "schema":
        return f"response_format schema is invalid: {verdict.message}"
    return f"response_format schema could not be evaluated: {verdict.message}"


def validate(answer: str, response_format: dict | None) -> tuple[bool, Any, str | None]:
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
    on, they are worse than noise here: the answer no longer ends with its
    JSON, so the value that ends it is not found, and the last fenced block is
    the TRAILER's rather than the JSON's, so a perfectly good structured answer
    is reported as "not valid JSON". The prompt also tells the model to skip the trailer for a
    machine-readable reply — this is the half that does not depend on the
    model having listened.

    The schema is evaluated out of process, under a bound on its CPU time and a memory cap
    (module docstring): a hostile schema costs one child at most
    ``schema_evaluation.EVALUATION_CPU_S`` seconds of CPU: about that many seconds of wall
    clock on an idle host, several times more on a busy one, and never more than
    ``schema_evaluation.EVALUATION_WALL_CLOCK_S``. The call blocks that long, which is why an
    ``async`` caller uses :func:`validate_async`.

    Raises :class:`EvaluatorUnavailable` when the evaluator ITSELF failed. That is not
    a verdict, and returning one would tell the caller their schema is wrong about a
    paid answer that was never checked.
    """
    if not response_format or response_format.get("type") != "json_schema":
        return True, None, None

    schema = response_format.get("schema") or {}
    answer = strip_run_report_block(strip_next_actions_block(strip_block(answer or "")))

    try:
        parsed = _parse_answer(answer)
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

    It runs on the small pool of its own that ``src/schema_evaluation.py`` owns, never on
    the loop and never on the loop's default executor: that one is shared with
    ``/api/health`` and the LLM broker, and a caller who parks every thread of it behind
    hostile schemas would take those down with it. A request that asks for no schema is
    passed straight through (the same condition as :func:`validate`) so it never queues
    behind one that does; two that do queue behind each other once two are running. What
    THIS holds, running plus waiting, is capped by ``src/schema_evaluation.py``'s own
    :data:`~src.schema_evaluation._EVALUATION_ADMISSION_LIMIT` — shared with the MCP
    tool-result check, not counted separately, so a flood of slow checks from either side
    turns the other away too rather than growing the pool's queue without bound. A burst
    beyond it raises :class:`EvaluatorUnavailable` out of :func:`~src.schema_evaluation.submit`
    at once (the worker path calls :func:`validate` directly, under its lane's own
    concurrency, and is not counted here). The caller's context variables travel with the
    call, as with ``asyncio.to_thread``.
    """
    if not response_format or response_format.get("type") != "json_schema":
        return True, None, None
    return await asyncio.wrap_future(submit(validate, answer, response_format))


#: Keywords that make a schema depend on a lookup which can fail — jsonschema
#: only performs it when an answer reaches the reference, i.e. after the turn.
_REFERENCE_KEYWORDS = ("$ref", "$dynamicRef", "$recursiveRef")

#: Keywords that apply a caller-supplied regex to the model's answer. A regex
#: cannot be proven linear-time, and ``^(a+)+$`` against a near-match only ends
#: when :func:`validate` cuts it off at the evaluation bound — a paid turn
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


def _schema_problem(schema: Any) -> str | None:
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


def response_format_error(response_format: dict | None) -> str | None:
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
