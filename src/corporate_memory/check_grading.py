from __future__ import annotations

import json
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from src.corporate_memory.check_expect import CheckExpect, normalise_text
from src.corporate_memory.check_judge import Judge, JudgeError
from src.tool_call_capture import ToolCall, bare_tool_name

METRIC_LOOKUP_TOOLS = frozenset({"metric_get", "get_semantic_context", "semantic_model_get", "Bash"})


@dataclass(frozen=True)
class AttemptGrade:
    passed: bool
    matched: dict[str, list[str]]
    missed: dict[str, list[str]]
    grounded: bool | None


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


def _states(
    expect: CheckExpect, *, question: str, answer: str, judge: Judge | None, subject_id: str | None
) -> list[tuple[str, bool]]:
    if not expect.must_state:
        return []
    if judge is None:
        raise JudgeError("no_judge")
    return [
        (expect.must_state, judge(question=question, claim=expect.must_state, answer=answer, subject_id=subject_id))
    ]


def grade_attempt(
    expect: CheckExpect,
    *,
    answer: str,
    tool_calls: Sequence[ToolCall],
    tool_results: Sequence[dict],
    delivered_ids: Collection[str],
    question: str = "",
    judge: Judge | None = None,
    subject_id: str | None = None,
) -> AttemptGrade:
    text = normalise_text(answer)
    checks = {
        "must_contain": [(lit, normalise_text(lit) in text) for lit in expect.must_contain],
        "must_not_contain": [(lit, normalise_text(lit) not in text) for lit in expect.must_not_contain],
        "must_state": _states(expect, question=question, answer=answer, judge=judge, subject_id=subject_id),
        "tables": [(t, _table_touched(t, tool_calls)) for t in expect.tables],
        "metrics": [(m, _metric_looked_up(m, tool_calls)) for m in expect.metrics],
    }
    matched = {key: [v for v, ok in pairs if ok] for key, pairs in checks.items()}
    missed = {key: [v for v, ok in pairs if not ok] for key, pairs in checks.items()}
    return AttemptGrade(
        passed=not any(missed.values()),
        matched=matched,
        missed=missed,
        grounded=_grounded(expect, tool_results, delivered_ids),
    )
