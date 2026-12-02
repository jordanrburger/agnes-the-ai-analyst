from __future__ import annotations

import json
import re
import shlex
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from src.brain_score.grading.answer import lone_figure, same_period, stated_values
from src.brain_score.grading.numbers import Amount, find_amounts, half_unit, mentions_word, readings, rounded_match
from src.brain_score.grading.trace import REPORTING, DOCUMENT_READS, is_dry_run, result_rows, tool_numbers
from src.brain_score.types import Checks, PathGrade, ToolResult

_TABLE = re.compile(r"\b(?:from|join)\s+([A-Za-z_\"`\[][\w.\"`\[\]]*)", re.IGNORECASE)
_AGNES_QUERY = re.compile(r"agnes\s+query(?!\S)")
_SOURCE_KEYS = ("title", "path", "name")


def _named(trusted_path: Mapping[str, Any] | None) -> tuple[str | None, str | None]:
    if not trusted_path:
        return None, None
    if trusted_path.get("certified_query_id"):
        return "certified_query", str(trusted_path["certified_query_id"])
    if trusted_path.get("metric_id"):
        return "metric", str(trusted_path["metric_id"])
    kind, ident = trusted_path.get("kind"), trusted_path.get("id")
    if kind in ("certified_query", "metric") and ident:
        return str(kind), str(ident)
    return None, None


def _bash_sql(item: ToolResult) -> str | None:
    command = item.args.get("command")
    if item.name != "Bash" or not isinstance(command, str):
        return None
    stripped = command.strip()
    if not _AGNES_QUERY.match(stripped):
        return None
    rest = _AGNES_QUERY.sub("", stripped, count=1)
    try:
        return " ".join(shlex.split(rest))
    except ValueError:
        return rest


def _tables(sql: str) -> list[str]:
    out: list[str] = []
    for match in _TABLE.finditer(sql):
        segment = match.group(1).split(".")[-1].strip('"`[]')
        if segment:
            out.append(segment)
    return out


def _query_tables(item: ToolResult) -> list[str]:
    sql = item.args.get("sql")
    return _tables(sql) if isinstance(sql, str) else []


def _metric_tables(item: ToolResult) -> set[str]:
    data = _json(item.result_text)
    if not isinstance(data, dict):
        return set()
    raw = [data.get("table_name")]
    if isinstance(data.get("tables"), list):
        raw += data["tables"]
    return {t.split(".")[-1].strip('"`[]').lower() for t in raw if isinstance(t, str) and t.strip()}


def _slug_names(slug: str) -> list[str]:
    spaced = " ".join(slug.replace("-", " ").replace("_", " ").split())
    return list(dict.fromkeys(n for n in (slug, spaced) if n))


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _document_names(value: Any, out: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in _SOURCE_KEYS and isinstance(item, str):
                out.append(item)
            else:
                _document_names(item, out)
    elif isinstance(value, list):
        for item in value:
            _document_names(item, out)


def _sources(trace: list[ToolResult]) -> dict[int, list[str]]:
    sources: dict[int, list[str]] = {}
    metric_ids: list[str] = []
    for i, item in enumerate(trace):
        if not item.ok or is_dry_run(item):
            continue
        names: list[str] = []
        if item.name == "metric_get" and item.ids.get("metric_id"):
            metric_ids.append(item.ids["metric_id"])
            continue
        if item.name == "query":
            names = _query_tables(item) + metric_ids
        elif item.name == "certified_query_run":
            data = _json(item.result_text)
            if isinstance(data, dict):
                if isinstance(data.get("title"), str) and data["title"]:
                    names.append(data["title"])
                if isinstance(data.get("slug"), str):
                    names += _slug_names(data["slug"])
        elif item.name in DOCUMENT_READS:
            _document_names(_json(item.result_text), names)
        else:
            sql_text = _bash_sql(item)
            if sql_text is None:
                continue
            names = _tables(sql_text)
        sources[i] = names
    return sources


def trusted_calls(
    trace: list[ToolResult], named: tuple[str | None, str | None], current: Mapping[str, str]
) -> dict[int, dict[str, str]]:
    kind, ident = named
    trusted: dict[int, dict[str, str]] = {}
    metrics: list[tuple[dict[str, str], set[str]]] = []
    for i, item in enumerate(trace):
        if not item.ok or is_dry_run(item):
            continue
        if item.name == "certified_query_run":
            cq = item.ids.get("certified_query_id")
            digest = item.ids.get("definition_hash")
            if (
                cq
                and digest
                and item.ids.get("certification_state") == "certified"
                and current.get(f"certified_query:{cq}") == digest
                and kind in (None, "certified_query")
                and ident in (None, cq)
            ):
                trusted[i] = {"kind": "certified_query", "id": cq, "definition_hash": digest}
        elif item.name == "metric_get":
            mid = item.ids.get("metric_id")
            digest = item.ids.get("definition_hash")
            if (
                mid
                and digest
                and item.ids.get("approval_state") == "approved"
                and current.get(f"metric:{mid}") == digest
                and kind in (None, "metric")
                and ident in (None, mid)
            ):
                metrics.append(({"kind": "metric", "id": mid, "definition_hash": digest}, _metric_tables(item)))
        elif item.name == "query":
            read = {t.lower() for t in _query_tables(item)}
            for definition, tables in reversed(metrics):
                if not tables or tables & read:
                    trusted[i] = definition
                    break
    return trusted


def _tolerance(a: Amount, checks: Checks) -> Decimal:
    hits = [v.tolerance for v in checks.values if any(abs(c - v.value) <= v.tolerance for c in readings(a))]
    return max(hits, default=Decimal(0))


def support_value(a: Amount, n: Decimal, tolerance: Decimal) -> Decimal | None:
    gap = max(tolerance, half_unit(a))
    for target in (n, n * 100) if a.percent else (n,):
        if any(abs(stated - target) <= gap for stated in readings(a)):
            return target
        if (a.value < 0) == (target < 0) and rounded_match(a, target):
            return target
    return None


def period_numbers(item: ToolResult, period: str | None) -> list[Decimal]:
    rows = result_rows(item)
    if not period or not rows:
        return tool_numbers(item)
    kept: list[Decimal] = []
    for numbers, periods in rows:
        matched = [same_period(year, month, period) for year, month, _ in periods]
        if any(kind == REPORTING and not ok for (_, _, kind), ok in zip(periods, matched)):
            continue
        if len(rows) == 1 or any(matched):
            kept.extend(numbers)
    return kept


def _supported(a: Amount, numbers: list[Decimal], tolerance: Decimal) -> bool:
    return any(support_value(a, n, tolerance) is not None for n in numbers)


def _candidates_of(answer: str, checks: Checks) -> list[Amount]:
    if checks.values:
        return stated_values(answer, checks)
    return [a for a in find_amounts(answer) if not a.is_year]


def classify_path(
    trace: list[ToolResult],
    answer: str,
    checks: Checks,
    trusted_path: dict | None,
    current_definition_hashes: Mapping[str, str],
) -> PathGrade:
    candidates = _candidates_of(answer, checks)
    evidence: dict[str, Any] = {
        "supported_by": [],
        "unsupported": [],
        "definition": None,
        "glossary_terms": [
            item.args["query"]
            for item in trace
            if item.name == "glossary_search" and isinstance(item.args.get("query"), str)
        ],
        "steps": len(trace),
    }
    sources = _sources(trace)
    trusted = trusted_calls(trace, _named(trusted_path), current_definition_hashes)
    numbers = {i: tool_numbers(trace[i]) for i in sources}
    lone = lone_figure(answer, checks) if not candidates else None
    period = checks.values[0].period if lone is not None else None
    if lone is not None and any(
        _supported(lone, period_numbers(trace[i], period), _tolerance(lone, checks)) for i in trusted
    ):
        candidates = [lone]
    if not candidates:
        return PathGrade("none", evidence)
    support = [[i for i in sources if _supported(a, numbers[i], _tolerance(a, checks))] for a in candidates]
    evidence["unsupported"] = [a.raw for a, found in zip(candidates, support) if not found]
    trusted_support = [[i for i in found if i in trusted] for found in support]
    if all(trusted_support):
        used = sorted({i for found in trusted_support for i in found})
        evidence["supported_by"] = used
        evidence["definition"] = dict(trusted[used[0]])
        return PathGrade("trusted", evidence)
    used = sorted({i for found in support for i in found})
    evidence["supported_by"] = used
    named = any(mentions_word(answer, name) for i in used for name in sources[i])
    if all(support) and named:
        return PathGrade("sourced", evidence)
    return PathGrade("improvised", evidence)
