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
        # cannot re-run for free.
        if not isinstance(message, dict):
            continue
        parts = message.get("parts")
        if parts:
            for part in parts:
                if not isinstance(part, dict) or part.get("type") != "tool":
                    continue
                name = part.get("tool") or part.get("name")
                if not name:
                    # A malformed part is skipped, never recorded as a
                    # blank-named call -- a phantom entry in the sequence is
                    # worse than a missing one, because it grades.
                    continue
                calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=part.get("input")))
            continue
        for raw in message.get("tool_calls") or []:
            if not isinstance(raw, dict):
                continue
            name = raw.get("name") or raw.get("tool")
            if not name:
                continue
            calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=raw.get("input")))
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
    args = call.arguments or {}
    return any(bool(args.get(n)) for n in names)


def grade_chain(calls: Sequence[ToolCall], spec: ChainSpec) -> ChainResult:
    """Score one run's calls against ``spec``.

    A step counts only if it happened at or after the FIRST entry call. A
    `fact_claims` that precedes every `fact_search` cannot be citing one, and
    crediting it would let an unrelated earlier call paper over an abandoned
    chain.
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
    for step in spec.steps:
        satisfied = any(_bare(c.name) in step.tools for c in in_chain) or any(
            _truthy_inline(c, step.inline_arguments) for c in in_chain
        )
        (reached if satisfied else missing).append(step.label)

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
