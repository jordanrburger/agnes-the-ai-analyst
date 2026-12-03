from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation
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
_FIELDS = frozenset(
    {
        "selector",
        "query",
        "result",
        "key_field",
        "key",
        "field",
        "format",
        "source",
        "text",
        "separators",
        "unverifiable",
        "row",
    }
)
UNVERIFIABLE = frozenset({"styled_content", "obscured", "truncated_text"})
MAX_ROW = 1_000_000
_PERCENT = ("%", "\u066a")
NUMERIC_FORMATS = frozenset({"number", "percent", "currency"})
_NUMERIC_STRING = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
DEFAULT_SEPARATORS = ",."
_SPACES = frozenset({" ", "\u00a0", "\u202f"})
_MINUS = ("-", "\u2212")
_DIGITS = re.compile(r"\d")
_UNIT_WORD = re.compile(r"\b[^\W\d_]\w*\d\w*\b")
_MULTIPLIER = re.compile(r"[xX\u00d7]\d+")
_NULL_TEXT = frozenset({"", "\u2014", "(empty)"})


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
    separators: str = DEFAULT_SEPARATORS
    unverifiable: str | None = None
    row: int | None = None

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
            "separators": self.separators,
            "unverifiable": self.unverifiable,
            "row": self.row,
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
    if not isinstance(source, str) or source not in SOURCES:
        raise BindingInvalid("source")
    result = raw.get("result")
    if result is not None and (not isinstance(result, str) or not RESULT_ID.match(result)):
        raise BindingInvalid("result")
    if source == "static" and result is not None:
        raise BindingInvalid("result")
    fmt = raw.get("format")
    if fmt is not None and (not isinstance(fmt, str) or fmt not in FORMATS):
        raise BindingInvalid("format")
    separators = raw.get("separators", DEFAULT_SEPARATORS)
    if (
        not isinstance(separators, str)
        or len(separators) != 2
        or separators[0] == separators[1]
        or any(ch.isdigit() or unicodedata.category(ch).startswith("C") for ch in separators)
    ):
        raise BindingInvalid("separators")
    row = raw.get("row")
    if row is not None and (isinstance(row, bool) or not isinstance(row, int) or not 0 <= row <= MAX_ROW):
        raise BindingInvalid("row")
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
        separators=separators,
        unverifiable=_unverifiable(raw.get("unverifiable")),
        row=row,
    )


def _unverifiable(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or value not in UNVERIFIABLE:
        raise BindingInvalid("unverifiable")
    return value


def _column_names(columns: Any) -> list[str]:
    return [str(c.get("name") if isinstance(c, dict) else c) for c in columns or []]


def _cell(row: Any, index: int) -> Any:
    if isinstance(row, (list, tuple)) and 0 <= index < len(row):
        return row[index]
    return None


def _as_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def same_key(cell: Any, key: Key) -> bool:
    if key is None:
        return cell is None
    if isinstance(key, bool) or isinstance(cell, bool):
        return isinstance(key, bool) and isinstance(cell, bool) and key == cell
    if isinstance(key, str):
        return isinstance(cell, str) and cell == key
    number = _as_number(cell)
    return number is not None and number == float(key)


def locate(columns: Any, rows: list[Any], truncated: bool, binding: CellBinding) -> tuple[str, str | None, Any]:
    names = _column_names(columns)
    if binding.field not in names:
        return "not_found", "field_not_in_result", None
    field = names.index(binding.field)
    if binding.key_field is None:
        if binding.key is not None:
            return "ambiguous", "key_without_key_field", None
        if binding.row is not None and binding.result:
            if binding.row < len(rows):
                return "resolved", None, _cell(rows[binding.row], field)
            return ("incomplete", "result_truncated", None) if truncated else ("not_found", "row_not_in_result", None)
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


def _grouped(head: str, group: str) -> str | None:
    if group in _SPACES:
        for space in _SPACES:
            head = head.replace(space, group)
    if group not in head:
        return head if head.isdigit() else None
    parts = head.split(group)
    if not (1 <= len(parts[0]) <= 3) or not all(p.isdigit() for p in parts):
        return None
    return "".join(parts) if all(len(p) == 3 for p in parts[1:]) else None


def _unmatched_open(text: str) -> int | None:
    depth = 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            if depth == 0:
                return None
            depth -= 1
    return depth


def _unmatched_close(text: str) -> int | None:
    return _unmatched_open("".join({"(": ")", ")": "("}.get(ch, ch) for ch in reversed(text)))


def _ascii_digits(text: str) -> str:
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in text)


def _unit_words(text: str, marks: str) -> str:
    def masker(trailing: bool):
        def mask(match: re.Match[str]) -> str:
            word, after = match.group(0), text[match.end() : match.end() + 2]
            if _MULTIPLIER.fullmatch(word) or (len(after) == 2 and after[0] in marks and after[1].isdigit()):
                return word
            if not trailing and word[-1].isdigit():
                return word
            return re.sub(r"\d", "x", word)

        return mask

    masked = _UNIT_WORD.sub(masker(True), text)
    return masked if _DIGITS.search(masked) else _UNIT_WORD.sub(masker(False), text)


def reading(text: str, separators: str) -> tuple[Decimal, int, str] | None:
    group, decimal = separators[0], separators[1]
    text = _unit_words(_ascii_digits(text), group + decimal)
    first = _DIGITS.search(text)
    if first is None:
        return None
    start = first.start()
    if start > 0 and text[start - 1] == decimal and (start < 2 or not text[start - 2].isdigit()):
        start -= 1
    allowed = set("0123456789") | {decimal, group} | (set(_SPACES) if group in _SPACES else set())
    end = first.start()
    while end < len(text) and text[end] in allowed:
        end += 1
    body = text[start:end].rstrip("".join(_SPACES) + group)
    prefix, suffix = text[:start], text[start + len(body) :]
    if _DIGITS.search(prefix) or _DIGITS.search(suffix) or body.count(decimal) > 1:
        return None
    head, _, tail = body.partition(decimal)
    digits = "0" if head == "" and tail else _grouped(head, group)
    if digits is None or (decimal in body and not tail.isdigit()):
        return None
    value = Decimal(digits + "." + tail) if tail else Decimal(digits)
    opened, closed = _unmatched_open(prefix), _unmatched_close(suffix)
    if opened is None or closed is None or opened > 1 or opened != closed:
        return None
    negative = opened == 1 or any(mark in prefix for mark in _MINUS)
    rest = (prefix + suffix).replace("(", "").replace(")", "")
    return (value.copy_negate() if negative else value), len(tail), rest


def _text_of(raw: Any) -> str:
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return str(raw)


def consistent(displayed: str, raw: Any, fmt: str | None, separators: str = DEFAULT_SEPARATORS) -> bool:
    shown = " ".join(displayed.split())
    if raw is None:
        return shown in _NULL_TEXT
    if isinstance(raw, bool):
        return shown.lower() == ("true" if raw else "false")
    number = _as_number(raw)
    if number is None and fmt in NUMERIC_FORMATS and isinstance(raw, str) and _NUMERIC_STRING.match(raw.strip()):
        parsed = float(raw.strip())
        number = parsed if math.isfinite(parsed) else None
    if fmt == "text" or number is None:
        return shown == " ".join(_text_of(raw).split())
    found = reading(displayed.strip(), separators)
    if found is None:
        return False
    value, places, rest = found
    if any(mark in rest for mark in _PERCENT) != (fmt == "percent"):
        return False
    source = _exact_decimal(raw)
    if source is None:
        return False
    shape = source.as_tuple()
    exponent = shape.exponent if isinstance(shape.exponent, int) else 0
    context = Context(prec=max(len(shape.digits) + max(exponent, 0) + places + 6, 28))
    step = Decimal(1).scaleb(-places, context)
    expected = context.multiply(source, Decimal(100)) if fmt == "percent" else source
    try:
        return expected.quantize(step, rounding=ROUND_HALF_UP, context=context) == value
    except InvalidOperation:
        return False


def _exact_decimal(raw: Any) -> Decimal | None:
    candidate = raw.strip() if isinstance(raw, str) else repr(raw)
    try:
        exact = Decimal(candidate)
    except (InvalidOperation, TypeError, ValueError):
        return None
    return exact if exact.is_finite() else None


def _bounded_value(raw: Any) -> Any:
    if isinstance(raw, str) and len(raw) > MAX_VALUE_CHARS:
        return raw[:MAX_VALUE_CHARS] + "…"
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    if raw is None or isinstance(raw, (str, int, float, bool)):
        return raw
    return _bounded_value(str(raw))


def answer(
    binding: CellBinding, state: str, reason: str | None, raw: Any = None, observed_by: str | None = None
) -> dict[str, Any]:
    out: dict[str, Any] = {**binding.descriptor(), "state": state, "reason": reason}
    if observed_by is not None:
        out["observed_by"] = observed_by
    if state == "resolved":
        out["value"] = _bounded_value(raw)
        if binding.unverifiable is not None:
            out["verdict"] = "unverified"
            out["reason"] = binding.unverifiable
        else:
            matches = consistent(binding.text, raw, binding.format, binding.separators)
            out["verdict"] = "verified" if matches else "mismatch"
    else:
        out["verdict"] = "unverified"
    return out


def _refusal_state(exc: ArtifactError) -> str:
    if exc.status == 404:
        return "not_found"
    if exc.status in (409, 410) and exc.code in ("refresh_required", "result_unavailable", "no_snapshot"):
        return "expired"
    return "refused"


def _after(stamp: Any, moment: datetime) -> bool:
    try:
        parsed = datetime.fromisoformat(str(stamp))
    except ValueError:
        return False
    if parsed.tzinfo is None or moment.tzinfo is None:
        return False
    return parsed > moment


def _fetch(
    artifact: dict,
    binding: CellBinding,
    viewer: Any,
    disclosed_to: Any,
    http_request: Any,
    live: Any,
    version: int | None,
    observed_at: datetime | None,
    consumer: str = "render_trace",
) -> _Fetched:
    from src.artifacts.action_inputs import _from_snapshot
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
            if live.viewer_inspection_gate(artifact, viewer, http_request, rendered_version=version) is not None:
                return failed("refused", "held_for_review")
        else:
            require_audience(artifact, reader=disclosed_to, status_code=403)
        found: dict[str, Any] | None = None
        if binding.result:
            if mode == "viewer":
                try:
                    found = live.get_viewer_result(
                        artifact, binding.result, viewer, http_request=http_request, rendered_version=version
                    )
                except ArtifactError:
                    found = None
            if found is None:
                found = filtered_runs(consumer).action_result(
                    artifact, binding.result, viewer, disclosed_to=disclosed_to
                )
            if found is None and mode == "shared":
                current = _from_snapshot(artifact, binding.query, viewer, live)
                found = current if (current or {}).get("result_id") == binding.result else None
            if found is None:
                return failed("expired", "result_not_retained")
        else:
            found = _from_snapshot(artifact, binding.query, viewer, live)
            if found is None:
                return failed("not_found", "no_result")
            if observed_at is not None and _after(found.get("computed_at"), observed_at):
                return failed("expired", "refreshed_since")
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


def fetch_result(
    artifact: dict,
    binding: CellBinding,
    viewer: Any,
    *,
    disclosed_to: Any = None,
    http_request: Any = None,
    version: int | None = None,
    consumer: str = "render_trace",
) -> dict[str, Any]:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    audience = viewer if disclosed_to is None else disclosed_to
    found = _fetch(
        artifact,
        binding,
        viewer,
        audience,
        http_request,
        attribute(live_data_service(), consumer),
        version,
        None,
        consumer,
    )
    return {
        "state": found.state,
        "reason": found.reason,
        "columns": found.columns,
        "rows": found.rows,
        "truncated": found.truncated,
    }


def resolve(
    artifact: dict,
    bindings: list[CellBinding],
    viewer: Any,
    *,
    disclosed_to: Any = None,
    http_request: Any = None,
    version: int | None = None,
    observed_at: datetime | None = None,
    observed_by: str | None = None,
    consumer: str = "render_trace",
) -> list[dict[str, Any]]:
    from src.artifacts.ledger_access import attribute
    from src.artifacts.live_data import live_data_service

    live = attribute(live_data_service(), consumer)
    audience = viewer if disclosed_to is None else disclosed_to
    fetched: dict[tuple[str, str | None], _Fetched] = {}
    out: list[dict[str, Any]] = []
    for binding in bindings:
        if binding.source == "static":
            out.append(answer(binding, "not_found", "static_data", observed_by=observed_by))
            continue
        slot = (binding.query, binding.result)
        if slot not in fetched:
            fetched[slot] = _fetch(
                artifact, binding, viewer, audience, http_request, live, version, observed_at, consumer
            )
        result = fetched[slot]
        if result.state != "resolved":
            out.append(answer(binding, result.state, result.reason, observed_by=observed_by))
            continue
        state, reason, raw = locate(result.columns, result.rows, result.truncated, binding)
        out.append(answer(binding, state, reason, raw, observed_by=observed_by))
    return out
