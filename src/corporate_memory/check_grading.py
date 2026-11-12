from __future__ import annotations

import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from src.anonymization import redact_contact_details
from src.corporate_memory.check_expect import CheckExpect, normalise_text
from src.corporate_memory.check_judge import Judge, JudgeError
from src.tool_call_capture import ToolCall, bare_tool_name

SHOWN_ANSWER_CHARS = 4000
METRIC_LOOKUP_TOOLS = frozenset({"metric_get", "get_semantic_context", "semantic_model_get", "Bash"})


@dataclass(frozen=True)
class AttemptGrade:
    passed: bool
    matched: dict[str, list[str]]
    missed: dict[str, list[str]]
    grounded: bool | None
    literal: dict[str, list[str]]


def _args_text(call: ToolCall) -> str:
    return json.dumps(call.arguments or {}, sort_keys=True, default=str)


def _table_touched(table: str, calls: Sequence[ToolCall]) -> bool:
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(table)}(?![A-Za-z0-9_])", re.IGNORECASE)
    return any(pattern.search(_args_text(call)) for call in calls)


def _metric_looked_up(metric: str, calls: Sequence[ToolCall]) -> bool:
    return any(bare_tool_name(c.name) in METRIC_LOOKUP_TOOLS and metric in _args_text(c) for c in calls)


def _ids_in(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        if isinstance(value.get("id"), str):
            found.add(value["id"])
        for nested in value.values():
            found |= _ids_in(nested)
    elif isinstance(value, list):
        for nested in value:
            found |= _ids_in(nested)
    return found


def _grounded(expect: CheckExpect, results: Sequence[dict], delivered: Collection[str]) -> bool | None:
    source = expect.expected_source
    if not source or "memory_item" not in source:
        return None
    wanted = source["memory_item"]
    return wanted in delivered or any(wanted in _ids_in(r.get("result")) for r in results)


def shown_answer(answer: str) -> str:
    return redact_contact_details(str(answer or "").strip())[:SHOWN_ANSWER_CHARS]


def expected_claim(expect: CheckExpect) -> str | None:
    if expect.must_state:
        return expect.must_state
    if expect.must_contain:
        return "; ".join(expect.must_contain)
    return None


def _require(judge: Judge | None) -> Judge:
    if judge is None:
        raise JudgeError("no_judge")
    return judge


def _states(
    expect: CheckExpect, *, question: str, answer: str, judge: Judge | None, session_id: str | None
) -> list[tuple[str, bool]]:
    claim = expected_claim(expect)
    if claim is None:
        return []
    verdict = _require(judge)(question=question, claim=claim, answer=answer, session_id=session_id)
    return [(claim, verdict)]


def _avoids(
    forbidden: Sequence[str], *, question: str, answer: str, judge: Judge | None, session_id: str | None
) -> list[tuple[str, bool]]:
    return [
        (lit, not _require(judge)(question=question, claim=lit, answer=answer, session_id=session_id))
        for lit in forbidden
    ]


def tools_text(calls: Sequence[ToolCall]) -> str:
    from src.corporate_memory.check_judge import MAX_TOOL_ARGS_CHARS, MAX_TOOL_LINES

    return "\n".join(
        f"- {bare_tool_name(call.name)} {_args_text(call)[:MAX_TOOL_ARGS_CHARS]}" for call in calls[:MAX_TOOL_LINES]
    )


def _meets(
    expect: CheckExpect,
    *,
    question: str,
    answer: str,
    tool_calls: Sequence[ToolCall],
    judge: Judge | None,
    session_id: str | None,
) -> list[tuple[str, bool]]:
    if not expect.rubric:
        return []
    grader = _require(judge)
    tools = tools_text(tool_calls)
    return [
        (c, grader.meets(question=question, criterion=c, answer=answer, tools=tools, session_id=session_id))
        for c in expect.rubric
    ]


def _literal_report(expect: CheckExpect, text: str) -> dict[str, list[str]]:
    return {
        "must_contain_found": [lit for lit in expect.must_contain if normalise_text(lit) in text],
        "must_contain_missing": [lit for lit in expect.must_contain if normalise_text(lit) not in text],
        "must_not_contain_found": [lit for lit in expect.must_not_contain if normalise_text(lit) in text],
    }


def grade_attempt(
    expect: CheckExpect,
    *,
    answer: str,
    tool_calls: Sequence[ToolCall],
    tool_results: Sequence[dict],
    delivered_ids: Collection[str],
    question: str = "",
    judge: Judge | None = None,
    session_id: str | None = None,
) -> AttemptGrade:
    text = normalise_text(answer)
    literal = _literal_report(expect, text)
    checks = {
        "must_state": _states(expect, question=question, answer=answer, judge=judge, session_id=session_id),
        "must_not_state": _avoids(
            literal["must_not_contain_found"], question=question, answer=answer, judge=judge, session_id=session_id
        ),
        "tables": [(t, _table_touched(t, tool_calls)) for t in expect.tables],
        "metrics": [(m, _metric_looked_up(m, tool_calls)) for m in expect.metrics],
        "rubric": _meets(
            expect, question=question, answer=answer, tool_calls=tool_calls, judge=judge, session_id=session_id
        ),
    }
    matched = {key: [v for v, ok in pairs if ok] for key, pairs in checks.items()}
    missed = {key: [v for v, ok in pairs if not ok] for key, pairs in checks.items()}
    return AttemptGrade(
        passed=not any(missed.values()),
        matched=matched,
        missed=missed,
        grounded=_grounded(expect, tool_results, delivered_ids),
        literal=literal,
    )
