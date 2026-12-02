from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Any

from app.chat.artifact_sources import _result_json, _text_of_blocks
from app.chat.tool_approvals import AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER
from src.brain_score.grading.numbers import find_amounts
from src.brain_score.types import ToolResult
from src.tool_call_capture import extract_tool_parts

_SERVERS = frozenset({AGNES_MCP_SERVER, FOUNDATION_MCP_SERVER, HOST_MCP_SERVER})
_NUMERIC = re.compile(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")
_STAMP = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?"
    r"|(?<![\d.,])\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?![\d:])"
)
_FENCE = re.compile(r"<<<[^\n]*")
_DRY_FLAG = re.compile(r"(?<!\S)--dry-run(?![\w-])")
_REPORTING_NAMES = frozenset({"date", "datum"})
_REPORTING_ENDINGS = ("year", "fiscalyear", "fy", "period", "month", "quarter", "rok", "obdobi", "mesic")
_INCIDENTAL_WORDS = ("date", "datum", "den")
_SEPARATORS = re.compile(r"[_\-\s]+")
REPORTING = "reporting"
INCIDENTAL = "incidental"
RowPeriod = tuple[str, int | None, str]
_ISO_PERIOD = re.compile(r"((?:19|20)\d{2})(?:-(0[1-9]|1[0-2])(?:-\d{2}(?:[T ][\d:.]+(?:Z|[+-]\d{2}:?\d{2})?)?)?)?")
DOCUMENT_READS = frozenset(
    {"knowledge_search", "brain_page", "knowledge_repository_read", "shared_knowledge_read", "collection_file_read"}
)
DOCUMENT_TEXT_FIELDS = frozenset({"text", "snippet", "content", "description", "definition"})


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def _name(raw: str) -> str:
    parts = raw.split("__", 2)
    if len(parts) == 3 and parts[0] == "mcp" and parts[1] in _SERVERS and parts[2]:
        return parts[2]
    return raw


def _text(result: Any) -> str:
    if result is None:
        return ""
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        return _text_of_blocks(result) or canonical_json(result)
    return canonical_json(result)


def _str(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (str, int)):
        return str(value) or None
    return None


def _ids(name: str, data: dict[str, Any]) -> dict[str, str]:
    if name == "certified_query_run":
        block = data.get("certification")
        cert = block if isinstance(block, dict) else {}
        found = {
            "certified_query_id": _str(data.get("id")),
            "certification_state": _str(cert.get("state")),
            "definition_hash": _str(cert.get("definition_hash")),
            "row_scope": canonical_json(data["row_scope"]) if data.get("row_scope") is not None else None,
        }
    elif name == "metric_get":
        block = data.get("approval")
        approval = block if isinstance(block, dict) else {}
        found = {
            "metric_id": _str(data.get("id")),
            "approval_state": _str(approval.get("state")),
            "definition_hash": _str(approval.get("definition_hash")),
        }
    elif name == "query":
        found = {"row_scope": canonical_json(data["row_scope"]) if data.get("row_scope") is not None else None}
    else:
        return {}
    return {key: value for key, value in found.items() if value is not None}


def build_trace(messages: Iterable[dict]) -> list[ToolResult]:
    trace: list[ToolResult] = []
    for part in extract_tool_parts(messages):
        name = _name(part["tool"])
        data = _result_json(part["result"])
        trace.append(
            ToolResult(
                name=name,
                args=part["args"],
                ok=part["ok"],
                result_text=canonical_json(data) if data else _text(part["result"]),
                ids=_ids(name, data),
            )
        )
    return trace


def _params(item: ToolResult) -> dict[str, Any]:
    if item.name == "certified_query_run" and isinstance(item.args.get("params"), dict):
        return dict(item.args["params"])
    sql = item.args.get("sql")
    if item.name == "query" and isinstance(sql, str) and sql.strip():
        return {"sql": " ".join(sql.split()).rstrip(";").rstrip()}
    return {}


def _terms(item: ToolResult) -> list[str]:
    query = item.args.get("query")
    if item.name == "glossary_search" and isinstance(query, str) and query.strip():
        return [query.strip()]
    return []


def trace_summary(trace: list[ToolResult]) -> list[dict]:
    return [
        {"tool": item.name, "ok": item.ok, "ids": dict(item.ids), "params": _params(item), "terms": _terms(item)}
        for item in trace
    ]


def definition_keys(trace: list[ToolResult]) -> list[str]:
    keys: list[str] = []
    for item in trace:
        if not item.ok:
            continue
        if item.name == "certified_query_run" and item.ids.get("certified_query_id"):
            keys.append(f"certified_query:{item.ids['certified_query_id']}")
        elif item.name == "metric_get" and item.ids.get("metric_id"):
            keys.append(f"metric:{item.ids['metric_id']}")
    return list(dict.fromkeys(keys))


def _amounts(text: str) -> list[Decimal]:
    out: list[Decimal] = []
    for a in find_amounts(_STAMP.sub(" ", _FENCE.sub(" ", text))):
        out.append(a.value)
        if a.alt_value is not None:
            out.append(a.alt_value)
    return out


def _leaves(value: Any, out: list[Decimal]) -> None:
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, (int, float)):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return
        if number.is_finite():
            out.append(number)
    elif isinstance(value, str):
        stripped = value.strip()
        if _NUMERIC.fullmatch(stripped):
            out.append(Decimal(stripped))
        else:
            out.extend(_amounts(value))
    elif isinstance(value, dict):
        for item in value.values():
            _leaves(item, out)
    elif isinstance(value, list):
        for item in value:
            _leaves(item, out)


def _parsed(result_text: str) -> Any:
    try:
        return json.loads(result_text)
    except ValueError:
        return None


def result_numbers(result_text: str) -> list[Decimal]:
    parsed = _parsed(result_text)
    if parsed is None:
        return _amounts(result_text)
    out: list[Decimal] = []
    _leaves(parsed, out)
    return out


def _text_fields(value: Any, out: list[Decimal]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if key in DOCUMENT_TEXT_FIELDS and isinstance(item, str):
                out.extend(_amounts(item))
            else:
                _text_fields(item, out)
    elif isinstance(value, list):
        for item in value:
            _text_fields(item, out)


def is_dry_run(item: ToolResult) -> bool:
    if item.args.get("dry_run") is True:
        return True
    command = item.args.get("command")
    if item.name == "Bash" and isinstance(command, str) and _DRY_FLAG.search(command):
        return True
    parsed = _parsed(item.result_text)
    return isinstance(parsed, dict) and parsed.get("dry_run") is True


def _column_names(parsed: dict[str, Any]) -> list[str | None]:
    columns = parsed.get("columns")
    if not isinstance(columns, list):
        return []
    return [
        c if isinstance(c, str) else str(c["name"]) if isinstance(c, dict) and c.get("name") else None for c in columns
    ]


def _column_kind(name: str) -> str | None:
    folded = "".join(ch for ch in unicodedata.normalize("NFKD", name) if not unicodedata.combining(ch)).lower()
    key = _SEPARATORS.sub("", folded)
    if key in _REPORTING_NAMES or key.endswith(_REPORTING_ENDINGS):
        return REPORTING
    return INCIDENTAL if any(word in folded for word in _INCIDENTAL_WORDS) else None


def _cell_period(name: str | None, value: Any, wide: bool) -> RowPeriod | None:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    found = _ISO_PERIOD.fullmatch(str(value).strip())
    if found is None:
        return None
    month = int(found.group(2)) if found.group(2) else None
    kind = _column_kind(name) if name is not None else REPORTING if month is not None or wide else None
    return (found.group(1), month, kind) if kind is not None else None


def result_rows(item: ToolResult) -> list[tuple[list[Decimal], list[RowPeriod]]]:
    if not item.ok or item.name not in ("query", "certified_query_run") or is_dry_run(item):
        return []
    parsed = _parsed(item.result_text)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("rows"), list):
        return []
    names = _column_names(parsed)
    out: list[tuple[list[Decimal], list[RowPeriod]]] = []
    for row in parsed["rows"]:
        if isinstance(row, dict):
            cells: list[tuple[str | None, Any]] = [(str(k), v) for k, v in row.items()]
        elif isinstance(row, list):
            cells = [(names[i] if i < len(names) else None, v) for i, v in enumerate(row)]
        else:
            cells = [(None, row)]
        numbers: list[Decimal] = []
        periods: list[RowPeriod] = []
        for name, value in cells:
            period = _cell_period(name, value, len(cells) > 1)
            if period is not None:
                periods.append(period)
            else:
                _leaves(value, numbers)
        out.append((numbers, periods))
    return out


def tool_numbers(item: ToolResult) -> list[Decimal]:
    if not item.ok:
        return []
    parsed = _parsed(item.result_text)
    out: list[Decimal] = []
    if item.name in ("query", "certified_query_run"):
        if isinstance(parsed, dict) and not is_dry_run(item):
            _leaves(parsed.get("rows"), out)
        return out
    if item.name in DOCUMENT_READS:
        _text_fields(parsed, out)
        return out
    if item.name != "Bash" or is_dry_run(item):
        return out
    if isinstance(parsed, dict) and "rows" in parsed:
        _leaves(parsed["rows"], out)
    elif isinstance(parsed, dict) and isinstance(parsed.get("stdout"), str):
        out.extend(_amounts(parsed["stdout"]))
    elif not isinstance(parsed, dict):
        out.extend(result_numbers(item.result_text))
    return out
