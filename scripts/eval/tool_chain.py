"""Which tools an arm actually called, and whether a prescribed chain
completed (#2525).

The harness graded ANSWERS. That is the right primary measure and it stays,
but it cannot see a whole class of defect: an agent that reaches the right
tool family, takes one step into it, and answers from whatever the first
call returned. Live traces showed exactly that shape -- `fact_search` firing
while `fact_neighbors`, `fact_edges` and `fact_claims` were called zero
times across an entire dataset, against a prompt that prescribes
`search -> traverse -> cite`. An answer-only grader scores those runs on
whether the prose happened to be right; it never reports that the graph was
entered and abandoned.

Two pieces, deliberately separable:

- :func:`extract_tool_calls` turns a session transcript into an ordered
  :class:`~scripts.eval.records.ToolCall` list. This is the only part that
  knows the transport's payload shape.
- :func:`grade_chain` scores that list against a :class:`ChainSpec`. It knows
  nothing about Agnes; :data:`FACT_CHAIN` is one instance of the mechanism,
  and a document-search or metric-lookup chain is a second `ChainSpec`, not a
  second grader.

**The inline-evidence shortcut is load-bearing.** The prompt offers
`include_claims=1` as an explicit substitute for a per-result `fact_claims`
call ("--claims/include_claims gives you the quote inline"). A grader that
matched on tool NAMES alone would mark a correctly-cited run incomplete and
manufacture exactly the regression it was built to detect, so a step may
also be satisfied by an ARGUMENT on a call that is already in the chain.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from scripts.eval.records import ToolCall

__all__ = [
    "FACT_CHAIN",
    "ChainResult",
    "ChainSpec",
    "ChainStep",
    "CompletionRate",
    "ToolCall",
    "chain_completion_rate",
    "extract_tool_calls",
    "grade_chain",
]


# ── extraction ────────────────────────────────────────────────────────────


def _arguments(raw: dict[str, Any]) -> dict[str, Any] | None:
    """The call's arguments, under whichever key the payload used.

    ``args`` FIRST, because that is what Agnes actually persists and serves:
    `app/chat/message_parts.py::build_message_parts` writes
    ``{"type": "tool", "tool": ..., "args": {...}}`` and its
    ``parts_to_tool_calls`` projection keeps the same key. Reading only
    ``input`` -- as this did until #2531's review -- left every live argument
    ``None``, which silently disabled the whole inline-evidence shortcut:
    `fact_edges(include_claims=1)` graded as a MISSING citation, manufacturing
    exactly the regression this module exists to detect. The tests missed it
    because their fixtures were written from the same wrong assumption.

    ``input`` stays as a fallback for a transcript exported in the Anthropic
    tool-use shape; a non-dict value is dropped rather than carried into
    grading.
    """
    for key in ("args", "input"):
        value = raw.get(key)
        if isinstance(value, dict):
            return value
    return None


def extract_tool_calls(messages: Iterable[dict[str, Any]]) -> list[ToolCall]:
    """Ordered tool calls from a ``GET /api/chat/sessions/{id}/messages`` body.

    ``parts`` (schema v123+) is an ORDERED array of the turn's real shape and
    wins whenever it is present; the sibling ``tool_calls`` list is
    positionless, and trusting it would invent a sequence this module then
    grades as if it were observed. A pre-v123 row has no ``parts`` at all, so
    its ``tool_calls`` are recorded in list order -- all that row can honestly
    support, and better than dropping the calls and reporting a chain that was
    never entered.

    ``ordinal`` counts across the WHOLE run, not per message: a chain
    routinely spans several assistant turns, and per-message numbering would
    make "did this step happen after the entry call" unanswerable.
    """
    calls: list[ToolCall] = []
    for message in messages:
        # Defensive at the row level, not just the part level: this parses a
        # payload fetched over HTTP on a best-effort path, and an
        # AttributeError here would cost an already-completed run the caller
        # cannot re-run for free. Same reason every container below is
        # type-checked before it is iterated: `parts` arriving as a scalar
        # must skip the row, not raise through `fetch_tool_calls`.
        if not isinstance(message, dict):
            continue
        parts = message.get("parts")
        if isinstance(parts, list) and parts:
            for part in parts:
                if not isinstance(part, dict) or part.get("type") != "tool":
                    continue
                name = part.get("tool") or part.get("name")
                if not name:
                    # A malformed part is skipped, never recorded as a
                    # blank-named call -- a phantom entry in the sequence is
                    # worse than a missing one, because it grades.
                    continue
                calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=_arguments(part)))
            continue
        # `parts` present but unreadable falls through here on purpose: an
        # unusable ordered array is exactly the case the positionless list
        # exists to cover.
        raw_calls = message.get("tool_calls")
        if not isinstance(raw_calls, list):
            continue
        for raw in raw_calls:
            if not isinstance(raw, dict):
                continue
            name = raw.get("name") or raw.get("tool")
            if not name:
                continue
            calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=_arguments(raw)))
    return calls


# ── the chain model ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class ChainStep:
    """One stage after the entry call.

    ``tools`` are the names that satisfy it. ``inline_arguments`` are argument
    names whose TRUTHY presence on any in-chain call satisfies it instead --
    the shortcut described in this module's docstring. A falsy value
    (``include_claims=0``) satisfies nothing: the caller asked for no inline
    evidence, which is the same position as not having asked at all.
    """

    label: str
    tools: frozenset[str]
    inline_arguments: frozenset[str] = frozenset()


@dataclass(frozen=True)
class ChainSpec:
    """A prescribed call sequence: one entry family, then ordered steps."""

    name: str
    entry: frozenset[str]
    steps: tuple[ChainStep, ...]


@dataclass(frozen=True)
class ChainResult:
    """One run's verdict.

    ``entered`` and ``completed`` are separate on purpose. A run that never
    called the entry tool is NOT a failed chain -- a pure SQL question has no
    business in the fact graph -- so the two must never be collapsed into one
    boolean, and the rate below is taken over entered runs only.
    """

    spec: str
    entered: bool
    completed: bool
    reached: tuple[str, ...]
    missing: tuple[str, ...]
    sequence: tuple[str, ...]


def _bare(name: str) -> str:
    """The tool's own name, with any MCP server namespace stripped.

    A live transcript carries `mcp__<server>__<tool>`, not the bare name the
    tool is registered under, so matching the raw string reported
    `entered=False` on a real run that had plainly called
    `mcp__host__fact_search`. Normalizing for MATCHING only — `ChainResult.
    sequence` keeps the observed string, so the audit trail still says which
    server served a tool.

    Splits on the LAST `__` rather than taking a suffix: `mcp__other__catalog`
    must not match a spec naming `fact_search`, and comparing whole final
    segments is what keeps an unrelated tool out.
    """
    return name.rsplit("__", 1)[-1] if "__" in name else name


def _truthy_inline(call: ToolCall, names: frozenset[str]) -> bool:
    # `arguments` is normalized to dict|None on extraction, but a ToolCall can
    # also be rehydrated straight from a record file (`records.read_record`),
    # where nothing vouches for its shape.
    args = call.arguments if isinstance(call.arguments, dict) else {}
    return any(bool(args.get(n)) for n in names)


def _first_match(calls: Sequence[ToolCall], step: ChainStep, *, cursor: int, inline_from: int) -> int | None:
    """Index of the first call that satisfies ``step``, or ``None``.

    A TOOL match must come at or after ``cursor`` -- the call after whichever
    one satisfied the previous step. That is what makes a ``ChainSpec`` a
    SEQUENCE rather than a set of names that occurred somewhere.

    An INLINE-ARGUMENT match may start one call earlier, at ``inline_from``,
    which is the call that satisfied the previous step. The shortcut means the
    evidence came back WITH the traversal, so `fact_edges(include_claims=1)`
    is a single call satisfying `traverse` and then `cite`; demanding a later
    call would fail the very run the shortcut exists to bless.
    """
    best: int | None = None
    for i in range(cursor, len(calls)):
        if _bare(calls[i].name) in step.tools:
            best = i
            break
    for i in range(inline_from, len(calls)):
        if _truthy_inline(calls[i], step.inline_arguments):
            if best is None or i < best:
                best = i
            break
    return best


def grade_chain(calls: Sequence[ToolCall], spec: ChainSpec) -> ChainResult:
    """Score one run's calls against ``spec``.

    A step counts only if it happened at or after the FIRST entry call. A
    `fact_claims` that precedes every `fact_search` cannot be citing one, and
    crediting it would let an unrelated earlier call paper over an abandoned
    chain.

    The steps are graded IN ORDER, each from where the previous one matched
    (see :func:`_first_match`). Scanning the whole suffix independently per
    step -- as this did until #2531's review -- proved only that every step's
    name occurred at some point after entry, so `search, cite, traverse` came
    back `completed=True` when the citation could not possibly have been of
    the traversal. The prescribed chain is `search -> traverse -> cite`, and a
    grader that cannot tell that apart from its own permutations measures
    nothing the answer grader was not already measuring.
    """
    sequence = tuple(c.name for c in calls)
    entry_ordinals = [c.ordinal for c in calls if _bare(c.name) in spec.entry]
    if not entry_ordinals:
        return ChainResult(
            spec=spec.name,
            entered=False,
            completed=False,
            reached=(),
            missing=tuple(s.label for s in spec.steps),
            sequence=sequence,
        )

    entry_at = min(entry_ordinals)
    in_chain = [c for c in calls if c.ordinal >= entry_at]

    reached: list[str] = []
    missing: list[str] = []
    cursor = 0  # first call a TOOL match may use
    last_match = -1  # the call that satisfied the previous step
    for step in spec.steps:
        at = _first_match(in_chain, step, cursor=cursor, inline_from=max(last_match, 0))
        if at is None:
            # A missing step does not advance the cursor: the later steps are
            # still graded from here, so the result names EVERY label that
            # never happened rather than stopping at the first gap.
            missing.append(step.label)
            continue
        reached.append(step.label)
        last_match = at
        cursor = at + 1

    return ChainResult(
        spec=spec.name,
        entered=True,
        completed=not missing,
        reached=tuple(reached),
        missing=tuple(missing),
        sequence=sequence,
    )


@dataclass(frozen=True)
class CompletionRate:
    """Completion over the runs the chain actually applied to.

    ``rate`` is ``None`` -- never ``0.0`` -- when nothing entered. Zero would
    read as "the chain always failed" on a prompt set that simply never asked
    an entity question, which is the opposite of the truth.
    """

    entered: int
    completed: int
    rate: float | None


def chain_completion_rate(results: Iterable[ChainResult]) -> CompletionRate:
    entered = [r for r in results if r.entered]
    completed = [r for r in entered if r.completed]
    return CompletionRate(
        entered=len(entered),
        completed=len(completed),
        rate=(len(completed) / len(entered)) if entered else None,
    )


# ── the Agnes fact chain ──────────────────────────────────────────────────

#: The chain the fact-graph prompt actually prescribes: `fact_search` ->
#: `fact_neighbors`/`fact_edges` -> `fact_claims`.
#:
#: Entry is `fact_search` alone. `fact_type_map` and `fact_facets` are
#: orientation tools that legitimately answer some questions outright, so
#: counting them as entry would mark a one-call facet lookup an abandoned
#: chain -- the false positive that would make this metric ignorable.
FACT_CHAIN = ChainSpec(
    name="fact_graph",
    entry=frozenset({"fact_search"}),
    steps=(
        ChainStep(label="traverse", tools=frozenset({"fact_neighbors", "fact_edges"})),
        ChainStep(
            label="cite",
            tools=frozenset({"fact_claims"}),
            inline_arguments=frozenset({"include_claims"}),
        ),
    ),
)
