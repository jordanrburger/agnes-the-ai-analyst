from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from src.brain_score.grading.answer import lone_figure, stated_values
from src.brain_score.grading.numbers import Amount, readings, rounded_match
from src.brain_score.grading.path import period_numbers, support_value, trusted_calls
from src.brain_score.grading.trace import canonical_json, trace_summary
from src.brain_score.types import Checks, ExpectedValue, ToolResult

_RETURNED_MAX = 2000


def _hits(a: Amount, v: ExpectedValue) -> bool:
    return any(abs(r - v.value) <= v.tolerance for r in readings(a)) or rounded_match(a, v.value)


def _new_value(a: Amount, item: ToolResult, period: str | None) -> Decimal | None:
    found = {support_value(a, n, Decimal(0)) for n in period_numbers(item, period)}
    found.discard(None)
    return found.pop() if len(found) == 1 else None


def _entries(last_right: dict) -> list[dict[str, Any]]:
    tools = last_right.get("tools")
    if not isinstance(tools, list):
        return []
    return [e for e in tools if isinstance(e, dict) and e.get("ok") is True and isinstance(e.get("ids"), dict)]


def _hashes(entries: list[dict[str, Any]]) -> dict[str, str]:
    out: dict[str, str] = {}
    for e in entries:
        ids, digest = e["ids"], e["ids"].get("definition_hash")
        if e.get("tool") == "certified_query_run" and ids.get("certified_query_id") and digest:
            out[f"certified_query:{ids['certified_query_id']}"] = digest
        elif e.get("tool") == "metric_get" and ids.get("metric_id") and digest:
            out[f"metric:{ids['metric_id']}"] = digest
    return out


def _same_call(entry: dict[str, Any], tool: str, params: dict[str, Any], row_scope: str | None) -> bool:
    return (
        entry.get("tool") == tool
        and canonical_json(entry.get("params") or {}) == canonical_json(params)
        and entry["ids"].get("row_scope") == row_scope
    )


def _matches_last(
    definition: dict[str, str], params: dict[str, Any], row_scope: str | None, entries: list[dict[str, Any]]
) -> bool:
    kind, ident, digest = definition["kind"], definition["id"], definition["definition_hash"]
    if kind == "certified_query":
        return any(
            _same_call(e, "certified_query_run", params, row_scope)
            and e["ids"].get("certified_query_id") == ident
            and e["ids"].get("definition_hash") == digest
            for e in entries
        )
    for j, e in enumerate(entries):
        if e.get("tool") == "metric_get" and e["ids"].get("metric_id") == ident:
            if e["ids"].get("definition_hash") == digest and any(
                _same_call(later, "query", params, row_scope) for later in entries[j + 1 :]
            ):
                return True
    return False


def _plain(value: Decimal) -> str:
    return format(value.normalize(), "f")


def detect_drift(trace: list[ToolResult], answer: str, checks: Checks, last_right: dict | None) -> dict | None:
    if last_right is None or len(checks.values) != 1:
        return None
    v = checks.values[0]
    stated = stated_values(answer, checks)
    if not stated and (lone := lone_figure(answer, checks)) is not None:
        stated = [lone]
    if len(stated) != 1 or _hits(stated[0], v):
        return None
    amount = stated[0]
    entries = _entries(last_right)
    trusted = trusted_calls(trace, (None, None), _hashes(entries))
    for index in sorted(trusted):
        item = trace[index]
        new_value = _new_value(amount, item, v.period)
        if new_value is None or abs(new_value - v.value) <= v.tolerance:
            continue
        params = trace_summary([item])[0]["params"]
        row_scope = item.ids.get("row_scope")
        if not _matches_last(trusted[index], params, row_scope, entries):
            continue
        definition = trusted[index]
        return {
            "label": v.label,
            "old_value": str(v.value),
            "new_value": _plain(new_value),
            "new_value_text": amount.raw,
            "unit": v.unit,
            "period": v.period,
            "kind": definition["kind"],
            "id": definition["id"],
            "definition_hash": definition["definition_hash"],
            "params": params,
            "row_scope": json.loads(row_scope) if row_scope is not None else None,
            "returned_text": item.result_text[:_RETURNED_MAX],
            "tool_index": index,
        }
    return None
