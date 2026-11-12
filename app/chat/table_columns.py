from __future__ import annotations

import re

from app.chat.reply_cards import Table

_NUMBER_RE = re.compile(
    r"^(?P<sign>[+\-−]?)\s*(?:[$€£¥])?\s*(?P<num>\d[\d\s  ,.]*?)\s*"
    r"(?P<unit>[KMBkmb]|%|pp|p\.b\.|Kč|CZK|USD|EUR)?$"
)
_DELTA_HEADER_RE = re.compile(
    r"(?i)(\bchange\b|\bchg\b|\bdelta\b|\bdiff|Δ|\bgrowth\b|\b[qmwy]o[qmwy]\b|\bvs\.?\b|změna|rozdíl|růst)"
)
EMPTY_CELLS = frozenset({"", "-", "–", "—", "n/a", "N/A"})


def _number_parts(text: str) -> tuple[re.Match[str], str] | None:
    m = _NUMBER_RE.match((text or "").strip())
    if not m:
        return None
    return m, re.sub(r"[\s  ]", "", m.group("num"))


def _decimal_hint(digits: str) -> str | None:
    if "," in digits and "." in digits:
        return "," if digits.rfind(",") > digits.rfind(".") else "."
    if re.fullmatch(r"\d{1,3}(\.\d{3}){2,}", digits):
        return ","
    if re.fullmatch(r"\d{1,3}(,\d{3}){2,}", digits):
        return "."
    if "," in digits and not re.fullmatch(r"\d{1,3}(,\d{3})+", digits):
        return ","
    if "." in digits and not re.fullmatch(r"\d{1,3}(\.\d{3})+", digits):
        return "."
    return None


def parse_number(text: str, decimal: str | None = None) -> float | None:
    parts = _number_parts(text)
    if parts is None:
        return None
    m, digits = parts
    mark = decimal or _decimal_hint(digits) or "."
    group = "," if mark == "." else "."
    whole, _, fraction = digits.partition(mark)
    if mark in fraction or group in fraction:
        return None
    if group in whole and not re.fullmatch(rf"\d{{1,3}}(\{group}\d{{3}})+", whole):
        return None
    try:
        value = float(whole.replace(group, "") + ("." + fraction if fraction else ""))
    except ValueError:
        return None
    value *= {"k": 1e3, "m": 1e6, "b": 1e9}.get((m.group("unit") or "").lower(), 1)
    return -value if m.group("sign") in ("-", "−") else value


def column_values(table: Table, i: int) -> list[str]:
    return [r[i].strip() for r in table.rows if i < len(r) and r[i].strip() not in EMPTY_CELLS]


def numeric_columns(table: Table, cols: int) -> list[str | None]:
    out: list[str | None] = []
    for i in range(cols):
        values = column_values(table, i)
        parts = [_number_parts(v) for v in values]
        hints = {_decimal_hint(p[1]) for p in parts if p is not None} - {None}
        mark = next(iter(hints)) if len(hints) == 1 else "." if not hints else None
        numeric = bool(values) and mark is not None and all(parse_number(v, mark) is not None for v in values)
        out.append(mark if numeric else None)
    return out


def delta_columns(table: Table, cols: int, numeric: list[str | None]) -> list[bool]:
    out = []
    for i in range(cols):
        values = column_values(table, i)
        header = table.headers[i] if i < len(table.headers) else ""
        signed = bool(values) and all(v[:1] in "+-−" for v in values) and any(v.startswith("+") for v in values)
        out.append(numeric[i] is not None and (signed or bool(_DELTA_HEADER_RE.search(header))))
    return out
