from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

NUMBER = "number"
INTEGER = "integer"
DATE = "date"
DATETIME = "datetime"
TEXT = "text"
KINDS = (NUMBER, INTEGER, DATE, DATETIME)
DATATYPE_KINDS = {
    "decimal": NUMBER,
    "number": NUMBER,
    "float": NUMBER,
    "double": NUMBER,
    "integer": INTEGER,
    "int": INTEGER,
    "date": DATE,
    "datetime": DATETIME,
    "timestamp": DATETIME,
}
MAX_LIST_ITEMS = 1000
MAX_ITEM_CHARS = 500
MAX_TEXT = 200

_CURRENCY_SYMBOLS = {"$": "$", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR", "₩": "KRW", "₽": "RUB", "₪": "ILS"}
_CODE = r"[A-Z]{3}"
_GROUPED = re.compile(r"^[+-]?\d{1,3}(?:([,   '])\d{3})(?:\1\d{3})*(?:\.\d+)?$")
_PLAIN = re.compile(r"^[+-]?\d{1,30}(?:\.\d{1,30})?$")
_LEADING = re.compile(rf"^(?P<sign>[+-]?)\s*(?P<unit>{_CODE}|[{''.join(_CURRENCY_SYMBOLS)}])\s*(?P<rest>.+)$")
_TRAILING = re.compile(rf"^(?P<rest>.+?)\s*(?P<unit>{_CODE}|%|[{''.join(_CURRENCY_SYMBOLS)}])$")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})?$")
_MONTHS = {
    name: index
    for index, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MONTH_FIRST = re.compile(r"^(?P<month>[A-Za-z]+)\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+(?P<year>\d{4})$")
_DAY_FIRST = re.compile(r"^(?P<day>\d{1,2})(?:st|nd|rd|th)?\s+(?P<month>[A-Za-z]+)\.?,?\s+(?P<year>\d{4})$")
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class Declared:
    kind: str
    is_list: bool = False


@dataclass(frozen=True)
class ParsedValue:
    ord: int
    num: Decimal | None = None
    day: date | None = None
    at: datetime | None = None
    unit: str | None = None
    item: str | None = None


def kind_of(datatype: Any) -> str:
    return DATATYPE_KINDS.get(str(datatype or "").strip().lower(), TEXT)


def item_key(value: str) -> str:
    return _SPACES.sub(" ", value).strip().casefold()


def parse_number(raw: Any, *, integer: bool = False) -> tuple[Decimal, str | None] | None:
    if isinstance(raw, bool) or raw is None:
        return None
    if isinstance(raw, (int, float)):
        value = Decimal(str(raw))
        unit = None
    elif isinstance(raw, str):
        text = raw.strip()
        if not text or len(text) > MAX_TEXT:
            return None
        unit = None
        sign = ""
        leading = _LEADING.match(text)
        if leading:
            sign, unit, text = leading.group("sign"), leading.group("unit"), leading.group("rest").strip()
        else:
            trailing = _TRAILING.match(text)
            if trailing:
                unit, text = trailing.group("unit"), trailing.group("rest").strip()
        if unit is not None:
            unit = _CURRENCY_SYMBOLS.get(unit, unit)
        if _GROUPED.match(text):
            text = re.sub(r"[,   ']", "", text)
        elif not _PLAIN.match(text):
            return None
        try:
            value = Decimal(sign + text)
        except InvalidOperation:
            return None
    else:
        return None
    if not value.is_finite():
        return None
    if integer and value != value.to_integral_value():
        return None
    return value, unit


def parse_temporal(raw: Any) -> date | datetime | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text or len(text) > MAX_TEXT:
        return None
    if _ISO_DATE.match(text):
        try:
            return date.fromisoformat(text)
        except ValueError:
            return None
    if _ISO_DATETIME.match(text):
        try:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    match = _MONTH_FIRST.match(text) or _DAY_FIRST.match(text)
    if not match:
        return None
    month = _MONTHS.get(match.group("month").lower())
    if month is None:
        return None
    try:
        return date(int(match.group("year")), month, int(match.group("day")))
    except ValueError:
        return None


def parse_day(raw: Any) -> date | None:
    value = parse_temporal(raw)
    return value.date() if isinstance(value, datetime) else value


def parse_instant(raw: Any) -> datetime | None:
    value = parse_temporal(raw)
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, time(), tzinfo=timezone.utc)
    return None


def list_item(raw: Any) -> str | None:
    text = _scalar_text(raw)
    if text is None:
        return None
    item = item_key(text)
    return item if 0 < len(item) <= MAX_ITEM_CHARS else None


def _scalar_text(raw: Any) -> str | None:
    if isinstance(raw, bool):
        return "true" if raw else "false"
    if isinstance(raw, (int, float, str)):
        return str(raw)
    return None


def _one(raw: Any, declared: Declared, ord_: int) -> ParsedValue | None:
    item = None
    if declared.is_list:
        item = list_item(raw)
        if item is None:
            return None
    if declared.kind in (NUMBER, INTEGER):
        number = parse_number(raw, integer=declared.kind == INTEGER)
        if number is None:
            return ParsedValue(ord_, item=item) if item is not None else None
        return ParsedValue(ord_, num=number[0], unit=number[1], item=item)
    if declared.kind == DATE:
        day = parse_day(raw)
        if day is None:
            return ParsedValue(ord_, item=item) if item is not None else None
        return ParsedValue(ord_, day=day, item=item)
    if declared.kind == DATETIME:
        moment = parse_instant(raw)
        if moment is None:
            return ParsedValue(ord_, item=item) if item is not None else None
        return ParsedValue(ord_, at=moment, item=item)
    return ParsedValue(ord_, item=item) if item is not None else None


def parse_value(raw: Any, declared: Declared) -> list[ParsedValue]:
    if raw is None:
        return []
    if not declared.is_list:
        parsed = _one(raw, declared, 0)
        return [parsed] if parsed is not None else []
    if not isinstance(raw, list) or len(raw) > MAX_LIST_ITEMS:
        return []
    out: list[ParsedValue] = []
    for element in raw:
        parsed = _one(element, declared, len(out))
        if parsed is None:
            return []
        out.append(parsed)
    return out


def declared_attributes(
    models: Sequence[Mapping[str, Any]],
) -> tuple[dict[str, dict[str, Declared]], dict[str, dict[str, Declared]]]:
    nodes: dict[str, dict[str, Declared]] = {}
    edges: dict[str, dict[str, Declared]] = {}
    for entry in models:
        model = entry.get("model") if isinstance(entry.get("model"), Mapping) else entry
        for dataset in (model or {}).get("datasets") or []:
            if not isinstance(dataset, Mapping) or not str(dataset.get("source") or "").startswith(
                "ontology_node_type:"
            ):
                continue
            for field in dataset.get("fields") or []:
                if not isinstance(field, Mapping) or not field.get("name"):
                    continue
                declared = _declared(field.get("datatype"), _agnes_payload(field))
                if declared is not None:
                    nodes.setdefault(str(dataset.get("name") or ""), {})[str(field["name"])] = declared
        for relationship in (model or {}).get("relationships") or []:
            if not isinstance(relationship, Mapping) or not relationship.get("name"):
                continue
            attrs = _agnes_payload(relationship).get("edge_attrs")
            if not isinstance(attrs, Mapping):
                continue
            for name, spec in attrs.items():
                spec = spec if isinstance(spec, Mapping) else {}
                declared = _declared(spec.get("type"), spec)
                if declared is not None:
                    edges.setdefault(str(relationship["name"]), {})[str(name)] = declared
    return nodes, edges


def _declared(datatype: Any, extension: Mapping[str, Any]) -> Declared | None:
    kind = kind_of(datatype)
    is_list = extension.get("list") is True
    if kind == TEXT and not is_list:
        return None
    return Declared(kind, is_list)


def _agnes_payload(obj: Mapping[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for ext in obj.get("custom_extensions") or []:
        if not isinstance(ext, Mapping) or str(ext.get("vendor_name") or "").lower() != "agnes":
            continue
        data = ext.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                continue
        if isinstance(data, Mapping):
            merged.update(data)
    return merged
