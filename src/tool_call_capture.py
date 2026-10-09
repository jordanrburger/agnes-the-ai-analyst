from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolCall:
    """One tool invocation observed in a run, in the order it happened.

    Lives here rather than in `tool_chain` because it is a RECORD field --
    what the run captured -- while the chain grading that reads it is one
    consumer among several (a per-tool frequency table needs the calls and no
    chain at all). `ordinal` counts across the whole run, not per message: a
    chain routinely spans several assistant turns.

    `arguments` is the call's raw input dict when the transport exposed it,
    `None` when it did not. The distinction matters -- a step that can be
    satisfied by an argument (`include_claims`) must not be graded as absent
    merely because arguments were never captured.
    """

    name: str
    ordinal: int
    arguments: dict[str, Any] | None = None


class MalformedTranscript(ValueError):
    """The payload's STRUCTURE is unreadable, so what the run called is unknown.

    Raised rather than returning a short list, because the two are different
    answers and this module's whole discipline rests on keeping them apart:
    `[]` asserts the agent called nothing, which grades as an abandoned chain.
    `fetch_tool_calls` turns this into the honest `None` (unobserved).

    The line is drawn at CONTAINERS -- a row that is not an object, or a
    ``parts``/``tool_calls`` that is present but not a list. Inside a
    well-formed list, an entry that is simply not a usable tool call (a text
    part, a non-object, one with no name) is skipped as before: that is a
    readable payload that happens to hold no call there.
    """


def _arguments(raw: dict[str, Any]) -> dict[str, Any] | None:
    """The call's arguments, under whichever key the payload used.

    ``args`` FIRST, because that is what Agnes actually persists and serves:
    `app/chat/message_parts.py::build_message_parts` writes
    ``{"type": "tool", "tool": ..., "args": {...}}`` and its
    ``parts_to_tool_calls`` projection keeps the same key. Reading only
    ``input`` -- as this did until #2531's review -- left every live argument
    ``None``, which silently disabled the whole inline-evidence shortcut:
    `graph_edges(include_claims=1)` graded as a MISSING citation, manufacturing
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

    Raises :class:`MalformedTranscript` when the payload's structure is
    unreadable -- see that class for where the line sits and why it is not a
    silently short list.
    """
    calls: list[ToolCall] = []
    for message in messages:
        if not isinstance(message, dict):
            raise MalformedTranscript(f"transcript row is {type(message).__name__}, not an object")
        parts = message.get("parts")
        if parts is not None and not isinstance(parts, list):
            raise MalformedTranscript(f"`parts` is {type(parts).__name__}, not a list")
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
                calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=_arguments(part)))
            continue
        raw_calls = message.get("tool_calls")
        if raw_calls is not None and not isinstance(raw_calls, list):
            raise MalformedTranscript(f"`tool_calls` is {type(raw_calls).__name__}, not a list")
        for raw in raw_calls or []:
            if not isinstance(raw, dict):
                continue
            name = raw.get("name") or raw.get("tool")
            if not name:
                continue
            calls.append(ToolCall(name=str(name), ordinal=len(calls), arguments=_arguments(raw)))
    return calls


AGNES_TOOL_PREFIX = "mcp__agnes__"


def bare_tool_name(name: str) -> str:
    return name.removeprefix(AGNES_TOOL_PREFIX)


def extract_tool_results(messages: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, dict):
            raise MalformedTranscript(f"transcript row is {type(message).__name__}, not an object")
        parts = message.get("parts")
        if parts is not None and not isinstance(parts, list):
            raise MalformedTranscript(f"`parts` is {type(parts).__name__}, not a list")
        for part in parts or []:
            if not isinstance(part, dict) or part.get("type") != "tool":
                continue
            if part.get("state") != "output-available" or part.get("is_error"):
                continue
            name = part.get("tool") or part.get("name")
            if name:
                results.append({"tool": str(name), "result": part.get("result"), "is_error": False})
    return results
