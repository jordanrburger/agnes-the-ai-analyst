from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

from src.artifacts.errors import ArtifactError

MAX_SELECTOR = 300
MAX_QUERY = 64
MAX_FIELD = 200
MAX_KEY = 200
MAX_TEXT = 200
MAX_VALUE_CHARS = 400
SOURCES = frozenset({"component", "author", "static"})
FORMATS = frozenset({"number", "percent", "currency", "text"})
STATES = ("resolved", "ambiguous", "incomplete", "expired", "refused", "not_found")
VERDICTS = ("verified", "mismatch", "unverified")
RESULT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_FIELDS = frozenset({"selector", "query", "result", "key_field", "key", "field", "format", "source", "text"})
_NUMBER_TOKEN = re.compile(r"\d[\d.,'’   ]*\d|\d")
_GROUP_SPACES = re.compile(r"[\s  '’]")
_NUMERIC_TEXT = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_NULL_TEXT = frozenset({"", "—", "-", "null"})


class BindingInvalid(ValueError):
    pass


Key = str | int | float | bool | None


@dataclass(frozen=True)
class CellBinding:
    query: str
    field: str
    source: str = "author"
    selector: str = ""
    result: str | None = None
    key_field: str | None = None
    key: Key = None
    format: str | None = None
    text: str = ""

    def descriptor(self) -> dict[str, Any]:
        return {
            "selector": self.selector,
            "query": self.query,
            "result": self.result,
            "key_field": self.key_field,
            "key": self.key,
            "field": self.field,
            "format": self.format,
            "source": self.source,
            "text": self.text,
        }


@dataclass(frozen=True)
class _Fetched:
    state: str
    reason: str | None
    columns: list[str]
    rows: list[Any]
    truncated: bool


def _name(value: Any, max_len: int, *, required: bool) -> str | None:
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip() or len(value) > max_len:
        raise BindingInvalid("name")
    return value


def _key(value: Any) -> Key:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise BindingInvalid("key")
        return value
    if isinstance(value, str) and len(value) <= MAX_KEY:
        return value
    raise BindingInvalid("key")


def _short_text(value: Any, max_len: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > max_len:
        raise BindingInvalid("text")
    return value


def parse_binding(raw: Any) -> CellBinding:
    if not isinstance(raw, dict) or not set(raw) <= _FIELDS:
        raise BindingInvalid("shape")
    query = _name(raw.get("query"), MAX_QUERY, required=True)
    field = _name(raw.get("field"), MAX_FIELD, required=True)
    assert query is not None and field is not None
    source = raw.get("source", "author")
    if source not in SOURCES:
        raise BindingInvalid("source")
    result = raw.get("result")
    if result is not None and (not isinstance(result, str) or not RESULT_ID.match(result)):
        raise BindingInvalid("result")
    if source == "static" and result is not None:
        raise BindingInvalid("result")
    fmt = raw.get("format")
    if fmt is not None and fmt not in FORMATS:
        raise BindingInvalid("format")
    return CellBinding(
        query=query,
        field=field,
        source=source,
        selector=_short_text(raw.get("selector"), MAX_SELECTOR),
        result=result,
        key_field=_name(raw.get("key_field"), MAX_FIELD, required=False),
        key=_key(raw.get("key")),
        format=fmt,
        text=_short_text(raw.get("text"), MAX_TEXT),
    )


def _column_names(columns: Any) -> list[str]:
    return [str(c.get("name") if isinstance(c, dict) else c) for c in columns or []]


def _cell(row: Any, index: int) -> Any:
    if isinstance(row, (list, tuple)) and 0 <= index < len(row):
        return row[index]
    return None


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(value) else None
    if isinstance(value, str) and _NUMERIC_TEXT.match(value.strip()):
        parsed = float(value.strip())
        return parsed if math.isfinite(parsed) else None
    return None


def same_key(cell: Any, key: Key) -> bool:
    if key is None:
        return cell is None
    if isinstance(key, bool) or isinstance(cell, bool):
        return isinstance(key, bool) and isinstance(cell, bool) and key == cell
    if isinstance(key, (int, float)):
        number = None if isinstance(cell, str) else _as_number(cell)
        return number is not None and number == float(key)
    if isinstance(cell, str):
        return cell == key
    number = _as_number(cell)
    wanted = _as_number(key)
    return number is not None and wanted is not None and number == wanted


def locate(columns: Any, rows: list[Any], truncated: bool, binding: CellBinding) -> tuple[str, str | None, Any]:
    names = _column_names(columns)
    if binding.field not in names:
        return "not_found", "field_not_in_result", None
    field = names.index(binding.field)
    if binding.key_field is None:
        if binding.key is not None:
            return "ambiguous", "key_without_key_field", None
        if len(rows) == 1 and not truncated:
            return "resolved", None, _cell(rows[0], field)
        if not rows:
            return ("incomplete", "result_truncated", None) if truncated else ("not_found", "no_rows", None)
        return "ambiguous", "several_rows_without_key", None
    if binding.key_field not in names:
        return "not_found", "key_field_not_in_result", None
    key_index = names.index(binding.key_field)
    hits = [row for row in rows if same_key(_cell(row, key_index), binding.key)]
    if len(hits) > 1:
        return "ambiguous", "duplicate_key", None
    if hits:
        return "resolved", None, _cell(hits[0], field)
    if truncated:
        return "incomplete", "result_truncated", None
    return "not_found", "key_not_in_result", None


def _readings(text: str) -> list[tuple[float, int]]:
    match = _NUMBER_TOKEN.search(text)
    if match is None:
        return []
    negative = any(mark in text[: match.start()] for mark in ("-", "−")) or text.strip().startswith("(")
    body = _GROUP_SPACES.sub("", match.group(0))
    seps = [ch for ch in body if ch in ".,"]
    sign = -1.0 if negative else 1.0
    if not seps:
        return [(sign * float(body), 0)]
    out: list[tuple[float, int]] = []
    last = max(body.rfind("."), body.rfind(","))
    decimal = body[last]
    group = "," if decimal == "." else "."
    head, tail = body[:last], body[last + 1 :]
    if body.count(decimal) == 1 and all(ch == group for ch in seps[:-1]) and tail.isdigit():
        out.append((sign * float(head.replace(group, "") + "." + tail), len(tail)))
    parts = re.split(r"[.,]", body)
    if len(set(seps)) == 1 and all(len(part) == 3 for part in parts[1:]) and 1 <= len(parts[0]) <= 3:
        out.append((sign * float("".join(parts)), 0))
    return out


def _text_of(raw: Any) -> str:
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return str(raw)


def consistent(displayed: str, raw: Any, fmt: str | None) -> bool:
    shown = " ".join(displayed.split())
    if raw is None:
        return shown in _NULL_TEXT
    if isinstance(raw, bool):
        return shown.lower() == ("true" if raw else "false")
    if fmt == "text" or (fmt is None and isinstance(raw, str)):
        return shown == " ".join(_text_of(raw).split())
    number = _as_number(raw)
    if number is None:
        return shown == " ".join(_text_of(raw).split())
    expected = number * 100 if fmt == "percent" else number
    slack = 1e-9 * max(1.0, abs(expected))
    return any(abs(value - expected) <= 0.5 * 10 ** (-digits) + slack for value, digits in _readings(shown))


def _bounded_value(raw: Any) -> Any:
    if isinstance(raw, str) and len(raw) > MAX_VALUE_CHARS:
        return raw[:MAX_VALUE_CHARS] + "…"
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    if raw is None or isinstance(raw, (str, int, float, bool)):
        return raw
    return _bounded_value(str(raw))


def answer(binding: CellBinding, state: str, reason: str | None, raw: Any = None) -> dict[str, Any]:
    out: dict[str, Any] = {**binding.descriptor(), "state": state, "reason": reason}
    if state == "resolved":
        out["value"] = _bounded_value(raw)
        out["verdict"] = "verified" if consistent(binding.text, raw, binding.format) else "mismatch"
    else:
        out["verdict"] = "unverified"
    return out


def _refusal_state(exc: ArtifactError) -> str:
    if exc.status == 404:
        return "not_found"
    if exc.status in (409, 410) and exc.code in ("refresh_required", "result_unavailable", "no_snapshot"):
        return "expired"
    return "refused"


def _fetch(
    artifact: dict, binding: CellBinding, viewer: Any, disclosed_to: Any, http_request: Any, live: Any
) -> _Fetched:
    from src.artifacts.action_inputs import _from_result_id, _from_snapshot
    from src.artifacts.audience import require_audience
    from src.artifacts.filtered_runs import filtered_runs
    from src.source_access.refusals import SourceAccessRefusal

    def failed(state: str, reason: str | None) -> _Fetched:
        return _Fetched(state, reason, [], [], False)

    mode = artifact.get("data_mode") or "none"
    if mode not in ("viewer", "shared"):
        return failed("not_found", "no_live_data")
    try:
        if binding.query not in live.manifest(artifact).names:
            return failed("not_found", "no_such_query")
        if mode == "viewer":
            if not isinstance(viewer, dict):
                return failed("refused", "sign_in_required")
            if live.viewer_inspection_gate(artifact, viewer, http_request) is not None:
                return failed("refused", "held_for_review")
        else:
            require_audience(artifact, reader=disclosed_to, status_code=403)
        if binding.result:
            found = _from_result_id(artifact, binding.result, viewer, http_request, live, filtered_runs(), disclosed_to)
            if found is None and mode == "shared":
                current = _from_snapshot(artifact, binding.query, viewer, live)
                found = current if (current or {}).get("result_id") == binding.result else None
            if found is None:
                return failed("expired", "result_not_retained")
        else:
            found = _from_snapshot(artifact, binding.query, viewer, live)
            if found is None:
                return failed("not_found", "no_result")
    except SourceAccessRefusal as exc:
        return failed("refused", str(exc.reason))
    except ArtifactError as exc:
        return failed(_refusal_state(exc), exc.code)
    if found.get("query") not in (None, binding.query):
        return failed("not_found", "result_of_another_query")
    state = found.get("state", "ready")
    if state == "expired":
        return failed("expired", "result_expired")
    if state != "ready":
        return failed("refused", "withheld")
    return _Fetched(
        "resolved",
        None,
        _column_names(found.get("columns")),
        list(found.get("rows") or []),
        bool(found.get("truncated")),
    )


def resolve(
    artifact: dict,
    bindings: list[CellBinding],
    viewer: Any,
    *,
    disclosed_to: Any = None,
    http_request: Any = None,
) -> list[dict[str, Any]]:
    from src.artifacts.live_data import live_data_service

    live = live_data_service()
    audience = viewer if disclosed_to is None else disclosed_to
    fetched: dict[tuple[str, str | None], _Fetched] = {}
    out: list[dict[str, Any]] = []
    for binding in bindings:
        if binding.source == "static":
            out.append(answer(binding, "not_found", "static_data"))
            continue
        slot = (binding.query, binding.result)
        if slot not in fetched:
            fetched[slot] = _fetch(artifact, binding, viewer, audience, http_request, live)
        result = fetched[slot]
        if result.state != "resolved":
            out.append(answer(binding, result.state, result.reason))
            continue
        state, reason, raw = locate(result.columns, result.rows, result.truncated, binding)
        out.append(answer(binding, state, reason, raw))
    return out
